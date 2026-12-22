from __future__ import annotations

import errno
import html
import http.client
import importlib.machinery
import importlib.util
import inspect
import json
import os
import re
import socket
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
    conversion_pem: ClassVar[str] = ""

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
        if self.path == "/app-manifests/conv-code-123/conversions":
            if auth is not None:
                self._write_json(401, {"message": "Unexpected Authorization header"})
                return
            self._write_json(
                201,
                {"id": 98765, "slug": "acme-bot-builder", "pem": self.conversion_pem},
            )
            return
        self._write_json(404, {"message": "Not Found"})


def _start_mock_github_api(
    conversion_pem: str = "",
) -> tuple[HTTPServer, int, list[tuple[str, str, str | None]]]:
    recorded: list[tuple[str, str, str | None]] = []

    class BoundHandler(_MockGitHubHandler):
        pass

    BoundHandler.recorded = recorded
    BoundHandler.conversion_pem = conversion_pem
    server = HTTPServer(("127.0.0.1", 0), BoundHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, port, recorded


def _write_fake_env_cli(path: Path) -> None:
    path.write_text(
        f"#!{sys.executable}\n"
        "import json, os, sys\n"
        "cfg = os.environ.get('GH_CONFIG_DIR', '')\n"
        "entries = sorted(os.listdir(cfg)) if cfg and os.path.isdir(cfg) else None\n"
        "print(json.dumps({\n"
        "    'argv': sys.argv[1:],\n"
        "    'gh_config_dir': cfg,\n"
        "    'gh_config_entries': entries,\n"
        "    'gh_token': os.environ.get('GH_TOKEN'),\n"
        "    'github_token': os.environ.get('GITHUB_TOKEN'),\n"
        "    'gh_enterprise_token': os.environ.get('GH_ENTERPRISE_TOKEN'),\n"
        "    'github_enterprise_token': os.environ.get('GITHUB_ENTERPRISE_TOKEN'),\n"
        "    'git_author_name': os.environ.get('GIT_AUTHOR_NAME'),\n"
        "    'git_committer_name': os.environ.get('GIT_COMMITTER_NAME'),\n"
        "    'git_author_email': os.environ.get('GIT_AUTHOR_EMAIL'),\n"
        "    'git_committer_email': os.environ.get('GIT_COMMITTER_EMAIL'),\n"
        "    'git_ssh_command': os.environ.get('GIT_SSH_COMMAND'),\n"
        "    'git_ssh': os.environ.get('GIT_SSH'),\n"
        "    'ssh_auth_sock': os.environ.get('SSH_AUTH_SOCK'),\n"
        "}))\n",
        encoding="utf-8",
    )
    path.chmod(0o755)


def _write_builder_bots_json(cfg_dir: Path, priv: Path) -> None:
    bots_json = cfg_dir / "bots.json"
    bots_json.write_text(
        json.dumps(
            {
                "builder": {
                    "app_id": "12345",
                    "installation_id": "777",
                    "private_key": str(priv),
                    "git_name": "acme-bot-builder[bot]",
                    "git_email": "4242+acme-bot-builder[bot]@users.noreply.github.com",
                }
            }
        ),
        encoding="utf-8",
    )
    bots_json.chmod(0o600)


def _setup_isolated_cli_env(
    tmp_path: Path, cli_name: str, port: int
) -> tuple[Path, dict[str, str]]:
    priv = _generate_rsa_key(tmp_path)
    cfg_dir, cache_dir = tmp_path / "config", tmp_path / "cache"
    ambient_gh, fake_bin = tmp_path / "ambient-gh", tmp_path / "bin"
    for directory in (cfg_dir, cache_dir, ambient_gh, fake_bin):
        directory.mkdir(mode=0o700)
    (ambient_gh / "hosts.yml").write_text(
        "github.com:\n  oauth_token: ghp_leak\n", encoding="utf-8"
    )
    _write_fake_env_cli(fake_bin / cli_name)
    _write_builder_bots_json(cfg_dir, priv)
    env = {
        **os.environ,
        "PATH": f"{fake_bin}{os.pathsep}{os.environ.get('PATH', '')}",
        "AGENT_BOTS_CONFIG_DIR": str(cfg_dir),
        "AGENT_BOTS_CACHE_DIR": str(cache_dir),
        "AGENT_BOTS_API_BASE": f"http://127.0.0.1:{port}",
        "GH_CONFIG_DIR": str(ambient_gh),
        "GH_TOKEN": "ghp_ambient_gh",
        "GITHUB_TOKEN": "ghp_ambient_leak",
        "GH_ENTERPRISE_TOKEN": "ghp_ambient_ghe",
        "GITHUB_ENTERPRISE_TOKEN": "ghp_ambient_github_ghe",
        "GIT_SSH": "/usr/bin/ssh",
        "GIT_SSH_COMMAND": f"ssh -i {tmp_path / 'personal_key'}",
        "SSH_AUTH_SOCK": str(tmp_path / "personal-ssh-agent.sock"),
    }
    return ambient_gh, env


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
    server, port, _ = _start_mock_github_api()
    try:
        ambient_gh, env = _setup_isolated_cli_env(tmp_path, "gh", port)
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
        assert observed["gh_enterprise_token"] is None
        assert observed["github_enterprise_token"] is None
        assert observed["gh_config_dir"]
        assert observed["gh_config_dir"] != str(ambient_gh)
        assert observed["gh_config_entries"] == []
        assert not Path(observed["gh_config_dir"]).exists()
    finally:
        server.shutdown()
        server.server_close()


def test_bot_token_git_isolates_config_dir_and_strips_ambient_tokens(tmp_path: Path) -> None:
    server, port, _ = _start_mock_github_api()
    try:
        ambient_gh, env = _setup_isolated_cli_env(tmp_path, "git", port)
        proc = subprocess.run(
            [sys.executable, str(BOT_TOKEN_SCRIPT), "--git", "builder", "--", "status"],
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        observed = json.loads(proc.stdout)
        assert observed["gh_token"] is None
        assert observed["github_token"] is None
        assert observed["gh_enterprise_token"] is None
        assert observed["github_enterprise_token"] is None
        assert observed["gh_config_dir"]
        assert observed["gh_config_dir"] != str(ambient_gh)
        assert observed["gh_config_entries"] == []
        assert not Path(observed["gh_config_dir"]).exists()
        assert observed["git_author_name"] == "acme-bot-builder[bot]"
        assert observed["git_committer_name"] == "acme-bot-builder[bot]"
        assert observed["git_author_email"] == "4242+acme-bot-builder[bot]@users.noreply.github.com"
        assert (
            observed["git_committer_email"] == "4242+acme-bot-builder[bot]@users.noreply.github.com"
        )
        assert "credential.helper=" in observed["argv"]
        assert any("--git-credential builder" in arg for arg in observed["argv"])
        assert "core.sshCommand=false" in observed["argv"]
        assert observed["git_ssh_command"] == "false"
        assert observed["git_ssh"] is None
        assert observed["ssh_auth_sock"] is None
        assert observed["argv"][-1] == "status"
    finally:
        server.shutdown()
        server.server_close()


def test_bot_token_git_blocks_ssh_remote_transport(tmp_path: Path) -> None:
    priv = _generate_rsa_key(tmp_path)
    cfg_dir = tmp_path / "config"
    cache_dir = tmp_path / "cache"
    fake_bin = tmp_path / "bin"
    for directory in (cfg_dir, cache_dir, fake_bin):
        directory.mkdir(mode=0o700)
    marker = tmp_path / "ssh_was_invoked"
    fake_ssh = fake_bin / "ssh"
    fake_ssh.write_text(
        f"#!{sys.executable}\n"
        "from pathlib import Path\n"
        f"Path({str(marker)!r}).write_text('leaked', encoding='utf-8')\n",
        encoding="utf-8",
    )
    fake_ssh.chmod(0o755)
    _write_builder_bots_json(cfg_dir, priv)
    env = {
        **os.environ,
        "PATH": f"{fake_bin}{os.pathsep}{os.environ.get('PATH', '')}",
        "AGENT_BOTS_CONFIG_DIR": str(cfg_dir),
        "AGENT_BOTS_CACHE_DIR": str(cache_dir),
        "GIT_SSH": str(fake_ssh),
        "GIT_SSH_COMMAND": str(fake_ssh),
        "SSH_AUTH_SOCK": str(tmp_path / "personal-ssh-agent.sock"),
    }
    proc = subprocess.run(
        [
            sys.executable,
            str(BOT_TOKEN_SCRIPT),
            "--git",
            "builder",
            "--",
            "ls-remote",
            "git@example.invalid:acme/repo.git",
        ],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode != 0
    assert not marker.exists()


def test_bot_setup_loopback_defaults_to_localhost_and_warns_on_raw_ip(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    for bind_addr in ("127.0.0.1", "::1"):
        proc = subprocess.run(
            [
                sys.executable,
                str(BOT_SETUP_SCRIPT),
                "--dry-run",
                "--prefix",
                "acme-bot",
                "--bind",
                bind_addr,
                "--port",
                "8765",
            ],
            capture_output=True,
            text=True,
            check=True,
        )
        manifests = json.loads(proc.stdout)
        for role in ("builder", "reviewer", "reporter"):
            assert manifests[role]["redirect_url"] == f"http://localhost:8765/callback/{role}"

    cfg_dir = tmp_path / "config"
    monkeypatch.setenv("AGENT_BOTS_CONFIG_DIR", str(cfg_dir))
    mod = _load_script("gh_bot_setup_warn_test", BOT_SETUP_SCRIPT)

    class _DummyServer:
        server_port = 8765

        def serve_forever(self) -> None:
            raise KeyboardInterrupt

        def server_close(self) -> None:
            return None

    monkeypatch.setattr(mod, "create_server", lambda **_kwargs: _DummyServer())
    rc = mod.main(["--bind", "127.0.0.1", "--callback-host", "100.64.0.1", "--port", "0"])
    captured = capsys.readouterr()
    assert rc == 0
    assert "raw IP" in captured.err
    assert "100.64.0.1" in captured.err


def test_bot_setup_callback_converts_manifest_rotates_nonce_and_rejects_replay(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pem_text = _generate_rsa_key(tmp_path).read_text(encoding="utf-8")
    cfg_dir = tmp_path / "config"
    cfg_dir.mkdir(mode=0o700)
    api_server, api_port, recorded = _start_mock_github_api(conversion_pem=pem_text)
    monkeypatch.setenv("AGENT_BOTS_CONFIG_DIR", str(cfg_dir))
    monkeypatch.setenv("AGENT_BOTS_API_BASE", f"http://127.0.0.1:{api_port}")
    mod = _load_script("gh_bot_setup_callback_e2e_test", BOT_SETUP_SCRIPT)
    server = mod.create_server(
        prefix="acme-bot", bind="127.0.0.1", callback_host="localhost", port=0
    )
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        old_nonce = server.nonces["builder"]
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        conn.request("GET", f"/callback/builder?code=conv-code-123&state={old_nonce}")
        resp = conn.getresponse()
        resp.read()
        assert resp.status == 303
        assert resp.getheader("Location") == "/?created=builder"
        conn.close()

        bots_json = cfg_dir / "bots.json"
        builder_pem = cfg_dir / "builder.pem"
        assert stat.S_IMODE(bots_json.stat().st_mode) == 0o600
        assert stat.S_IMODE(builder_pem.stat().st_mode) == 0o600
        assert builder_pem.read_text(encoding="utf-8") == pem_text
        saved = json.loads(bots_json.read_text(encoding="utf-8"))
        assert saved["builder"]["app_id"] == "98765"
        assert saved["builder"]["slug"] == "acme-bot-builder"
        assert saved["builder"]["bot_login"] == "acme-bot-builder[bot]"
        assert saved["builder"]["git_name"] == "acme-bot-builder[bot]"
        assert saved["builder"]["private_key"] == str(builder_pem)
        assert server.nonces["builder"] != old_nonce

        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        conn.request("GET", f"/callback/builder?code=conv-code-123&state={old_nonce}")
        replay = conn.getresponse()
        replay.read()
        assert replay.status == 403
        conn.close()

        conv_calls = [r for r in recorded if r[1].endswith("/conversions")]
        assert conv_calls == [("POST", "/app-manifests/conv-code-123/conversions", None)]
    finally:
        server.shutdown()
        server.server_close()
        api_server.shutdown()
        api_server.server_close()


def _ipv6_loopback_available() -> bool:
    if not socket.has_ipv6:
        return False
    probe = socket.socket(socket.AF_INET6, socket.SOCK_STREAM)
    try:
        probe.bind(("::1", 0))
    except OSError as exc:
        if exc.errno in {errno.EAFNOSUPPORT, errno.EADDRNOTAVAIL, errno.EPERM}:
            return False
        raise
    finally:
        probe.close()
    return True


def test_bot_setup_ipv6_loopback_bind_starts_and_serves_index(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cfg_dir = tmp_path / "config"
    cfg_dir.mkdir(mode=0o700)
    monkeypatch.setenv("AGENT_BOTS_CONFIG_DIR", str(cfg_dir))
    mod = _load_script("gh_bot_setup_ipv6_test", BOT_SETUP_SCRIPT)

    assert "nonce" not in inspect.signature(mod.build_manifest).parameters
    assert mod._address_family_for_bind("::1") == socket.AF_INET6
    assert mod._address_family_for_bind("[::1]") == socket.AF_INET6
    assert mod._address_family_for_bind("127.0.0.1") == socket.AF_INET

    if not _ipv6_loopback_available():
        return

    server = mod.create_server(
        prefix="acme-bot",
        bind="::1",
        callback_host="localhost",
        port=0,
    )
    assert server.address_family == socket.AF_INET6
    port = server.server_port
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        conn = http.client.HTTPConnection("::1", port, timeout=5)
        conn.request("GET", "/")
        resp = conn.getresponse()
        body = resp.read().decode("utf-8")
        assert resp.status == 200
        assert f"http://localhost:{port}/callback/builder" in body
        conn.close()
    finally:
        server.shutdown()
        server.server_close()
