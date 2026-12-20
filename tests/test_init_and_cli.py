"""CLI and idempotent initializer tests across flat brownfield and src/ greenfield repos."""

import json
from pathlib import Path

from slop_guard.cli import main


def test_init_dry_run_and_idempotency_on_flat_brownfield_repo(tmp_path: Path, capsys):
    (tmp_path / "myapp").mkdir()
    (tmp_path / "myapp/__init__.py").write_text('"""App."""\n', encoding="utf-8")
    (tmp_path / "myapp/service.py").write_text("X = 1\n", encoding="utf-8")
    (tmp_path / "pyproject.toml").write_text(
        '[project]\nname = "myapp"\nversion = "0.1.0"\n\n[tool.ruff]\nline-length = 88\n',
        encoding="utf-8",
    )

    rc_dry = main(["init", str(tmp_path), "--dry-run", "--github", "--json"])
    assert rc_dry == 0
    dry_out = json.loads(capsys.readouterr().out)
    assert dry_out["dry_run"] is True
    assert not (tmp_path / ".github/workflows/slop-guard.yml").exists()

    rc_apply = main(["init", str(tmp_path), "--github"])
    assert rc_apply == 0
    capsys.readouterr()

    pyproject_text = (tmp_path / "pyproject.toml").read_text(encoding="utf-8")
    assert "line-length = 88" in pyproject_text
    assert "[tool.slop-guard]" not in pyproject_text
    sg_text = (tmp_path / "slop-guard.toml").read_text(encoding="utf-8")
    assert 'source_roots = ["myapp"]' in sg_text
    assert (tmp_path / ".github/workflows/slop-guard.yml").is_file()
    assert (tmp_path / ".github/CODEOWNERS").is_file()

    rc_again = main(["init", str(tmp_path), "--github", "--json"])
    assert rc_again == 0
    again_out = json.loads(capsys.readouterr().out)
    assert again_out["actions"] == []


def test_cli_explain_doctor_and_check_json(tmp_path: Path, capsys):
    assert main(["explain"]) == 0
    assert "no-shadow-tool-config" in capsys.readouterr().out

    assert main(["explain", "no-shadow-tool-config", "--json"]) == 0
    explained = json.loads(capsys.readouterr().out)
    assert explained["grandfatherable"] is False

    assert main(["explain", "nonexistent-rule"]) == 2
    capsys.readouterr()

    (tmp_path / "src/demo").mkdir(parents=True)
    (tmp_path / "src/demo/ok.py").write_text("VALUE = 1\n", encoding="utf-8")
    assert main(["doctor", str(tmp_path), "--json"]) == 0
    doc = json.loads(capsys.readouterr().out)
    assert doc["source_roots"] == ["src"]

    assert main(["check", str(tmp_path), "--json"]) == 0
    checked = json.loads(capsys.readouterr().out)
    assert checked["ok"] is True
    assert checked["violation_count"] == 0
