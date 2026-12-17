"""Project-specific verification contract tests (manifest sync and feature-map coverage)."""

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _load_module(name: str, rel_path: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel_path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_formal_manifest_sync_detects_drifted_source_files(tmp_path: Path):
    check_sync_mod = _load_module("refsvc_check_sync", "verification/check_sync.py")

    (tmp_path / "src/pkg").mkdir(parents=True)
    (tmp_path / "src/pkg/orders.py").write_text("X = 1\n", encoding="utf-8")
    (tmp_path / "verification").mkdir(parents=True)
    (tmp_path / "verification/manifest.json").write_text(
        '{"version": 1, "areas": [{"name": "orders", '
        '"covered_sha256": {"src/pkg/orders.py": "0000"}, "commands": []}]}',
        encoding="utf-8",
    )

    in_sync, results = check_sync_mod.check_sync(tmp_path)
    assert not in_sync
    assert results[0]["status"] == "drifted"

    check_sync_mod.update_manifest_hashes(tmp_path)
    in_sync_after, results_after = check_sync_mod.check_sync(tmp_path)
    assert in_sync_after
    assert results_after[0]["status"] == "in_sync"


def test_feature_map_matches_live_verifier():
    verify_live_mod = _load_module("refsvc_verify_live", "scripts/verify_live.py")
    flows = verify_live_mod.load_feature_map(ROOT / "verification/feature_map.yaml")
    assert len(flows) == len(verify_live_mod.FLOW_IDS)
    assert {flow["id"] for flow in flows} == verify_live_mod.FLOW_IDS
