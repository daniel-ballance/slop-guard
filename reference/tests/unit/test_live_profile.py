"""Regression tests for the live server profiler on restricted CI runners."""

import os
import runpy
import threading
from pathlib import Path

import httpx2
import pytest


async def test_tachyon_samples_from_server_parent_and_rejects_stale_output(tmp_path, monkeypatch):
    harness = runpy.run_path(str(Path(__file__).parents[2] / "scripts" / "verify_live.py"))
    parent = os.getpid()
    event_loop_thread = threading.get_ident()
    calls = []

    def sample(pid, collector, *, duration_sec, async_aware):
        assert os.getpid() == parent
        assert threading.get_ident() != event_loop_thread
        calls.append((pid, collector.sample_interval_usec, duration_sec, async_aware))

    def respond(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(201 if request.method == "POST" else 200)

    monkeypatch.setattr("profiling.sampling.sample.sample", sample)
    (tmp_path / "tachyon_flamegraph.html").write_text("uvicorn" * 100)
    async with httpx2.AsyncClient(
        base_url="http://localhost", transport=httpx2.MockTransport(respond)
    ) as client:
        with pytest.raises(RuntimeError, match="no server samples"):
            await harness["_flow_live_tachyon_profile"](client, 123, tmp_path)
    assert calls == [(123, 1000, 1, "running")]
