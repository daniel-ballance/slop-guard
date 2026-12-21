"""Reconstruct the current Git candidate in a disposable directory for independent replay."""

import hashlib
import json
import os
import shutil
import tempfile
from pathlib import Path

from slop_guard.adoption.engines import Reports, invoke, run
from slop_guard.adoption.inventory import Project, file_at, inspect_project
from slop_guard.git import GitTrustError, git_top_level, rev_parse_commit, run_git_bytes


def _git(root: Path, *args: str, data: bytes | None = None) -> bytes:
    result = run_git_bytes(root, list(args), data)
    if result.returncode:
        raise GitTrustError(os.fsdecode(result.stderr))
    return result.stdout


def _checkout(top: Path, destination: Path) -> None:
    _git(top, "clone", "-q", "--no-checkout", "--no-hardlinks", "--", str(top), str(destination))
    _git(destination, "update-ref", "--no-deref", "HEAD", rev_parse_commit(top, "HEAD"))
    stage = _git(top, "ls-files", "--stage", "-z")
    _git(destination, "update-index", "-z", "--index-info", data=stage)
    files = _git(top, "ls-files", "-cz", "--others", "--exclude-per-directory=.gitignore")
    for raw in set(files.split(b"\0")) - {b""}:
        name = os.fsdecode(raw)
        source = file_at(top, name)
        if source.is_file():
            path = destination / name
            path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, path)


def independent(project: Project, tip: str, reports: Reports) -> tuple[int, Reports]:
    top = git_top_level(project.root)
    if top is None:
        msg = "Independent replay needs a Git repository."
        raise GitTrustError(msg)
    with tempfile.TemporaryDirectory(prefix="guard-replay-") as folder:
        checkout = Path(folder).resolve() / "candidate"
        _checkout(top, checkout)
        candidate = inspect_project(checkout / project.root.relative_to(top))
        if candidate.engines != project.engines:
            msg = "Engine selection changed during full adoption."
            raise ValueError(msg)
        receipts = checkout.parent / "receipts"
        receipts.mkdir()
        for engine, report in reports.items():
            source = Path(str(report["receipt"]))
            shutil.copyfile(source, receipts / f"{engine}.json")
        code, replayed = run(candidate, "evidence", "--base", tip, "--full", receipts=receipts)
        if not code:
            probe_receipts(candidate, tip, replayed)
        for engine, replay in replayed.items():
            replay["receipt"] = reports[engine]["receipt"]
        return code, replayed


def _gate_probes(receipt: dict) -> list[tuple[dict, str]]:
    skipped = (
        '<testsuite tests="1" skipped="1"><testcase name="probe"><skipped/></testcase></testsuite>'
    )
    malformed = '<testsuite tests="1" skipped="1"><testcase name="probe"/></testsuite>'
    broken = [
        ("junit.xml", skipped, "junit-skipped-tests"),
        ("junit.xml", malformed, "junit-inconsistent-counts"),
    ]
    if "mutation.txt" in receipt["reports"]:
        broken.append(("mutation.txt", "guard.mutant: survived\n", "mutmut-score-below-threshold"))
    result = []
    for name, raw, rule in broken:
        reports = {**receipt["reports"], name: raw}
        hashes = {k: hashlib.sha256(v.encode()).hexdigest() for k, v in reports.items()}
        result.append(({**receipt, "reports": reports, "report_sha256": hashes}, f"[{rule}]"))
    return result


def probe_receipts(project: Project, tip: str, reports: Reports) -> None:
    """Require independent rejection for the right reason without executing project code."""
    for engine, report in reports.items():
        if not report.get("ok") or not report.get("receipt"):
            continue
        path = Path(str(report["receipt"]))
        receipt = json.loads(path.read_bytes())
        if "junit.xml" not in receipt["reports"] or not receipt["plan"].get("full"):
            continue
        stale = {**receipt, "plan": {**receipt["plan"], "diff_sha256": "stale"}}
        missing = {**receipt, "reports": dict(receipt["reports"])}
        del missing["reports"]["junit.xml"]
        gates = _gate_probes(receipt) if engine == "python" else []
        with tempfile.TemporaryDirectory() as folder:
            copy = Path(folder) / "challenge.json"
            for data, expected in (
                (stale, "Stale evidence."),
                (missing, "Missing junit.xml."),
                *gates,
            ):
                copy.write_text(json.dumps(data), encoding="utf-8")
                code, rejected = invoke(
                    engine,
                    project.root,
                    "evidence",
                    "--base",
                    tip,
                    "--full",
                    "--receipt",
                    str(copy),
                )
                reasons = rejected.get("missing")
                if (
                    code != 1
                    or not isinstance(reasons, list)
                    or not any(
                        expected in str(item)
                        if expected.startswith("[")
                        else str(item).startswith(expected)
                        for item in reasons
                    )
                ):
                    msg = f"{engine} did not reject the receipt probe as expected: {expected}"
                    raise ValueError(msg)
        report["receipt_probes"] = ["stale", "missing-junit"]
        report["gate_probes"] = [rule.strip("[]") for _, rule in gates]
