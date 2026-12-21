"""Run project checks only during verify. Rebuild the verdict from raw reports on replay."""

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from slop_guard.verification.plan import Plan, git


def receipt_path(root: Path, explicit: str | None, plan: Plan) -> Path:
    if explicit is not None:
        return root / explicit
    scope = hashlib.sha256(plan["project"].encode()).hexdigest()[:16]
    profile = plan.get("profile")
    suffix = f"-{profile}" if profile is not None else ""
    location = git(root, "rev-parse", "--git-path", f"slop-guard-python-{scope}{suffix}.json")
    return root / os.fsdecode(location.rstrip())


def _save(path: Path, data: dict[str, object]) -> None:
    if path.is_symlink():
        msg = "Invalid receipt destination"
        raise ValueError(msg)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        stream.write(json.dumps(data).encode())
    Path(stream.name).replace(path)


def collect(root: Path, path: Path, plan: Plan) -> float:
    if path.exists():
        if not path.is_file() or path.is_symlink():
            msg = "Invalid receipt destination"
            raise ValueError(msg)
        data = json.loads(path.read_bytes())
        if not isinstance(data, dict) or "plan" not in data or "reports" not in data:
            msg = "Refusing to overwrite a file that is not a verification receipt"
            raise ValueError(msg)
        _save(path, {"plan": plan, "reports": {}, "exit_code": None})
    with tempfile.TemporaryDirectory(prefix="slop-guard-run-") as folder:
        env = {**os.environ, "SLOP_GUARD_EVIDENCE": folder, "SLOP_GUARD_PLAN": json.dumps(plan)}
        env["SLOP_GUARD_SCANNER_PYTHON"] = sys.executable
        start = time.monotonic()
        result = subprocess.run(
            [arg.replace("{evidence}", folder) for arg in plan["runner"]],
            cwd=root,
            env=env,
            stdout=2,
            stdin=subprocess.DEVNULL,
            check=False,
        )
        elapsed = round(time.monotonic() - start, 6)
        reports = {}
        extra = "failure.json" if result.returncode else "timings.json"
        names = [*plan["reports"], extra]
        for name in names:
            file = Path(folder) / name
            if file.is_file() and not file.is_symlink():
                reports[name] = file.read_text(encoding="utf-8")
    _save(
        path,
        {
            "plan": plan,
            "reports": reports,
            "report_sha256": {
                name: hashlib.sha256(raw.encode()).hexdigest() for name, raw in reports.items()
            },
            "exit_code": result.returncode,
            "runner_seconds": elapsed,
            "run_id": os.getenv("GITHUB_RUN_ID"),
            "attempt": os.getenv("GITHUB_RUN_ATTEMPT"),
        },
    )
    return elapsed


def replay(path: Path, plan: Plan, folder: Path) -> tuple[list[str], dict[str, str]]:
    if not path.is_file() or path.is_symlink():
        return ["Missing verification receipt. Run verify first."], {}
    receipt = json.loads(path.read_bytes())
    if not isinstance(receipt, dict) or receipt.get("plan") != plan:
        return ["Stale evidence. Rerun verify for this exact change and policy."], {}
    errors = []
    for variable, key in (("GITHUB_RUN_ID", "run_id"), ("GITHUB_RUN_ATTEMPT", "attempt")):
        if os.getenv(variable) is not None and receipt.get(key) != os.environ[variable]:
            errors.append(f"Receipt belongs to another CI {key}.")
    code = receipt.get("exit_code")
    if type(code) is not int or code:
        errors.append(f"Project checks failed (exit {code!r}).")
    reports = receipt.get("reports")
    digests = {}
    names = list(plan["reports"])
    extra = "failure.json" if code else "timings.json"
    if isinstance(reports, dict) and extra in reports:
        names.append(extra)
    for name in names:
        raw = reports.get(name) if isinstance(reports, dict) else None
        if not isinstance(raw, str):
            hint = (
                "Emit LCOV with project-relative SF and DA records even on a clean full run."
                if name == "coverage.info"
                else "Have the runner emit it in SLOP_GUARD_EVIDENCE."
            )
            errors.append(f"Missing {name}. {hint}")
            continue
        (folder / name).write_text(raw, encoding="utf-8")
        digests[name] = hashlib.sha256(raw.encode()).hexdigest()
    if receipt.get("report_sha256") != digests:
        errors.append("Report digest mismatch. Rerun verify.")
    return errors, digests
