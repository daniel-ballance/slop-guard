"""Deterministic performance proxy gates: PEP 810 lazy import, importtime, and allocation."""

import re
import subprocess
import sys
import tracemalloc

import pytest

from refsvc.domain import OrderLine, compute_order_total

MAX_CLI_IMPORTTIME_US = 250_000


@pytest.mark.perf
def test_cli_startup_keeps_heavy_dependencies_lazy_and_within_importtime_budget():
    proc = subprocess.run(
        [
            sys.executable,
            "-X",
            "importtime",
            "-c",
            (
                "import sys; "
                "import refsvc.bootstrap.cli as cli; "
                "assert cli.main(['--version']) == 0; "
                "loaded = set(sys.modules); "
                "forbidden = {'uvicorn', 'fastapi', 'sqlalchemy', 'logfire'} & loaded; "
                "assert not forbidden, f'Eagerly imported: {forbidden}'"
            ),
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    assert "refsvc 0.1.0" in proc.stdout
    match = re.search(r"import time:\s+\d+\s+\|\s+(\d+)\s+\|\s+refsvc\.bootstrap\.cli", proc.stderr)
    assert match is not None, f"Missing importtime entry for cli:\n{proc.stderr}"
    cumulative_us = int(match.group(1))
    assert cumulative_us < MAX_CLI_IMPORTTIME_US, (
        f"CLI importtime {cumulative_us}us exceeded budget {MAX_CLI_IMPORTTIME_US}us"
    )


@pytest.mark.perf
def test_domain_pricing_allocation_budget():
    lines = tuple(OrderLine(sku=f"SKU-{i}", quantity=2, unit_price_cents=199) for i in range(50))
    compute_order_total(lines, discount_bps=500, tax_bps=800)

    tracemalloc.start()
    try:
        for _ in range(200):
            compute_order_total(lines, discount_bps=500, tax_bps=800)
        _current, peak_bytes = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()

    assert peak_bytes < 512 * 1024
