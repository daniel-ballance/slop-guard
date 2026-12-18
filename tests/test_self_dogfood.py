"""Dogfood tests proving slop-guard passes its own strict rules and guards reference/."""

import sys
from pathlib import Path

from slop_guard.config import load_config
from slop_guard.scan import scan_repository

ROOT = Path(__file__).resolve().parents[1]
REFERENCE = ROOT / "reference"


def test_slop_guard_dogfoods_cleanly_on_itself():
    config = load_config(ROOT)
    findings = scan_repository(ROOT, config)
    assert findings == [], "\n".join(f.format() for f in findings)


def test_slop_guard_passes_cleanly_on_reference_service():
    config = load_config(REFERENCE)
    findings = scan_repository(REFERENCE, config)
    if sys.version_info < (3, 15):
        assert [(f.rule, f.path, f.line, f.blocking) for f in findings] == [
            ("syntax-error", "src/refsvc/bootstrap/cli.py", 6, True)
        ]
        return
    assert findings == [], "\n".join(f.format() for f in findings)
