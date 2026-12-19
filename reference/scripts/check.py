"""Thin project check runner delegating structural/JUnit/mutmut gates to isolated slop-guard."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SLOP_GUARD_FROM = os.environ.get("SLOP_GUARD_FROM", str(ROOT.parent))
MIN_MUTATION_SCORE = "0.80"
MIN_TIER2_TESTS = "18"
TIER_FAST = 1
TIER_PR = 2


def _run(cmd: list[str], *, cwd: Path = ROOT) -> None:
    print(f"+ {' '.join(cmd)}")
    env = os.environ.copy()
    if "pytest" in cmd:
        env.pop("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT", None)
        env.pop("OTEL_EXPORTER_OTLP_TRACES_PROTOCOL", None)
    subprocess.run(cmd, cwd=cwd, check=True, env=env)


def _slop_guard_cmd(*extra_args: str) -> list[str]:
    return [
        "uvx",
        "--python",
        "3.15",
        "--from",
        SLOP_GUARD_FROM,
        "slop-guard",
        *extra_args,
    ]


def _publish(source: Path, name: str) -> None:
    folder = os.environ.get("SLOP_GUARD_EVIDENCE")
    if folder is not None:
        shutil.copyfile(source, Path(folder) / name)


def run_live() -> None:
    """Live gate: locked built wheel + Uvicorn + DB + OTLP + Tachyon + Playwright/CDP + tmux."""
    command = ["uv", "run", "--locked", "python", "scripts/verify_live.py"]
    folder = os.environ.get("SLOP_GUARD_EVIDENCE")
    if folder is None:
        _run(command)
        return
    target = Path(folder)
    _run([*command, "--output-dir", str(target)])
    report = json.loads((target / "report.json").read_text())
    if report["status"] != "passed":
        msg = "Live verification incomplete"
        raise RuntimeError(msg)
    suite = ET.Element("testsuite", name="live")
    for name in report["flows"]:
        ET.SubElement(suite, "testcase", name=name)
    ET.ElementTree(suite).write(target / "checks.xml", encoding="utf-8")


def _check_mutmut_threshold() -> None:
    _run(["uv", "run", "--locked", "mutmut", "run", "--max-children", "2"])
    proc = subprocess.run(
        ["uv", "run", "--locked", "mutmut", "results", "--all", "true"],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
    )
    with tempfile.TemporaryDirectory(prefix="refsvc-mutmut-") as tmp_dir:
        results_file = Path(tmp_dir) / "mutmut_results.txt"
        results_file.write_text(proc.stdout, encoding="utf-8")
        _publish(results_file, "mutation.txt")
        _run(
            _slop_guard_cmd(
                "check",
                ".",
                "--mutmut-results",
                str(results_file),
                "--mutmut-min-score",
                MIN_MUTATION_SCORE,
            )
        )


def run_tier_1() -> None:
    """Fast inner loop: autofix + static + isolated slop-guard + unit tests."""
    _run(["uv", "run", "--locked", "ruff", "check", "--fix", "."])
    _run(["uv", "run", "--locked", "ruff", "format", "."])
    _run(["uv", "run", "--locked", "ty", "check"])
    _run(["uv", "run", "--locked", "tach", "check"])
    _run(["uv", "run", "--locked", "tach", "check-external"])
    _run(["uv", "run", "--locked", "ast-grep", "scan"])
    _run(["uv", "run", "--locked", "rumdl", "check", "."])
    _run(_slop_guard_cmd("check", "."))
    _run(["uv", "run", "--locked", "pytest", "tests/test_guardrails.py", "tests/unit", "-n", "2"])


def run_conformance(*, formal: bool = False) -> None:
    """Generate and gate a fresh report in isolation from the working tree."""
    with tempfile.TemporaryDirectory(prefix="refsvc-conformance-") as tmp:
        report = str(Path(tmp) / "orders.json")
        cmd = [
            "uv",
            "run",
            "--locked",
            "python",
            "-m",
            "verification.conformance",
            "--report",
            report,
        ]
        if formal:
            cmd.append("--formal")
        _run(cmd)
        _publish(Path(report), "conformance.json")
        _run(_slop_guard_cmd("check", ".", "--conformance-report", report))


def run_tier_2(*, live: bool = True) -> None:
    """PR merge gate: strict static + coverage + JUnit zero-skip via slop-guard + live harness."""
    _run(["uv", "run", "--locked", "ruff", "check", "."])
    _run(["uv", "run", "--locked", "ruff", "format", "--check", "."])
    _run(["uv", "run", "--locked", "ty", "check"])
    _run(["uv", "run", "--locked", "tach", "check"])
    _run(["uv", "run", "--locked", "tach", "check-external"])
    _run(["uv", "run", "--locked", "ast-grep", "scan"])
    _run(["uv", "run", "--locked", "ast-grep", "test"])
    _run(["uv", "run", "--locked", "rumdl", "check", "."])
    _run(["uv", "run", "--locked", "python", "verification/check_sync.py"])
    _run(
        [
            "uv",
            "run",
            "--locked",
            "vulture",
            "src",
            "--min-confidence",
            "85",
            "--ignore-names",
            "cls",
        ]
    )
    with tempfile.TemporaryDirectory(prefix="refsvc-junit-") as tmp_dir:
        junit_all = Path(tmp_dir) / "junit.xml"
        _run(
            [
                "uv",
                "run",
                "--locked",
                "pytest",
                "tests/test_guardrails.py",
                "tests/unit",
                "tests/properties",
                "tests/integration",
                "tests/perf",
                "--hypothesis-profile=ci",
                "--timeout=120",
                "--cov=refsvc",
                "--cov-fail-under=85",
                "--cov-report=term",
                f"--cov-report=lcov:{tmp_dir}/coverage.info",
                f"--junitxml={junit_all}",
            ]
        )
        _publish(junit_all, "junit.xml")
        _publish(Path(tmp_dir) / "coverage.info", "coverage.info")
        _run(
            _slop_guard_cmd(
                "check",
                ".",
                "--junit",
                str(junit_all),
                "--min-tests",
                MIN_TIER2_TESTS,
            )
        )
    run_conformance()
    if live:
        run_live()


def run_formal(*, require_lean: bool = False) -> None:
    """Opt-in formal verification gate: drift sync, formal ty, TLA+, Z3 proofs, CrossHair, Lean."""
    _run(["uv", "run", "--locked", "python", "verification/check_sync.py"])
    _run(["uv", "run", "--locked", "--group", "formal", "ty", "check", "verification/proofs"])
    run_conformance(formal=True)
    _run(["uv", "run", "--locked", "--group", "formal", "pytest", "verification/proofs/"])
    _run(
        [
            "uv",
            "run",
            "--locked",
            "--group",
            "formal",
            "pytest",
            "tests/properties/test_orders_properties.py",
            "-k",
            "discount",
            "--hypothesis-profile=crosshair",
            "--timeout=120",
        ]
    )
    if shutil.which("lake") is not None:
        _run(
            ["lake", "env", "lean", "-DwarningAsError=true", "OrderPricing.lean"],
            cwd=ROOT / "verification/lean",
        )
    elif require_lean:
        msg = "`lake` (Lean 4) is required by --require-lean but not installed on PATH."
        raise RuntimeError(msg)
    else:
        print("note: skipping optional Lean 4 proof (install elan/lake or pass --require-lean).")


def run_tier_3() -> None:
    """Heavy / nightly gate: Tier 2 + ratcheted mutmut domain mutation gate."""
    run_tier_2()
    _check_mutmut_threshold()


def main() -> int:
    """Dispatch the requested verification tier."""
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--tier", type=int, choices=(1, 2, 3), default=None)
    mode.add_argument("--planned", action="store_true")
    mode.add_argument("--live", action="store_true")
    mode.add_argument("--formal", action="store_true")
    parser.add_argument("--require-lean", action="store_true")
    args = parser.parse_args()
    if args.planned:
        plan = json.loads(os.environ["SLOP_GUARD_PLAN"])
        run_tier_2(live=bool(plan["checks"]))
        if "mutation" in plan["gates"]:
            _check_mutmut_threshold()
        if "formal" in plan["areas"]:
            run_formal()
        return 0
    if args.live:
        run_live()
        return 0
    if args.formal:
        run_formal(require_lean=args.require_lean)
        return 0
    selected_tier = TIER_FAST if args.tier is None else args.tier
    if selected_tier == TIER_FAST:
        run_tier_1()
    elif selected_tier == TIER_PR:
        run_tier_2()
    else:
        run_tier_3()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
