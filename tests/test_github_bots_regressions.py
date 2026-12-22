from __future__ import annotations

import html
import http.client
import importlib.machinery
import importlib.util
import json
import os
import re
import stat
import subprocess
import sys
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import TYPE_CHECKING, ClassVar

if TYPE_CHECKING:
    import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
TOOLS_DIR = REPO_ROOT / "tools" / "github-bots"
BOT_TOKEN_SCRIPT = TOOLS_DIR / "gh-bot-token"
BOT_SETUP_SCRIPT = TOOLS_DIR / "gh-bot-setup"


def _load_script(name: str, path: Path):
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_loader(name, loader)
    assert spec is not None
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


def _generate_rsa_key(directory: Path) -> Path:
    priv = directory / "test.pem"
    subprocess.run(
        ["/usr/bin/openssl", "genrsa", "-out", str(priv), "2048"],
        check=True,
        capture_output=True,
    )
    priv.chmod(0o600)
    return priv


class _MockGitHubHandler(BaseHTTPRequestHandler):
    recorded: ClassVar[list[tuple[str, str, str | None]]] = []

    def _write_json(self, status: int, payload: object) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _handle_jwt_route(self, auth: str | None, payload: object) -> None:
        if auth is None or not auth.startswith("Bearer "):
            self._write_json(401, {"message": "Requires JWT"})
            return
        self._write_json(200, payload)

    def do_GET(self) -> None:
        auth = self.headers.get("Authorization")
        self.recorded.append(("GET", self.path, auth))
        if self.path == "/app":
            self._handle_jwt_route(
                auth,
                {"id": 12345, "slug": "acme-bot-builder", "permissions": {}},
            )
            return
        if self.path == "/app/installations":
            self._handle_jwt_route(
                auth,
                [{"id": 777, "account": {"login": "acme"}, "repository_selection": "selected"}],
            )
            return
        if self.path == "/users/acme-bot-builder%5Bbot%5D":
            if auth is not None:
                self._write_json(401, {"message": "Bad credentials"})
                return
            self._write_json(200, {"id": 4242, "login": "acme-bot-builder[bot]"})
            return
        self._write_json(404, {"message": "Not Found"})

    def do_POST(self) -> None:
        auth = self.headers.get("Authorization")
        self.recorded.append(("POST", self.path, auth))
        if self.path == "/app/installations/777/access_tokens":
            self._write_json(
                201,
                {"token": "ghs_mock_isolated", "expires_at": "2099-01-01T00:00:00Z"},
            )
            return
        self._write_json(404, {"message": "Not Found"})


def _start_mock_github_api() -> tuple[HTTPServer, int, list[tuple[str, str, str | None]]]:
    recorded: list[tuple[str, str, str | None]] = []

    class BoundHandler(_MockGitHubHandler):
        pass

    BoundHandler.recorded = recorded
    server = HTTPServer(("127.0.0.1", 0), BoundHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, port, recorded


def test_bot_setup_index_places_csrf_state_on_form_action_not_redirect_url(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cfg_dir = tmp_path / "config"
    cfg_dir.mkdir(mode=0o700)
    monkeypatch.setenv("AGENT_BOTS_CONFIG_DIR", str(cfg_dir))
    mod = _load_script("gh_bot_setup_form_test", BOT_SETUP_SCRIPT)
    server = mod.create_server(
        prefix="acme-bot",
        bind="127.0.0.1",
        callback_host="workbox.tailnet.ts.net",
        port=0,
    )
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        conn.request("GET", "/")
        resp = conn.getresponse()
        body = resp.read().decode("utf-8")
        assert resp.status == 200
        conn.close()

        pattern = re.compile(
            r'<form method="post" action="([^"]+)">'
            r'<input type="hidden" name="manifest" value="([^"]+)">'
        )
        matches = pattern.findall(body)
        assert len(matches) == 3

        seen_roles: set[str] = set()
        for raw_action, raw_manifest in matches:
            action = html.unescape(raw_action)
            manifest = json.loads(html.unescape(raw_manifest))
            role = manifest["name"].removeprefix("acme-bot-")
            seen_roles.add(role)

            parsed_action = urllib.parse.urlsplit(action)
            assert parsed_action.scheme == "https"
            assert parsed_action.netloc == "github.com"
            assert parsed_action.path == "/settings/apps/new"
            query = urllib.parse.parse_qs(parsed_action.query)
            assert query.get("state") == [server.nonces[role]]

            expected_redirect = f"http://workbox.tailnet.ts.net:{port}/callback/{role}"
            assert manifest["redirect_url"] == expected_redirect
            assert "?" not in manifest["redirect_url"]
            assert manifest["hook_attributes"]["active"] is False
            assert manifest["hook_attributes"]["url"].startswith("https://")
        assert seen_roles == {"builder", "reviewer", "reporter"}
    finally:
        server.shutdown()
        server.server_close()


def test_bot_setup_sync_installations_calls_users_without_auth(tmp_path: Path) -> None:
    priv = _generate_rsa_key(tmp_path)
    cfg_dir = tmp_path / "config"
    cfg_dir.mkdir(mode=0o700)
    bots_json = cfg_dir / "bots.json"
    bots_json.write_text(
        json.dumps({"builder": {"app_id": "12345", "private_key": str(priv)}}),
        encoding="utf-8",
    )
    bots_json.chmod(0o600)
    server, port, recorded = _start_mock_github_api()
    try:
        env = {
            **os.environ,
            "AGENT_BOTS_CONFIG_DIR": str(cfg_dir),
            "AGENT_BOTS_API_BASE": f"http://127.0.0.1:{port}",
        }
        proc = subprocess.run(
            [sys.executable, str(BOT_SETUP_SCRIPT), "--sync-installations"],
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        report = json.loads(proc.stdout)
        builder = report["personas"]["builder"]
        assert builder["status"] == "synced"
        assert builder["installation_id"] == "777"
        assert builder["bot_user_id"] == 4242
        assert builder["git_email"] == "4242+acme-bot-builder[bot]@users.noreply.github.com"

        users_calls = [entry for entry in recorded if entry[1].startswith("/users/")]
        assert len(users_calls) == 1
        assert users_calls[0][2] is None
        assert stat.S_IMODE(bots_json.stat().st_mode) == 0o600
    finally:
        server.shutdown()
        server.server_close()


def test_bot_token_discover_calls_users_without_auth(tmp_path: Path) -> None:
    priv = _generate_rsa_key(tmp_path)
    server, port, recorded = _start_mock_github_api()
    try:
        env = {
            **os.environ,
            "AGENT_BOTS_API_BASE": f"http://127.0.0.1:{port}",
        }
        proc = subprocess.run(
            [sys.executable, str(BOT_TOKEN_SCRIPT), "--discover", "12345", str(priv)],
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        summary = json.loads(proc.stdout)
        assert summary["bot_user_id"] == 4242
        assert summary["git_email"] == "4242+acme-bot-builder[bot]@users.noreply.github.com"
        users_calls = [entry for entry in recorded if entry[1].startswith("/users/")]
        assert len(users_calls) == 1
        assert users_calls[0][2] is None
    finally:
        server.shutdown()
        server.server_close()


def test_bot_token_gh_isolates_config_dir_and_strips_ambient_tokens(tmp_path: Path) -> None:
    priv = _generate_rsa_key(tmp_path)
    cfg_dir = tmp_path / "config"
    cache_dir = tmp_path / "cache"
    ambient_gh = tmp_path / "ambient-gh"
    fake_bin = tmp_path / "bin"
    for directory in (cfg_dir, cache_dir, ambient_gh, fake_bin):
        directory.mkdir(mode=0o700)
    (ambient_gh / "hosts.yml").write_text(
        "github.com:\n  oauth_token: ghp_leak\n",
        encoding="utf-8",
    )

    fake_gh = fake_bin / "gh"
    fake_gh.write_text(
        f"#!{sys.executable}\n"
        "import json, os\n"
        "cfg = os.environ.get('GH_CONFIG_DIR', '')\n"
        "entries = sorted(os.listdir(cfg)) if cfg and os.path.isdir(cfg) else None\n"
        "print(json.dumps({\n"
        "    'gh_config_dir': cfg,\n"
        "    'gh_config_entries': entries,\n"
        "    'gh_token': os.environ.get('GH_TOKEN'),\n"
        "    'github_token': os.environ.get('GITHUB_TOKEN'),\n"
        "}))\n",
        encoding="utf-8",
    )
    fake_gh.chmod(0o755)

    bots_json = cfg_dir / "bots.json"
    bots_json.write_text(
        json.dumps(
            {
                "builder": {
                    "app_id": "12345",
                    "installation_id": "777",
                    "private_key": str(priv),
                }
            }
        ),
        encoding="utf-8",
    )
    bots_json.chmod(0o600)

    server, port, _ = _start_mock_github_api()
    try:
        env = {
            **os.environ,
            "PATH": f"{fake_bin}{os.pathsep}{os.environ.get('PATH', '')}",
            "AGENT_BOTS_CONFIG_DIR": str(cfg_dir),
            "AGENT_BOTS_CACHE_DIR": str(cache_dir),
            "AGENT_BOTS_API_BASE": f"http://127.0.0.1:{port}",
            "GH_CONFIG_DIR": str(ambient_gh),
            "GITHUB_TOKEN": "ghp_ambient_leak",
        }
        proc = subprocess.run(
            [sys.executable, str(BOT_TOKEN_SCRIPT), "--gh", "builder", "--", "api", "/user"],
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        observed = json.loads(proc.stdout)
        assert observed["gh_token"] == "ghs_mock_isolated"
        assert observed["github_token"] is None
        assert observed["gh_config_dir"]
        assert observed["gh_config_dir"] != str(ambient_gh)
        assert observed["gh_config_entries"] == []
    finally:
        server.shutdown()
        server.server_close()
