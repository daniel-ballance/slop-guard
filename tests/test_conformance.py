"""Opt-in cross-language report contract, including independent transition inventory checks."""

import hashlib
import json
import subprocess
from pathlib import Path

import pytest

from slop_guard.cli import main
from slop_guard.conformance import MANIFEST, evaluate_conformance


def digest(data: str) -> str:
    return hashlib.sha256(data.encode()).hexdigest()


def evidence(root: Path, *, path="src/order.py", floor=2):
    (root / "src").mkdir(exist_ok=True)
    (root / "verification").mkdir(exist_ok=True)
    (root / "src/order.py").write_text("price = 1\n")
    files = {path: digest("price = 1\n")}
    area = {
        "name": "order",
        "covered_sha256": files,
        "conformance": {
            "transitions_sha256": digest("commit\nreserve\n"),
            "min_sequences": floor,
            "negative_fixtures": ["stale-version"],
        },
    }
    manifest = json.dumps({"version": 1, "areas": [area]})
    (root / MANIFEST).write_text(manifest)
    return {
        "version": 1,
        "manifest_sha256": digest(manifest),
        "areas": [
            {
                "name": "order",
                "covered_sha256": files,
                "expected": ["reserve", "commit"],
                "exercised": ["commit", "reserve"],
                "sequences": ["reserve,cancel", "reserve,commit"],
                "detected": ["stale-version"],
                "counterexamples": [],
            }
        ],
    }


def test_conformance_cli_pins_manifest_and_cannot_grandfather(tmp_path, capsys):
    raw = evidence(tmp_path)
    report = tmp_path / "report.json"
    report.write_text(json.dumps(raw))
    for cmd in [
        ["init", "-q"],
        ["add", "."],
        ["-c", "user.name=Test", "-c", "user.email=test@example.org", "commit", "-qm", "base"],
    ]:
        subprocess.run(["git", *cmd], check=True, cwd=tmp_path)
    args = ["check", str(tmp_path), "--json", "--base", "HEAD", "--conformance-report", report.name]
    assert main(args) == 0
    summary = json.loads(capsys.readouterr().out)["gates"]["conformance"]["order"]
    assert summary == {"transitions": 2, "sequences": 2, "detected": 1}
    report.write_text(json.dumps(evidence(tmp_path, floor=1)))
    assert main(args) == 1
    result = json.loads(capsys.readouterr().out)
    assert result["violations"][0]["rule"] == "conformance-gate-failed"
    assert result["violations"][0]["blocking"] is True
    assert main([*args, "--conformance-report", report.name]) == 2


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("expected", []),
        ("exercised", ["commit", "commit"]),
        ("exercised", ["commit", "other"]),
        ("expected", ["commit"]),
        ("counterexamples", ["reopened"]),
        ("detected", []),
        ("detected", ["other"]),
        ("sequences", ["commit"]),
        ("sequences", ["x", "x"]),
        ("sequences", [1, 2]),
        ("covered_sha256", {}),
        ("name", "other"),
        ("skipped", True),
    ],
)
def test_bad_area(tmp_path, field, value):
    data = evidence(tmp_path)
    data["areas"][0][field] = value
    report = tmp_path / "report.json"
    report.write_text(json.dumps(data))
    assert evaluate_conformance(tmp_path, report)[1]


@pytest.mark.parametrize("floor", [0, -1, True, "1", None, 1.0, float("nan")])
def test_invalid_floor(tmp_path, floor):
    report = tmp_path / "report.json"
    report.write_text(json.dumps(evidence(tmp_path, floor=floor)))
    assert evaluate_conformance(tmp_path, report)[1]


def test_report_inventory_is_bound_to_disk(tmp_path):
    data = evidence(tmp_path)
    report = tmp_path / "report.json"
    good = json.dumps(data)
    for text in (
        "{",
        good.replace('"version": 1', '"version": 0, "version": 1'),
        json.dumps({**data, "areas": data["areas"] * 2}),
        json.dumps({**data, "manifest_sha256": "0" * 64}),
    ):
        report.write_text(text)
        assert evaluate_conformance(tmp_path, report)[1]
    report.write_text(good)
    (tmp_path / "src/order.py").write_text("price = 2\n")
    assert evaluate_conformance(tmp_path, report)[1]
    report.write_text(json.dumps(evidence(tmp_path, path="src/../src/order.py")))
    assert evaluate_conformance(tmp_path, report)[1]
    (tmp_path / "alias").symlink_to(tmp_path / "src", target_is_directory=True)
    report.write_text(json.dumps(evidence(tmp_path, path="alias/order.py")))
    assert evaluate_conformance(tmp_path, report)[1]
    data = evidence(tmp_path)
    data["areas"][0].update(expected=["commit"], exercised=["commit"])
    report.write_text(json.dumps(data))
    assert evaluate_conformance(tmp_path, report)[1]


def test_approved_manifest_keeps_the_reviewed_floor_and_fixtures(tmp_path):
    base = evidence(tmp_path)
    report = tmp_path / "report.json"
    for cmd in [
        ["init", "-q"],
        ["add", "."],
        ["-c", "user.name=Test", "-c", "user.email=test@example.org", "commit", "-qm", "base"],
    ]:
        subprocess.run(["git", *cmd], check=True, cwd=tmp_path)

    def check(raw: dict, *, approved: bool = True) -> str:
        report.write_text(json.dumps(raw))
        _, findings = evaluate_conformance(tmp_path, report, "HEAD", approved=approved)
        return findings[0].message if findings else ""

    lowered = evidence(tmp_path, floor=1)
    assert check(lowered, approved=False) == "Unapproved conformance manifest change vs --base"
    assert check(lowered) == ""
    lowered["areas"][0]["sequences"] = ["reserve,commit"]
    assert check(lowered) == "Sequence floor of the reviewed base (2) still applies to this change"

    manifest = json.loads((tmp_path / MANIFEST).read_text())
    manifest["areas"][0]["conformance"]["negative_fixtures"] = ["fresh"]
    (tmp_path / MANIFEST).write_text(json.dumps(manifest))
    swapped = json.loads(json.dumps({**base, "manifest_sha256": digest(json.dumps(manifest))}))
    swapped["areas"][0]["detected"] = ["fresh"]
    assert "Negative fixtures of the reviewed base still apply" in check(swapped)
    swapped["areas"][0]["detected"] = ["fresh", "stale-version"]
    assert check(swapped) == ""
    swapped["areas"][0]["detected"] = ["fresh", "stale-version", "invented"]
    assert check(swapped) == "Negative fixture mismatch"
