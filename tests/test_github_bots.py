from __future__ import annotations

import base64
import http.client
import importlib.machinery
import importlib.util
import json
import os
import stat
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import TYPE_CHECKING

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


def _generate_rsa_pair(directory: Path) -> tuple[Path, Path]:
    priv = directory / "test.pem"
    pub = directory / "test.pub"
    subprocess.run(
        ["/usr/bin/openssl", "genrsa", "-out", str(priv), "2048"],
        check=True,
        capture_output=True,
    )
    subprocess.run(
        ["/usr/bin/openssl", "rsa", "-in", str(priv), "-pubout", "-out", str(pub)],
        check=True,
        capture_output=True,
    )
    priv.chmod(0o600)
    return priv, pub


def test_bot_setup_dry_run_enforces_least_privilege_manifests() -> None:
    proc = subprocess.run(
        [sys.executable, str(BOT_SETUP_SCRIPT), "--dry-run", "--prefix", "acme-bot"],
        capture_output=True,
        text=True,
        check=True,
    )
    manifests = json.loads(proc.stdout)
    assert set(manifests) == {"builder", "reviewer", "reporter"}

    assert manifests["builder"]["name"] == "acme-bot-builder"
    assert manifests["builder"]["public"] is False
    assert manifests["builder"]["default_permissions"] == {
        "contents": "write",
        "pull_requests": "write",
        "checks": "read",
        "actions": "read",
        "metadata": "read",
    }
    assert "issues" not in manifests["builder"]["default_permissions"]
    assert "workflows" not in manifests["builder"]["default_permissions"]
    for role in ("builder", "reviewer", "reporter"):
        hook = manifests[role]["hook_attributes"]
        assert hook["active"] is False
        assert isinstance(hook.get("url"), str)
        assert hook["url"].startswith("https://")
        assert "?" not in manifests[role]["redirect_url"]
        assert "state=" not in manifests[role]["redirect_url"]

    assert manifests["reviewer"]["default_permissions"]["contents"] == "read"
    assert manifests["reviewer"]["default_permissions"]["pull_requests"] == "write"
    assert manifests["reviewer"]["default_permissions"]["issues"] == "write"

    assert manifests["reporter"]["default_permissions"] == {
        "issues": "write",
        "metadata": "read",
    }


def test_bot_token_jwt_roundtrip(tmp_path: Path) -> None:
    priv, pub = _generate_rsa_pair(tmp_path)
    mod = _load_script("gh_bot_token_test", BOT_TOKEN_SCRIPT)
    jwt_token = mod._mint_jwt("123456", priv)
    header_b64, payload_b64, sig_b64 = jwt_token.split(".")

    sig_file = tmp_path / "sig.bin"
    sig_file.write_bytes(base64.urlsafe_b64decode(sig_b64 + "=" * (-len(sig_b64) % 4)))
    verified = subprocess.run(
        ["/usr/bin/openssl", "dgst", "-sha256", "-verify", str(pub), "-signature", str(sig_file)],
        input=f"{header_b64}.{payload_b64}".encode("ascii"),
        capture_output=True,
        check=True,
    )
    assert "Verified OK" in verified.stdout.decode()
    claims = json.loads(base64.urlsafe_b64decode(payload_b64 + "=" * (-len(payload_b64) % 4)))
    assert claims["iss"] == "123456"
    assert claims["exp"] > claims["iat"]


def test_bot_token_cache_credential_helper_and_env(tmp_path: Path) -> None:
    priv, _ = _generate_rsa_pair(tmp_path)
    cfg_dir = tmp_path / "config"
    cache_dir = tmp_path / "cache"
    cfg_dir.mkdir(mode=0o700)
    cache_dir.mkdir(mode=0o700)
    token_calls = 0

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            nonlocal token_calls
            if self.path == "/app/installations/777/access_tokens":
                token_calls += 1
                body = json.dumps(
                    {
                        "token": f"ghs_mock_{token_calls}",
                        "expires_at": "2099-01-01T00:00:00Z",
                    }
                ).encode()
                self.send_response(201)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            self.send_response(404)
            self.end_headers()

    server = HTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        bots_json = cfg_dir / "bots.json"
        bots_json.write_text(
            json.dumps(
                {
                    "builder": {
                        "app_id": "12345",
                        "installation_id": "777",
                        "private_key": str(priv),
                        "git_name": "acme-bot-builder[bot]",
                        "git_email": "99+acme-bot-builder[bot]@users.noreply.github.com",
                    }
                }
            ),
            encoding="utf-8",
        )
        bots_json.chmod(0o600)
        env = {
            **os.environ,
            "AGENT_BOTS_CONFIG_DIR": str(cfg_dir),
            "AGENT_BOTS_CACHE_DIR": str(cache_dir),
            "AGENT_BOTS_API_BASE": f"http://127.0.0.1:{port}",
        }

        first = subprocess.run(
            [sys.executable, str(BOT_TOKEN_SCRIPT), "builder"],
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        second = subprocess.run(
            [sys.executable, str(BOT_TOKEN_SCRIPT), "builder"],
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        assert first.stdout.strip() == "ghs_mock_1"
        assert second.stdout.strip() == "ghs_mock_1"
        assert token_calls == 1
        assert stat.S_IMODE((cache_dir / "builder.json").stat().st_mode) == 0o600

        gh_cred = subprocess.run(
            [sys.executable, str(BOT_TOKEN_SCRIPT), "--git-credential", "builder", "get"],
            input="protocol=https\nhost=github.com\n\n",
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        assert "username=x-access-token" in gh_cred.stdout
        assert "password=ghs_mock_1" in gh_cred.stdout

        other_cred = subprocess.run(
            [sys.executable, str(BOT_TOKEN_SCRIPT), "--git-credential", "builder", "get"],
            input="protocol=https\nhost=evil.example.com\n\n",
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        assert other_cred.stdout == ""

        env_out = subprocess.run(
            [sys.executable, str(BOT_TOKEN_SCRIPT), "--git-env", "builder"],
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        assert "export GIT_AUTHOR_NAME='acme-bot-builder[bot]'" in env_out.stdout
        assert (
            "export GIT_COMMITTER_EMAIL='99+acme-bot-builder[bot]@users.noreply.github.com'"
            in env_out.stdout
        )
    finally:
        server.shutdown()
        server.server_close()


def test_bot_setup_callback_rejects_bad_csrf_state(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cfg_dir = tmp_path / "config"
    cfg_dir.mkdir(mode=0o700)
    monkeypatch.setenv("AGENT_BOTS_CONFIG_DIR", str(cfg_dir))
    mod = _load_script("gh_bot_setup_test", BOT_SETUP_SCRIPT)
    server = mod.create_server(
        prefix="acme-bot",
        bind="127.0.0.1",
        callback_host="127.0.0.1",
        port=0,
    )
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        conn.request("GET", "/callback/reporter?code=abc&state=wrong")
        resp = conn.getresponse()
        assert resp.status == 403
        conn.close()
    finally:
        server.shutdown()
        server.server_close()
