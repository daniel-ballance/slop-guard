"""Hardened live verification harness: locked wheel, DB, OTLP, Tachyon, Playwright/CDP, tmux."""

from __future__ import annotations

import argparse
import asyncio
import gzip
import hashlib
import importlib
import json
import os
import platform
import shlex
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from profiling.sampling.stack_collector import FlamegraphCollector
from socketserver import ThreadingMixIn
from typing import TYPE_CHECKING, Any, TextIO
from wsgiref.simple_server import WSGIRequestHandler, WSGIServer, make_server

import httpx2
import yaml
from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest
from playwright.async_api import (
    Browser,
    BrowserContext,
    ConsoleMessage,
    Request,
    Response,
    async_playwright,
    expect,
)

if TYPE_CHECKING:
    from collections.abc import Iterable
    from wsgiref.types import StartResponse, WSGIEnvironment

ROOT = Path(__file__).resolve().parents[1]
FEATURE_MAP_PATH = ROOT / "verification/feature_map.yaml"
LOCK_PATH = ROOT / "uv.lock"
ARTIFACTS_ROOT = ROOT / "artifacts/live"

FLOW_IDS: frozenset[str] = frozenset(
    {
        "health_check",
        "order_create_and_fetch",
        "order_lifecycle_transition",
        "order_race_and_restart",
        "live_chaos_and_redaction",
        "live_tachyon_profile",
        "web_ui_playwright_cdp",
        "cli_tmux_pty",
    }
)
REQUIRED_FLOW_KEYS: frozenset[str] = frozenset(
    {"id", "kind", "entrypoint", "api_routes", "description", "proof"}
)
EXPECTED_OTLP_SPANS: frozenset[str] = frozenset(
    {"service.orders.create", "service.orders.get", "service.orders.transition"}
)

HTTP_OK = 200
HTTP_CREATED = 201
HTTP_BAD_REQUEST = 400
HTTP_NOT_FOUND = 404
HTTP_CONFLICT = 409
HTTP_UNPROCESSABLE = 422

EXPECTED_SUBTOTAL_CENTS = 2000
EXPECTED_TOTAL_CENTS = 1980
EXPECTED_LINE_COUNT = 2
EXPECTED_CONFIRMED_VERSION = 2
EXPECTED_TERMINAL_VERSION = 3
CONCURRENT_REQUESTS = 20
RACE_TRIALS = 5
TACHYON_BURST_REQUESTS = 24
MIN_FLAMEGRAPH_BYTES = 100
MAX_LIVE_P95_MS = 500.0
HEALTH_TIMEOUT_SECONDS = 20.0
TMUX_TIMEOUT_SECONDS = 12.0
STOP_TIMEOUT_SECONDS = 10.0

CANARY_MARKER = "live-canary-marker-xyz987"
CANARY_EMAIL = "alice.live@example.com"
CONTROL_MARKER = "live-control-channel-ok"
STRIPPED_ENV_PREFIXES = ("OTEL_", "LOGFIRE_", "REFSVC_")


@dataclass(frozen=True, slots=True)
class CapturedOtlpPacket:
    """Single HTTP payload captured by the local OTLP receiver."""

    path: str
    content_type: str
    content_encoding: str
    byte_length: int
    raw_bytes: bytes

    def decoded_bytes(self) -> bytes:
        """Return decompressed bytes when gzip-encoded, else raw bytes."""
        if self.content_encoding.lower() == "gzip" or self.raw_bytes.startswith(b"\x1f\x8b"):
            return gzip.decompress(self.raw_bytes)
        return self.raw_bytes


@dataclass(frozen=True, slots=True)
class DecodedSpan:
    """Decoded OpenTelemetry span summary for proof artifacts."""

    name: str
    attributes: dict[str, str]


@dataclass(frozen=True, slots=True)
class LiveRunContext:
    """Shared paths and runtime settings for a single live verification run."""

    venv_python: Path
    tmp_dir: Path
    db_path: Path
    otlp_endpoint: str
    run_id: str
    mapped_routes: set[str]
    artifact_dir: Path
    log_path: Path


class _QuietWsgiHandler(WSGIRequestHandler):
    def log_request(self, code: int | str = "-", size: int | str = "-") -> None:
        _ = (code, size)


class _ThreadingWsgiServer(ThreadingMixIn, WSGIServer):
    daemon_threads = True


class LocalOtlpReceiver:
    """Ephemeral localhost OTLP/HTTP trace collector for live verification."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._packets: list[CapturedOtlpPacket] = []
        self._server = make_server(
            "127.0.0.1",
            0,
            self._handle_request,
            server_class=_ThreadingWsgiServer,
            handler_class=_QuietWsgiHandler,
        )
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    @property
    def endpoint(self) -> str:
        """Return the local OTLP HTTP trace endpoint URL."""
        return f"http://127.0.0.1:{self._server.server_port}/v1/traces"

    def start(self) -> None:
        """Start serving OTLP HTTP requests on a background thread."""
        self._thread.start()

    def stop(self) -> None:
        """Shut down the receiver cleanly."""
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=5.0)

    def packets(self) -> list[CapturedOtlpPacket]:
        """Return a snapshot of all captured OTLP packets."""
        with self._lock:
            return list(self._packets)

    def _handle_request(
        self,
        environ: WSGIEnvironment,
        start_response: StartResponse,
    ) -> Iterable[bytes]:
        length_header = environ.get("CONTENT_LENGTH") or "0"
        body_length = int(length_header)
        body = environ["wsgi.input"].read(body_length) if body_length > 0 else b""
        packet = CapturedOtlpPacket(
            path=str(environ.get("PATH_INFO", "")),
            content_type=str(environ.get("CONTENT_TYPE", "")),
            content_encoding=str(environ.get("HTTP_CONTENT_ENCODING", "")),
            byte_length=len(body),
            raw_bytes=body,
        )
        with self._lock:
            self._packets.append(packet)
        start_response("200 OK", [("Content-Type", "application/json")])
        return [b"{}"]


def _require(condition: object, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _find_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    return int(port)


def _git_sha() -> str:
    proc = subprocess.run(
        ["git", "rev-parse", "--short", "HEAD"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    return proc.stdout.strip() if proc.returncode == 0 and proc.stdout.strip() else "uncommitted"


def _hermetic_env(overrides: dict[str, str]) -> dict[str, str]:
    clean = {
        key: val for key, val in os.environ.items() if not key.startswith(STRIPPED_ENV_PREFIXES)
    }
    clean.update(overrides)
    return clean


def load_feature_map(path: Path = FEATURE_MAP_PATH) -> list[dict[str, Any]]:
    """Load and validate the feature map against registered live flow IDs."""
    raw: Any = yaml.safe_load(path.read_text(encoding="utf-8"))
    _require(isinstance(raw, dict), f"Feature map {path} must be a YAML mapping")
    flows_obj = raw.get("flows")
    _require(isinstance(flows_obj, list) and len(flows_obj) > 0, "Feature map has no flows")

    flows: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for entry in flows_obj:
        _require(isinstance(entry, dict), "Each feature-map flow must be a mapping")
        missing = REQUIRED_FLOW_KEYS - set(entry.keys())
        _require(not missing, f"Feature-map entry missing keys: {sorted(missing)}")
        flow_id = str(entry["id"]).strip()
        routes = entry["api_routes"]
        _require(isinstance(routes, list), f"api_routes for {flow_id} must be a list")
        _require(
            all(isinstance(r, str) and r.strip() for r in routes),
            f"api_routes for {flow_id} must contain non-empty strings",
        )
        for text_key in ("id", "kind", "entrypoint", "description", "proof"):
            val = entry[text_key]
            _require(
                isinstance(val, str) and val.strip(),
                f"Feature-map field {text_key} must be a non-empty string",
            )
        _require(flow_id not in seen_ids, f"Duplicate feature-map flow id: {flow_id}")
        seen_ids.add(flow_id)
        flows.append(entry)

    _require(
        seen_ids == FLOW_IDS,
        f"Feature map IDs {sorted(seen_ids)} do not match verifier FLOW_IDS {sorted(FLOW_IDS)}",
    )
    return flows


def _mapped_api_routes(flows: list[dict[str, Any]]) -> set[str]:
    return {route.strip() for flow in flows for route in flow["api_routes"]}


def _build_locked_isolated_venv(tmp_dir: Path) -> tuple[Path, Path, str, str]:
    dist_dir = tmp_dir / "dist"
    subprocess.run(
        ["uv", "build", "--wheel", "--out-dir", str(dist_dir)],
        cwd=ROOT,
        check=True,
    )
    wheels = list(dist_dir.glob("*.whl"))
    _require(len(wheels) == 1, f"Expected exactly 1 wheel, found {len(wheels)}")
    wheel = wheels[0]
    wheel_sha256 = _sha256_file(wheel)

    reqs_path = tmp_dir / "requirements.txt"
    subprocess.run(
        [
            "uv",
            "export",
            "--quiet",
            "--locked",
            "--no-dev",
            "--no-emit-project",
            "--format",
            "requirements.txt",
            "-o",
            str(reqs_path),
        ],
        cwd=ROOT,
        check=True,
    )

    venv_dir = tmp_dir / "venv"
    subprocess.run(
        ["uv", "venv", "--python", sys.executable, str(venv_dir)],
        cwd=tmp_dir,
        check=True,
    )
    venv_python = venv_dir / "bin" / "python"
    venv_refsvc = venv_dir / "bin" / "refsvc"
    subprocess.run(
        [
            "uv",
            "pip",
            "install",
            "--link-mode=copy",
            "--require-hashes",
            "--python",
            str(venv_python),
            "-r",
            str(reqs_path),
        ],
        cwd=tmp_dir,
        check=True,
    )
    subprocess.run(
        [
            "uv",
            "pip",
            "install",
            "--link-mode=copy",
            "--no-deps",
            "--python",
            str(venv_python),
            str(wheel),
        ],
        cwd=tmp_dir,
        check=True,
    )
    _require(venv_refsvc.is_file(), f"Installed console script missing: {venv_refsvc}")
    return venv_python, venv_refsvc, wheel.name, wheel_sha256


def _migrate_temp_db(venv_python: Path, tmp_dir: Path) -> Path:
    db_path = tmp_dir / "live.db"
    alembic_ini = tmp_dir / "alembic.ini"
    alembic_ini.write_text(
        "\n".join(
            [
                "[alembic]",
                f"script_location = {ROOT / 'migrations'}",
                "path_separator = os",
                f"sqlalchemy.url = sqlite:///{db_path}",
                "",
            ]
        ),
        encoding="utf-8",
    )
    subprocess.run(
        [str(venv_python), "-m", "alembic", "-c", str(alembic_ini), "upgrade", "head"],
        cwd=tmp_dir,
        check=True,
    )
    _require(db_path.is_file(), f"Alembic migration did not create {db_path}")
    return db_path


def _start_uvicorn(
    venv_python: Path,
    tmp_dir: Path,
    api_port: int,
    env: dict[str, str],
    log_file: TextIO,
) -> subprocess.Popen[str]:
    return subprocess.Popen(
        [
            str(venv_python),
            "-m",
            "uvicorn",
            "refsvc.bootstrap.app:create_default_app",
            "--factory",
            "--host",
            "127.0.0.1",
            "--port",
            str(api_port),
        ],
        cwd=tmp_dir,
        env=env,
        stdout=log_file,
        stderr=subprocess.STDOUT,
        text=True,
    )


def _wait_for_health(base_url: str, proc: subprocess.Popen[str] | None = None) -> None:
    deadline = time.monotonic() + HEALTH_TIMEOUT_SECONDS
    while time.monotonic() < deadline:
        if proc is not None and proc.poll() is not None:
            msg = f"Uvicorn exited early with code {proc.returncode}"
            raise RuntimeError(msg)
        try:
            resp = httpx2.get(f"{base_url}/health", timeout=1.0)
            if resp.status_code == HTTP_OK:
                return
        except httpx2.HTTPError, OSError:
            pass
        time.sleep(0.1)
    msg = f"Timed out waiting {HEALTH_TIMEOUT_SECONDS}s for {base_url}/health"
    raise RuntimeError(msg)


def _stop_process(proc: subprocess.Popen[str]) -> None:
    if proc.poll() is not None:
        return
    proc.terminate()
    try:
        proc.wait(timeout=STOP_TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=5.0)


async def _flow_health_and_openapi(
    client: httpx2.AsyncClient,
    mapped_routes: set[str],
) -> dict[str, object]:
    resp = await client.get("/health")
    _require(resp.status_code == HTTP_OK, f"GET /health expected 200, got {resp.status_code}")
    payload = resp.json()
    _require(payload == {"ok": True}, f"Unexpected /health body: {payload}")

    openapi_resp = await client.get("/openapi.json")
    _require(openapi_resp.status_code == HTTP_OK, "GET /openapi.json failed")
    paths = openapi_resp.json().get("paths", {})
    live_routes = {
        f"{method.upper()} {path}"
        for path, ops in paths.items()
        for method in ops
        if method.lower() in {"get", "post", "put", "patch", "delete"}
    }
    unmapped = sorted(live_routes - mapped_routes)
    _require(not unmapped, f"Unmapped OpenAPI routes missing from feature_map.yaml: {unmapped}")
    return {
        "status": "passed",
        "http_status": resp.status_code,
        "openapi_routes_verified": sorted(live_routes),
    }


async def _flow_order_create_and_fetch(client: httpx2.AsyncClient) -> tuple[int, dict[str, object]]:
    created = await client.post(
        "/orders",
        json={
            "customer_id": "live-cust-1",
            "lines": [
                {"sku": "SKU-A", "quantity": 2, "unit_price_cents": 500},
                {"sku": "SKU-B", "quantity": 1, "unit_price_cents": 1000},
            ],
            "discount_bps": 1000,
        },
    )
    _require(
        created.status_code == HTTP_CREATED,
        f"POST /orders expected 201, got {created.status_code}: {created.text}",
    )
    body = created.json()
    _require(
        body["subtotal_cents"] == EXPECTED_SUBTOTAL_CENTS,
        f"Expected subtotal {EXPECTED_SUBTOTAL_CENTS}, got {body['subtotal_cents']}",
    )
    _require(
        body["total_cents"] == EXPECTED_TOTAL_CENTS,
        f"Expected total {EXPECTED_TOTAL_CENTS}, got {body['total_cents']}",
    )
    order_id = int(body["id"])

    fetched = await client.get(f"/orders/{order_id}")
    _require(fetched.status_code == HTTP_OK, f"GET /orders/{order_id} got {fetched.status_code}")
    fetched_body = fetched.json()
    _require(
        len(fetched_body["lines"]) == EXPECTED_LINE_COUNT,
        f"Expected {EXPECTED_LINE_COUNT} lines, got {len(fetched_body['lines'])}",
    )
    return order_id, {
        "status": "passed",
        "order_id": order_id,
        "subtotal_cents": body["subtotal_cents"],
        "total_cents": body["total_cents"],
    }


async def _flow_order_lifecycle(client: httpx2.AsyncClient, order_id: int) -> dict[str, object]:
    confirmed = await client.post(
        f"/orders/{order_id}/transition",
        json={"status": "confirmed", "expected_version": 1},
    )
    _require(
        confirmed.status_code == HTTP_OK and confirmed.json()["status"] == "confirmed",
        f"Transition to confirmed failed: {confirmed.status_code} {confirmed.text}",
    )
    readback_conf = (await client.get(f"/orders/{order_id}")).json()
    _require(
        readback_conf["status"] == "confirmed"
        and readback_conf["version"] == EXPECTED_CONFIRMED_VERSION,
        f"Persisted readback mismatch after confirm: {readback_conf}",
    )

    paid = await client.post(
        f"/orders/{order_id}/transition",
        json={"status": "paid", "expected_version": EXPECTED_CONFIRMED_VERSION},
    )
    _require(
        paid.status_code == HTTP_OK and paid.json()["status"] == "paid",
        f"Transition to paid failed: {paid.status_code} {paid.text}",
    )
    readback_paid = (await client.get(f"/orders/{order_id}")).json()
    _require(
        readback_paid["status"] == "paid" and readback_paid["version"] == EXPECTED_TERMINAL_VERSION,
        f"Persisted readback mismatch after paid: {readback_paid}",
    )

    conflict = await client.post(
        f"/orders/{order_id}/transition",
        json={"status": "draft"},
    )
    _require(
        conflict.status_code == HTTP_CONFLICT,
        f"Expected 409 on terminal reopen, got {conflict.status_code}",
    )

    cancel_seed = await client.post(
        "/orders",
        json={
            "customer_id": "cancel-cust",
            "lines": [{"sku": "CNL-1", "quantity": 1, "unit_price_cents": 300}],
        },
    )
    _require(cancel_seed.status_code == HTTP_CREATED, "Failed to create order for cancel test")
    cancel_id = int(cancel_seed.json()["id"])
    cancelled = await client.post(
        f"/orders/{cancel_id}/transition",
        json={"status": "cancelled"},
    )
    _require(cancelled.status_code == HTTP_OK, "Cancel transition failed")
    readback_cancel = (await client.get(f"/orders/{cancel_id}")).json()
    _require(
        readback_cancel["status"] == "cancelled"
        and readback_cancel["version"] == EXPECTED_CONFIRMED_VERSION,
        f"Persisted readback mismatch after cancel: {readback_cancel}",
    )
    reopen_cancel = await client.post(
        f"/orders/{cancel_id}/transition",
        json={"status": "confirmed"},
    )
    _require(reopen_cancel.status_code == HTTP_CONFLICT, "Reopening cancelled order must 409")

    return {
        "status": "passed",
        "paid_order_id": order_id,
        "persisted_paid_status": readback_paid["status"],
        "persisted_paid_version": readback_paid["version"],
        "cancelled_order_id": cancel_id,
        "persisted_cancelled_status": readback_cancel["status"],
    }


async def _run_live_races(client: httpx2.AsyncClient) -> list[tuple[int, str]]:
    winners: list[tuple[int, str]] = []
    for idx in range(RACE_TRIALS):
        created = await client.post(
            "/orders",
            json={
                "customer_id": f"live-race-{idx}",
                "lines": [{"sku": f"RACE-{idx}", "quantity": 1, "unit_price_cents": 250}],
            },
        )
        _require(created.status_code == HTTP_CREATED, f"Race seed #{idx} failed")
        oid = int(created.json()["id"])
        conf = await client.post(f"/orders/{oid}/transition", json={"status": "confirmed"})
        _require(conf.status_code == HTTP_OK, f"Race confirm #{idx} failed")

        r_paid, r_cancel = await asyncio.gather(
            client.post(f"/orders/{oid}/transition", json={"status": "paid"}),
            client.post(f"/orders/{oid}/transition", json={"status": "cancelled"}),
        )
        codes = sorted([r_paid.status_code, r_cancel.status_code])
        _require(
            codes == [HTTP_OK, HTTP_CONFLICT],
            f"Race #{idx} violated single-winner CAS: got HTTP codes {codes}",
        )
        winner = "paid" if r_paid.status_code == HTTP_OK else "cancelled"
        readback = (await client.get(f"/orders/{oid}")).json()
        _require(
            readback["status"] == winner and readback["version"] == EXPECTED_TERMINAL_VERSION,
            f"Race #{idx} persisted state mismatch: {readback} vs winner {winner}",
        )
        winners.append((oid, winner))
    return winners


async def _verify_restart_persistence(
    base_url: str,
    winners: list[tuple[int, str]],
) -> dict[str, object]:
    async with httpx2.AsyncClient(base_url=base_url, timeout=10.0) as client:
        for oid, expected_status in winners:
            resp = await client.get(f"/orders/{oid}")
            _require(resp.status_code == HTTP_OK, f"Post-restart GET /orders/{oid} failed")
            body = resp.json()
            _require(
                body["status"] == expected_status and body["version"] == EXPECTED_TERMINAL_VERSION,
                f"Post-restart state mismatch for order {oid}: {body}",
            )
    return {
        "status": "passed",
        "race_trials": len(winners),
        "all_races_single_winner": True,
        "restart_verified_orders": len(winners),
    }


async def _post_concurrent_order(client: httpx2.AsyncClient, idx: int) -> tuple[int, float]:
    start = time.perf_counter()
    resp = await client.post(
        "/orders",
        json={
            "customer_id": f"burst-cust-{idx}",
            "lines": [{"sku": f"BURST-{idx}", "quantity": 1, "unit_price_cents": 150}],
        },
    )
    elapsed_ms = (time.perf_counter() - start) * 1000.0
    _require(resp.status_code == HTTP_CREATED, f"Concurrent POST #{idx} got {resp.status_code}")
    return int(resp.json()["id"]), elapsed_ms


async def _flow_chaos_and_redaction(client: httpx2.AsyncClient) -> dict[str, object]:
    malformed = await client.post(
        "/orders",
        content="{not-valid-json",
        headers={"Content-Type": "application/json"},
    )
    _require(
        malformed.status_code == HTTP_UNPROCESSABLE,
        f"Malformed JSON expected 422, got {malformed.status_code}",
    )

    missing = await client.get("/orders/999999")
    _require(
        missing.status_code == HTTP_NOT_FOUND,
        f"Missing order expected 404, got {missing.status_code}",
    )

    overflow = await client.get("/orders/9223372036854775808")
    _require(
        overflow.status_code == HTTP_UNPROCESSABLE,
        f"Int64 overflow expected 422, got {overflow.status_code}",
    )

    canary_resp = await client.post(
        "/orders",
        headers={"Authorization": f"Bearer {CANARY_MARKER}"},
        json={
            "customer_id": CANARY_EMAIL,
            "lines": [{"sku": "CANARY-1", "quantity": 1, "unit_price_cents": 100}],
            "metadata": {"api_key": CANARY_MARKER, "channel": CONTROL_MARKER},
        },
    )
    _require(
        canary_resp.status_code == HTTP_CREATED,
        f"Canary POST expected 201, got {canary_resp.status_code}",
    )

    results = await asyncio.gather(
        *(_post_concurrent_order(client, i) for i in range(CONCURRENT_REQUESTS))
    )
    created_ids = {oid for oid, _ in results}
    _require(
        len(created_ids) == CONCURRENT_REQUESTS,
        f"Expected {CONCURRENT_REQUESTS} unique IDs, got {len(created_ids)}",
    )
    latencies = sorted(ms for _, ms in results)
    p50_ms = latencies[len(latencies) // 2]
    p95_index = min(len(latencies) - 1, int(len(latencies) * 0.95))
    p95_ms = latencies[p95_index]
    _require(
        p95_ms <= MAX_LIVE_P95_MS,
        f"Live concurrent p95 latency {p95_ms:.1f}ms exceeded budget {MAX_LIVE_P95_MS}ms",
    )
    return {
        "status": "passed",
        "malformed_http_status": malformed.status_code,
        "missing_http_status": missing.status_code,
        "overflow_http_status": overflow.status_code,
        "concurrent_orders": CONCURRENT_REQUESTS,
        "unique_order_ids": len(created_ids),
        "p50_ms": round(p50_ms, 2),
        "p95_ms": round(p95_ms, 2),
    }


async def _drive_tachyon_traffic(client: httpx2.AsyncClient) -> None:
    for idx in range(TACHYON_BURST_REQUESTS):
        health = await client.get("/health")
        _require(health.status_code == HTTP_OK, f"Burst /health got {health.status_code}")
        created = await client.post(
            "/orders",
            json={
                "customer_id": f"prof-{idx}",
                "lines": [{"sku": f"PROF-{idx}", "quantity": 1, "unit_price_cents": 200}],
            },
        )
        _require(created.status_code == HTTP_CREATED, f"Burst POST got {created.status_code}")
        await asyncio.sleep(0.03)


def _profile_uvicorn(uvicorn_pid: int, flamegraph_path: Path) -> None:
    """Sample from Uvicorn's parent so Linux can enforce descendant-only tracing."""
    sampler = importlib.import_module("profiling.sampling.sample")
    collector = FlamegraphCollector(sample_interval_usec=1000)
    sampler.sample(uvicorn_pid, collector, duration_sec=1, async_aware="running")
    _require(collector.export(str(flamegraph_path)), "Tachyon collected no server samples")


async def _flow_live_tachyon_profile(
    client: httpx2.AsyncClient,
    uvicorn_pid: int,
    artifact_dir: Path,
) -> dict[str, object]:
    flamegraph_path = artifact_dir / "tachyon_flamegraph.html"
    await asyncio.gather(
        asyncio.to_thread(_profile_uvicorn, uvicorn_pid, flamegraph_path),
        _drive_tachyon_traffic(client),
    )
    _require(flamegraph_path.is_file(), f"Tachyon did not create {flamegraph_path}")
    html_text = flamegraph_path.read_text(encoding="utf-8", errors="replace")
    size_bytes = flamegraph_path.stat().st_size
    _require(
        size_bytes >= MIN_FLAMEGRAPH_BYTES,
        f"Tachyon flamegraph unexpectedly small ({size_bytes} bytes)",
    )
    has_server_frames = any(token in html_text for token in ("refsvc", "uvicorn", "fastapi"))
    _require(
        has_server_frames,
        "Tachyon flamegraph contains no refsvc/uvicorn/fastapi sampled frames",
    )
    return {
        "status": "passed",
        "target_pid": uvicorn_pid,
        "artifact": flamegraph_path.name,
        "size_bytes": size_bytes,
        "server_frames_detected": has_server_frames,
    }


def _resolve_chromium_executable(default_path: str) -> str | None:
    if default_path and Path(default_path).is_file():
        return None
    for candidate in ("chromium", "chromium-browser", "google-chrome"):
        found = shutil.which(candidate)
        if found is not None:
            return found
    msg = "No Chromium binary found (run `playwright install chromium` or install system chromium)"
    raise RuntimeError(msg)


def _extract_cdp_metrics(raw: dict[str, Any]) -> dict[str, float]:
    wanted = {"Documents", "JSHeapUsedSize", "LayoutCount", "Nodes"}
    metrics: dict[str, float] = {}
    for item in raw.get("metrics", []):
        name = item.get("name")
        value = item.get("value")
        if isinstance(name, str) and name in wanted and isinstance(value, (int, float)):
            metrics[name] = round(float(value), 2)
    return metrics


async def _run_mobile_browser_check(
    browser: Browser,
    base_url: str,
    run_id: str,
    mobile_shot: Path,
) -> tuple[bool, int]:
    mobile_ctx = await browser.new_context(viewport={"width": 390, "height": 844})
    try:
        page = await mobile_ctx.new_page()
        await page.goto(f"{base_url}/", wait_until="networkidle")
        await expect(page.get_by_role("status")).to_have_text("Health: ok")
        for label in ("Customer ID", "SKU", "Quantity", "Unit Price Cents"):
            await expect(page.get_by_label(label)).to_be_visible()
        submit_btn = page.get_by_role("button", name="Create Order")
        await expect(submit_btn).to_be_visible()

        await page.get_by_label("Customer ID").fill(f"pw-mob-{run_id}")
        await page.get_by_label("SKU").fill("MOB-SKU")
        await page.get_by_label("Quantity").fill("1")
        await page.get_by_label("Unit Price Cents").fill("300")
        async with page.expect_response(
            lambda r: r.url.endswith("/orders") and r.request.method == "POST"
        ) as resp_info:
            await submit_btn.click()
        mobile_resp = await resp_info.value
        _require(mobile_resp.status == HTTP_CREATED, f"Mobile POST returned {mobile_resp.status}")
        mobile_order_id = int((await mobile_resp.json())["id"])
        await expect(page.locator("#order-result")).to_contain_text(
            f"Order #{mobile_order_id} — status: draft — total: 330 cents"
        )
        mobile_fits = bool(
            await page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
        )
        await page.screenshot(path=str(mobile_shot), full_page=True)
    finally:
        await mobile_ctx.close()
    return mobile_fits, mobile_order_id


@dataclass(slots=True)
class _BrowserDiagnostics:
    console_errors: list[str]
    page_errors: list[str]
    request_failures: list[str]
    unexpected_responses: list[str]
    allow_validation_422: bool = False


async def _run_desktop_browser_check(
    context: BrowserContext,
    base_url: str,
    customer_tag: str,
    desktop_shot: Path,
    diag: _BrowserDiagnostics,
) -> tuple[int, dict[str, float]]:
    page = await context.new_page()

    def _on_console(message: ConsoleMessage) -> None:
        if message.type == "error":
            if diag.allow_validation_422 and "status of 422" in message.text:
                return
            diag.console_errors.append(f"{message.text} at {message.location.get('url')}")

    def _on_pageerror(error: Exception) -> None:
        diag.page_errors.append(str(error))

    def _on_requestfailed(request: Request) -> None:
        diag.request_failures.append(f"{request.method} {request.url}: {request.failure}")

    def _on_response(response: Response) -> None:
        if response.status >= HTTP_BAD_REQUEST:
            if diag.allow_validation_422 and response.status == HTTP_UNPROCESSABLE:
                return
            diag.unexpected_responses.append(f"{response.status} {response.url}")

    page.on("console", _on_console)
    page.on("pageerror", _on_pageerror)
    page.on("requestfailed", _on_requestfailed)
    page.on("response", _on_response)

    cdp = await context.new_cdp_session(page)
    await cdp.send("Performance.enable")

    await page.goto(f"{base_url}/", wait_until="networkidle")
    await expect(page.get_by_role("status")).to_have_text("Health: ok")
    await page.locator('link[rel~="icon"]').evaluate(
        """async link => {
            const icon = new Image();
            icon.src = link.href;
            await icon.decode();
        }"""
    )
    await page.get_by_label("Customer ID").fill(customer_tag)
    await page.get_by_label("SKU").fill("PW-DYN-1")
    await page.get_by_label("Quantity").fill("3")
    await page.get_by_label("Unit Price Cents").fill("450")

    async with page.expect_response(
        lambda r: r.url.endswith("/orders") and r.request.method == "POST"
    ) as resp_info:
        await page.get_by_role("button", name="Create Order").click()
    post_resp = await resp_info.value
    _require(post_resp.status == HTTP_CREATED, f"Desktop POST got {post_resp.status}")
    desktop_order_id = int((await post_resp.json())["id"])
    await expect(page.locator("#order-result")).to_contain_text(
        f"Order #{desktop_order_id} — status: draft — total: 1485 cents"
    )

    cdp_metrics = _extract_cdp_metrics(await cdp.send("Performance.getMetrics"))
    await page.screenshot(path=str(desktop_shot), full_page=True)

    diag.allow_validation_422 = True
    await page.get_by_label("Quantity").fill("0")
    await page.get_by_role("button", name="Create Order").click()
    await expect(page.locator("#order-result")).to_contain_text("Error (422)")
    diag.allow_validation_422 = False
    await cdp.detach()
    return desktop_order_id, cdp_metrics


async def _flow_web_ui_playwright_cdp(
    client: httpx2.AsyncClient,
    base_url: str,
    run_id: str,
    artifact_dir: Path,
) -> dict[str, object]:
    desktop_shot = artifact_dir / "web_ui_desktop.png"
    mobile_shot = artifact_dir / "web_ui_mobile.png"
    trace_zip = artifact_dir / "playwright_trace.zip"
    customer_tag = f"pw-desk-{run_id}"
    diag = _BrowserDiagnostics([], [], [], [])

    async with async_playwright() as pw:
        exec_path = _resolve_chromium_executable(pw.chromium.executable_path)
        browser = await pw.chromium.launch(headless=True, executable_path=exec_path)
        browser_version = browser.version
        context = await browser.new_context(viewport={"width": 1280, "height": 800})
        await context.tracing.start(screenshots=True, snapshots=True, sources=True)
        try:
            desktop_order_id, cdp_metrics = await _run_desktop_browser_check(
                context,
                base_url,
                customer_tag,
                desktop_shot,
                diag,
            )
            mobile_fits, mobile_order_id = await _run_mobile_browser_check(
                browser,
                base_url,
                run_id,
                mobile_shot,
            )
        finally:
            await context.tracing.stop(path=str(trace_zip))
            await context.close()
            await browser.close()

    backend_verify = await client.get(f"/orders/{desktop_order_id}")
    _require(
        backend_verify.status_code == HTTP_OK
        and backend_verify.json()["customer_id"] == customer_tag,
        f"Desktop browser order #{desktop_order_id} missing from backend DB",
    )
    mobile_verify = await client.get(f"/orders/{mobile_order_id}")
    _require(
        mobile_verify.status_code == HTTP_OK,
        f"Mobile browser order #{mobile_order_id} missing from backend DB",
    )

    _require(not diag.console_errors, f"Browser console errors: {diag.console_errors}")
    _require(not diag.page_errors, f"Uncaught browser page errors: {diag.page_errors}")
    _require(not diag.request_failures, f"Browser request failures: {diag.request_failures}")
    _require(
        not diag.unexpected_responses,
        f"Failed browser network responses: {diag.unexpected_responses}",
    )
    _require(mobile_fits, "Mobile viewport (390x844) exhibited horizontal overflow")
    _require(
        cdp_metrics.get("Nodes", 0) > 0 and cdp_metrics.get("JSHeapUsedSize", 0) > 0,
        f"Invalid or empty CDP Performance metrics: {cdp_metrics}",
    )
    for artifact in (desktop_shot, mobile_shot, trace_zip):
        _require(
            artifact.is_file() and artifact.stat().st_size > 0,
            f"Missing browser artifact: {artifact}",
        )
    return {
        "status": "passed",
        "chromium_version": browser_version,
        "desktop_order_id": desktop_order_id,
        "mobile_order_id": mobile_order_id,
        "error_state_verified": True,
        "console_errors": 0,
        "page_errors": 0,
        "request_failures": 0,
        "mobile_fits": mobile_fits,
        "cdp_metrics": cdp_metrics,
        "artifacts": [desktop_shot.name, mobile_shot.name, trace_zip.name],
    }


async def _run_primary_server_flows(
    ctx: LiveRunContext,
    base_url: str,
    uvicorn_pid: int,
) -> tuple[dict[str, dict[str, object]], list[tuple[int, str]]]:
    async with httpx2.AsyncClient(base_url=base_url, timeout=10.0) as client:
        health_res = await _flow_health_and_openapi(client, ctx.mapped_routes)
        order_id, create_res = await _flow_order_create_and_fetch(client)
        lifecycle_res = await _flow_order_lifecycle(client, order_id)
        winners = await _run_live_races(client)
        chaos_res = await _flow_chaos_and_redaction(client)
        profile_res = await _flow_live_tachyon_profile(
            client,
            uvicorn_pid,
            ctx.artifact_dir,
        )
        web_res = await _flow_web_ui_playwright_cdp(
            client,
            base_url,
            ctx.run_id,
            ctx.artifact_dir,
        )
    return (
        {
            "health_check": health_res,
            "order_create_and_fetch": create_res,
            "order_lifecycle_transition": lifecycle_res,
            "live_chaos_and_redaction": chaos_res,
            "live_tachyon_profile": profile_res,
            "web_ui_playwright_cdp": web_res,
        },
        winners,
    )


def _poll_tmux_marker(session: str, marker: str) -> str:
    deadline = time.monotonic() + TMUX_TIMEOUT_SECONDS
    plain_output = ""
    while time.monotonic() < deadline:
        cap = subprocess.run(
            ["tmux", "capture-pane", "-t", session, "-p"],
            capture_output=True,
            text=True,
            check=False,
        )
        _require(
            cap.returncode == 0,
            f"tmux lost the pane before {marker!r}: {cap.stderr.strip()}\n{plain_output}",
        )
        plain_output = cap.stdout
        if marker in plain_output.splitlines():
            return plain_output
        time.sleep(0.1)
    msg = f"tmux timed out waiting for marker {marker!r}:\n{plain_output}"
    raise RuntimeError(msg)


def _flow_cli_tmux_pty(venv_refsvc: Path, artifact_dir: Path) -> dict[str, object]:
    """Catch Ctrl-C in the reporting shell while leaving the CLI's SIGINT handler intact."""
    _require(shutil.which("tmux") is not None, "tmux is required for cli_tmux_pty verification")
    session = f"refsvc-live-{os.getpid()}-{int(time.time())}"
    cli_port = _find_free_port()
    quoted = shlex.quote(str(venv_refsvc))
    shell_script = (
        f"{quoted} --version; printf 'LIVE_EXIT=%s\\n' $?; "
        f"{quoted} --bad-flag 2>&1; printf 'BAD_EXIT=%s\\n' $?; "
        "trap ':' INT; "
        f"{quoted} --host 127.0.0.1 --port {cli_port}; "
        "printf 'SERVER_EXIT=%s\\nLIVE_TMUX_%s\\n' $? DONE; "
        "sleep 30"
    )
    plain_output = ""
    ansi_output = ""
    try:
        subprocess.run(
            [
                "tmux",
                "new-session",
                "-d",
                "-s",
                session,
                "-x",
                "120",
                "-y",
                "40",
                "/bin/sh",
                "-c",
                shell_script,
            ],
            check=True,
        )
        _wait_for_health(f"http://127.0.0.1:{cli_port}")
        subprocess.run(["tmux", "send-keys", "-t", session, "C-c"], check=True)
        plain_output = _poll_tmux_marker(session, "LIVE_TMUX_DONE")
        ansi_cap = subprocess.run(
            ["tmux", "capture-pane", "-t", session, "-p", "-e"],
            capture_output=True,
            text=True,
            check=True,
        )
        ansi_output = ansi_cap.stdout
    finally:
        subprocess.run(
            ["tmux", "kill-session", "-t", session],
            capture_output=True,
            check=False,
        )

    has_session = subprocess.run(
        ["tmux", "has-session", "-t", session],
        capture_output=True,
        check=False,
    )
    session_cleaned = has_session.returncode != 0
    _require(session_cleaned, f"tmux session {session} remained alive after cleanup")

    capture_path = artifact_dir / "tmux_cli.txt"
    capture_path.write_text(ansi_output, encoding="utf-8")

    lines = {line.strip() for line in plain_output.splitlines()}
    _require("refsvc 0.1.0" in lines, f"Missing exact version line in tmux:\n{plain_output}")
    _require("LIVE_EXIT=0" in lines, f"Missing exact LIVE_EXIT=0 line in tmux:\n{plain_output}")
    _require("BAD_EXIT=2" in lines, f"Missing exact BAD_EXIT=2 line in tmux:\n{plain_output}")
    _require("SERVER_EXIT=0" in lines, f"Missing clean Ctrl-C SERVER_EXIT=0:\n{plain_output}")
    return {
        "status": "passed",
        "session_cleaned": session_cleaned,
        "artifact": capture_path.name,
        "version_exit_code": 0,
        "bad_flag_exit_code": 2,
        "ctrl_c_exit_code": 0,
    }


def _decode_otlp_spans(packets: list[CapturedOtlpPacket]) -> list[DecodedSpan]:
    decoded: list[DecodedSpan] = []
    for pkt in packets:
        req = ExportTraceServiceRequest()
        req.ParseFromString(pkt.decoded_bytes())
        for resource_span in req.resource_spans:
            for scope_span in resource_span.scope_spans:
                for span in scope_span.spans:
                    attrs: dict[str, str] = {}
                    for kv in span.attributes:
                        val_kind = kv.value.WhichOneof("value")
                        if val_kind == "string_value":
                            attrs[kv.key] = kv.value.string_value
                        elif val_kind == "int_value":
                            attrs[kv.key] = str(kv.value.int_value)
                        elif val_kind == "bool_value":
                            attrs[kv.key] = str(kv.value.bool_value)
                    decoded.append(DecodedSpan(name=span.name, attributes=attrs))
    return decoded


def _verify_logs_and_otlp(
    log_path: Path,
    packets: list[CapturedOtlpPacket],
    artifact_dir: Path,
) -> tuple[dict[str, object], dict[str, object]]:
    log_text = log_path.read_text(encoding="utf-8", errors="replace")
    log_lines = log_text.splitlines()
    traceback_found = "Traceback (most recent call last)" in log_text
    error_lines = [line for line in log_lines if " 500 " in line or "ERROR:" in line]
    log_leaked = CANARY_MARKER in log_text or CANARY_EMAIL in log_text

    _require(not traceback_found, f"Traceback detected in {log_path}")
    _require(not error_lines, f"Server 500/ERROR lines detected: {error_lines[:5]}")
    _require(not log_leaked, f"Canary value leaked into {log_path}")

    _require(len(packets) > 0, "Zero OTLP trace packets reached the local OTLP receiver")
    decoded_spans = _decode_otlp_spans(packets)
    span_names = {span.name for span in decoded_spans}
    missing_spans = sorted(EXPECTED_OTLP_SPANS - span_names)
    _require(not missing_spans, f"Expected OTLP spans missing: {missing_spans}")

    serialized_spans = json.dumps(
        [{"name": s.name, "attributes": s.attributes} for s in decoded_spans]
    )
    canary_bytes = CANARY_MARKER.encode("utf-8")
    email_bytes = CANARY_EMAIL.encode("utf-8")
    otlp_leaked = any(
        canary_bytes in raw or email_bytes in raw
        for pkt in packets
        for raw in (pkt.raw_bytes, pkt.decoded_bytes())
    )
    control_present = CONTROL_MARKER in serialized_spans
    scrub_marker_present = "[Scrubbed" in serialized_spans

    _require(control_present, "Positive-control benign channel marker missing from OTLP spans")
    _require(scrub_marker_present, "Positive-control [Scrubbed] marker missing from OTLP spans")
    _require(not otlp_leaked, "Canary secret or email leaked into OTLP telemetry payload")

    packets_path = artifact_dir / "otlp_packets.json"
    packets_path.write_text(
        json.dumps(
            {
                "packet_count": len(packets),
                "span_count": len(decoded_spans),
                "unique_span_names": sorted(span_names),
                "sample_spans": [
                    {"name": s.name, "attributes": s.attributes} for s in decoded_spans[:25]
                ],
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    log_summary: dict[str, object] = {
        "line_count": len(log_lines),
        "error_lines": len(error_lines),
        "traceback_found": traceback_found,
        "canary_leaked": log_leaked,
    }
    otlp_summary: dict[str, object] = {
        "packet_count": len(packets),
        "span_count": len(decoded_spans),
        "total_bytes": sum(pkt.byte_length for pkt in packets),
        "paths": sorted({pkt.path for pkt in packets}),
        "control_marker_present": control_present,
        "scrub_marker_present": scrub_marker_present,
        "canary_leaked": otlp_leaked,
    }
    return log_summary, otlp_summary


def _render_summary_markdown(report: dict[str, Any]) -> str:
    otlp = report.get("otlp", {})
    server_log = report.get("server_log", {})
    lines = [
        "# Live Verification Proof Summary",
        "",
        f"- **Status:** `{report['status']}`",
        f"- **Timestamp (UTC):** `{report['timestamp_utc']}`",
        f"- **Git SHA:** `{report['git_sha']}`",
        f"- **Python:** `{report['python_version']}`",
        f"- **uv.lock SHA-256:** `{report['uv_lock_sha256'][:16]}`",
        (
            f"- **Built wheel:** `{report.get('wheel_name', 'unbuilt')}` "
            f"(`{str(report.get('wheel_sha256', ''))[:16]}`)"
        ),
        (
            f"- **OTLP:** `{otlp.get('packet_count', 0)}` packets, "
            f"`{otlp.get('span_count', 0)}` decoded spans, "
            f"scrubbed: `{otlp.get('scrub_marker_present', False)}`, "
            f"leaked: `{otlp.get('canary_leaked', False)}`"
        ),
        (
            f"- **Uvicorn log:** `{server_log.get('line_count', 0)}` lines, "
            f"`{server_log.get('error_lines', 0)}` errors, "
            f"leaked: `{server_log.get('canary_leaked', False)}`"
        ),
        "",
        "## Flows",
        "",
        "| Flow ID | Status | Details |",
        "| --- | --- | --- |",
    ]
    for flow_id, details in report.get("flows", {}).items():
        compact = json.dumps(details, sort_keys=True)
        lines.append(f"| `{flow_id}` | `{details.get('status', 'unknown')}` | `{compact}` |")
    if report.get("error"):
        lines.extend(["", "## Error", "", f"`{report['error']}`"])
    lines.append("")
    return "\n".join(lines)


def _persist_report(artifact_dir: Path, report: dict[str, Any]) -> None:
    artifact_hashes = {
        path.name: _sha256_file(path)
        for path in sorted(artifact_dir.iterdir())
        if path.is_file() and path.name not in {"report.json", "summary.md"}
    }
    report["artifact_sha256"] = artifact_hashes
    (artifact_dir / "report.json").write_text(
        json.dumps(report, indent=2) + "\n",
        encoding="utf-8",
    )
    (artifact_dir / "summary.md").write_text(
        _render_summary_markdown(report),
        encoding="utf-8",
    )


def _run_live_servers(ctx: LiveRunContext) -> dict[str, dict[str, object]]:
    env = _hermetic_env(
        {
            "REFSVC_DATABASE_URL": f"sqlite+aiosqlite:///{ctx.db_path}",
            "REFSVC_OTLP_ENDPOINT": ctx.otlp_endpoint,
            "REFSVC_DEFAULT_TAX_BPS": "1000",
        }
    )
    api_port_1 = _find_free_port()
    base_url_1 = f"http://127.0.0.1:{api_port_1}"
    with ctx.log_path.open("w", encoding="utf-8") as log_file:
        proc1 = _start_uvicorn(ctx.venv_python, ctx.tmp_dir, api_port_1, env, log_file)
        try:
            _wait_for_health(base_url_1, proc1)
            flow_results, winners = asyncio.run(
                _run_primary_server_flows(ctx, base_url_1, proc1.pid)
            )
        finally:
            _stop_process(proc1)

        api_port_2 = _find_free_port()
        base_url_2 = f"http://127.0.0.1:{api_port_2}"
        proc2 = _start_uvicorn(ctx.venv_python, ctx.tmp_dir, api_port_2, env, log_file)
        try:
            _wait_for_health(base_url_2, proc2)
            flow_results["order_race_and_restart"] = asyncio.run(
                _verify_restart_persistence(base_url_2, winners)
            )
        finally:
            _stop_process(proc2)

    return flow_results


def run_live_verification(output_dir: Path | None = None) -> Path:
    """Boot the locked built wheel and execute every feature-map flow with proof artifacts."""
    flows = load_feature_map(FEATURE_MAP_PATH)
    mapped_routes = _mapped_api_routes(flows)
    now = datetime.now(tz=UTC)
    run_id = now.strftime("%Y%m%dT%H%M%SZ")
    artifact_dir = output_dir if output_dir is not None else ARTIFACTS_ROOT / run_id
    artifact_dir.mkdir(parents=True, exist_ok=True)
    log_path = artifact_dir / "uvicorn.log"

    report: dict[str, Any] = {
        "status": "failed",
        "timestamp_utc": now.isoformat(),
        "git_sha": _git_sha(),
        "python_version": platform.python_version(),
        "uv_lock_sha256": _sha256_file(LOCK_PATH) if LOCK_PATH.is_file() else "missing",
        "flows": {},
    }

    otlp_receiver = LocalOtlpReceiver()
    otlp_receiver.start()
    try:
        with tempfile.TemporaryDirectory(prefix="refsvc-live-") as raw_tmp:
            tmp_dir = Path(raw_tmp)
            venv_python, venv_refsvc, wheel_name, wheel_sha256 = _build_locked_isolated_venv(
                tmp_dir
            )
            report["wheel_name"] = wheel_name
            report["wheel_sha256"] = wheel_sha256
            db_path = _migrate_temp_db(venv_python, tmp_dir)

            live_ctx = LiveRunContext(
                venv_python=venv_python,
                tmp_dir=tmp_dir,
                db_path=db_path,
                otlp_endpoint=otlp_receiver.endpoint,
                run_id=run_id,
                mapped_routes=mapped_routes,
                artifact_dir=artifact_dir,
                log_path=log_path,
            )
            flow_results = _run_live_servers(live_ctx)
            flow_results["cli_tmux_pty"] = _flow_cli_tmux_pty(venv_refsvc, artifact_dir)
            report["flows"] = flow_results

        log_summary, otlp_summary = _verify_logs_and_otlp(
            log_path,
            otlp_receiver.packets(),
            artifact_dir,
        )
        report["otlp"] = otlp_summary
        report["server_log"] = log_summary
        report["status"] = "passed"
    except Exception as exc:
        report["error"] = str(exc)
        raise
    finally:
        otlp_receiver.stop()
        _persist_report(artifact_dir, report)

    print(f"live verification passed -> {artifact_dir}")
    print(
        json.dumps(
            {
                "flows_passed": len(report["flows"]),
                "otlp_packets": report["otlp"]["packet_count"],
                "otlp_spans": report["otlp"]["span_count"],
                "p95_ms": report["flows"]["live_chaos_and_redaction"]["p95_ms"],
                "tachyon_bytes": report["flows"]["live_tachyon_profile"]["size_bytes"],
                "artifact_dir": str(artifact_dir),
            }
        )
    )
    return artifact_dir


def main() -> int:
    """CLI entrypoint for live verification."""
    parser = argparse.ArgumentParser()
    parser.add_argument("--output-dir", type=Path, default=None)
    args = parser.parse_args()
    run_live_verification(output_dir=args.output_dir)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
