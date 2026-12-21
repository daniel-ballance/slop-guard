"""A project's own suite can use automatic challenges and bounded failure diagnostics."""

import json
import subprocess
import tomllib

import pytest
from adoption_fixtures import GOOD, project

from slop_guard.adoption import adapter, diagnostics, noise, provision, rule_review, setup
from slop_guard.adoption.inventory import POLICY, inspect_project


def test_resume_connects_existing_suite_but_preserves_explicit_launcher(tmp_path):
    project(tmp_path)
    policy = tmp_path / POLICY
    original = policy.read_text().partition("[python]")[2]
    policy.write_text("[python]" + original)
    tasks = f"[python]\nsuite={json.dumps(GOOD)}\n[python.checks]\n"
    (tmp_path / adapter.TASKS).write_text(tasks)
    changes = setup.propose(inspect_project(tmp_path), setup.Options(tasks=True))
    assert (
        tomllib.loads(changes.contents[POLICY])["python-verification"]["runner"]
        == setup.TASK_RUNNER
    )
    assert adapter.TASKS not in changes.contents
    custom = ["python", setup.ADAPTER]
    policy.write_text(f"[python-verification]\nrunner={json.dumps(custom)}\n[python]" + original)
    changes = setup.Changes()
    provision.provision(inspect_project(tmp_path), changes)
    assert POLICY not in changes.contents
    assert any(json.dumps(setup.TASK_RUNNER) in w and "suite" in w for w in changes.warnings)


def test_advice_only_suggests_equivalent_unambiguous_edits(tmp_path):
    repo = project(tmp_path)
    file = tmp_path / "src/rates.py"
    file.write_text("total = days * 1200\n")
    probe = {
        "source": "src/rates.py",
        "capability": "examples",
        "current": "days * 1200",
        "defect": "days * 1250",
    }
    settings = {"probe": [probe]}
    notes = rule_review.warnings(repo, "python", settings)
    assert len(notes) == 1
    assert "{{id}} * 1200" in notes[0]
    assert "{{id}} * 1250" in notes[0]
    file.write_text("total = days * 1200 + hours * 1200\n")
    assert not rule_review.warnings(repo, "python", settings)
    probe.update(current="total = days * 1200", defect="total = days * 1250")
    assert 'current = "days * 1200"' in rule_review.warnings(repo, "python", settings)[0]
    probe["capability"] = "supply"
    assert not rule_review.warnings(repo, "python", settings)


def test_failed_suite_forwards_output_and_reports_only_counts(tmp_path, capfdbinary):
    repo = project(tmp_path)
    plan = {"engine": "python", "checks": [], "reports": ["junit.xml"]}
    command = [
        *GOOD[:-1],
        (
            "import sys;print('x'*70000);"
            "print('FAIL [0.001s]: test_rate (rates.Rate) (x=1)\\n'*20,end='');"
            "sys.stderr.write('last');sys.exit(7)"
        ),
    ]
    with pytest.raises(subprocess.CalledProcessError) as error:
        adapter._run(plan, tmp_path, {"suite": command}, None)
    output = capfdbinary.readouterr().err
    assert error.value.returncode == 7
    assert b"last" in output
    assert output.count(b"FAIL") == 20
    raw = (tmp_path / "failure.json").read_text()
    assert "test_rate" not in raw
    failure = diagnostics.diagnose(repo, plan, {"failure.json": raw}, {}, [])
    assert failure["exit_code"] == 7
    assert failure["noise"] == {
        "output_bytes": len(output),
        "output_lines": 22,
        "largest_heading_group": 20,
    }
    assert len(noise.advice(failure)) == 2
    assert not noise.advice({"noise": noise.measure({"suite_output": {"output_bytes": True}}, [])})
    cases = [{"case": f"rates::price[{i}]"} for i in range(20)]
    assert len(noise.advice({"noise": noise.measure({}, cases)})) == 1
