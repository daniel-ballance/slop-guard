"""Dogfood tests proving slop-guard passes its own strict rules and guards reference/."""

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
    assert findings == [], "\n".join(f.format() for f in findings)
