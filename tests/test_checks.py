"""Adversarial negative and positive probes for every slop-guard static check."""

from pathlib import Path

import pytest

from slop_guard.config import SlopGuardConfig, load_config
from slop_guard.scan import scan_repository


def _make_repo(tmp_path: Path, files: dict[str, str], lock_text: str = "") -> Path:
    for rel, content in files.items():
        target = tmp_path / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    if lock_text:
        (tmp_path / "uv.lock").write_text(lock_text, encoding="utf-8")
    return tmp_path


def _strict_config() -> SlopGuardConfig:
    return SlopGuardConfig(
        source_roots=("src",),
        test_roots=("tests",),
        domain_paths=("src/pkg/domain",),
        shim_paths=("src/pkg/_shims",),
        bootstrap_paths=("src/pkg/bootstrap",),
        forbidden_lazy_modules=("refsvc.db.models",),
        guardrails_test_exempt_paths=("tests/test_guardrails.py",),
    )


def test_empty_and_missing_src_trees_are_blocking(tmp_path: Path):
    missing = scan_repository(tmp_path, _strict_config())
    assert any(f.rule == "missing-src-tree" and f.blocking for f in missing)

    (tmp_path / "src").mkdir()
    empty = scan_repository(tmp_path, _strict_config())
    assert any(f.rule == "empty-src-tree" and f.blocking for f in empty)


def test_flat_layout_auto_detects_without_src_dir(tmp_path: Path):
    repo = _make_repo(
        tmp_path,
        {
            "myapp/__init__.py": '"""Flat package."""\n',
            "myapp/core.py": "VALUE = 1\n",
        },
    )
    cfg = load_config(repo)
    assert cfg.source_roots == ("myapp",)
    assert scan_repository(repo, cfg) == []


def test_workspace_discovery_skips_node_modules_but_checks_unignored_configs(tmp_path: Path):
    repo = _make_repo(
        tmp_path,
        {
            "pyproject.toml": (
                '[project]\nname = "ws"\nversion = "0.1.0"\n\n'
                '[tool.uv.workspace]\nmembers = ["pkg-a", "pkg-b"]\n'
            ),
            "pkg-a/pyproject.toml": '[project]\nname = "pkg-a"\nversion = "0.1.0"\n',
            "pkg-a/src/a/__init__.py": '"""A."""\n',
            "pkg-b/pyproject.toml": '[project]\nname = "pkg-b"\nversion = "0.1.0"\n',
            "pkg-b/src/b/__init__.py": '"""B."""\n',
            "node_modules/some-tool/pyproject.toml": "[project]\nname='x'\n",
        },
    )
    cfg = load_config(repo)
    assert cfg.source_roots == ("pkg-a/src", "pkg-b/src")
    assert [v.path for v in scan_repository(repo, cfg)] == ["node_modules/some-tool/pyproject.toml"]


@pytest.mark.parametrize(
    ("rel", "code", "expected_rule"),
    [
        ("src/pkg/a.py", "x = 1  # inline excuse\n", "no-hash-comments"),
        ("src/pkg/a.py", "x = 1  # type: ignore\n", "no-hash-comments"),
        ("src/pkg/a.pyi", "x: int  # stub comment\n", "no-hash-comments"),
        ("src/pkg/a.pyi", "from typing import Any\nx: Any\n", "no-any-outside-shims"),
        ("src/pkg/a.py", "#!/usr/bin/env python3\nx = 1\n", "no-hash-comments"),
        (
            "src/pkg/a.py",
            '"""Doc."""\ndef f() -> int:\n    x = 1\n    "stray comment bypass"\n    return x\n',
            "no-bare-string-comment",
        ),
        ("src/pkg/utils.py", "X = 1\n", "no-junk-drawer-module"),
        ("src/pkg/order_utils.py", "X = 1\n", "no-junk-drawer-module"),
        ("src/pkg/utils/math.py", "X = 1\n", "no-junk-drawer-module"),
        (
            "src/pkg/a.py",
            "from typing import Any\ndef f(x: Any) -> int:\n    return 1\n",
            "no-any-outside-shims",
        ),
        (
            "src/pkg/a.py",
            "from typing import cast\nX = cast(int, 1)\n",
            "no-cast-outside-shims",
        ),
        (
            "src/pkg/a.py",
            "def f(obj: object) -> None:\n    object.__setattr__(obj, 'x', 1)\n",
            "no-object-setattr-outside-shims",
        ),
        (
            "src/pkg/a.py",
            "def f(obj: object) -> None:\n    s = object.__setattr__\n    s(obj, 'x', 1)\n",
            "no-object-setattr-outside-shims",
        ),
        (
            "src/pkg/a.py",
            "def f(obj: object) -> None:\n    getattr(object, '__setattr__')(obj, 'x', 1)\n",
            "no-object-setattr-outside-shims",
        ),
        (
            "src/pkg/a.py",
            "def f(obj: object) -> None:\n    obj.__dict__['x'] = 1\n",
            "no-dunder-dict-outside-shims",
        ),
        (
            "src/pkg/a.py",
            "def f(cls: type) -> object:\n    return cls.model_construct()\n",
            "no-model-construct-outside-shims",
        ),
        ("src/pkg/a.py", "import json\njson.dumps = str\n", "no-import-patch-outside-shims"),
        (
            "src/pkg/a.py",
            "import json\nvars(json)['dumps'] = str\n",
            "no-import-patch-outside-shims",
        ),
        (
            "src/pkg/interfaces/a.py",
            "import importlib\nX = importlib.import_module('refsvc.db')\n",
            "no-dynamic-import",
        ),
        ("src/pkg/interfaces/a.py", "X = __import__('refsvc.db')\n", "no-dynamic-import"),
        (
            "src/pkg/a.py",
            '"""SHIM(foo): leak.\nRemove when: foo >= 2.0\n"""\n',
            "shims-must-be-quarantined",
        ),
        (
            "src/pkg/domain/_shims/__init__.py",
            "from typing import cast\nX = cast(int, 1)\n",
            "shims-must-be-quarantined",
        ),
        (
            "src/pkg/_shims/__init__.py",
            "from typing import cast\nX = cast(int, 1)\n",
            "shim-init-exports-only",
        ),
        ("src/pkg/_shims/bad.py", '"""Missing tag."""\nX = 1\n', "shim-missing-tag"),
        (
            "src/pkg/_shims/bad.py",
            '"""SHIM(foo): TBD\nRemove when: foo >= 2.0\n"""\nX = 1\n',
            "shim-invalid-reason",
        ),
        (
            "src/pkg/_shims/bad.py",
            '"""SHIM(foo): workaround.\nRemove when: when pigs fly\n"""\nX = 1\n',
            "shim-missing-remove-when",
        ),
        (
            "src/pkg/_shims/bad.py",
            '"""SHIM(foo): workaround.\nRemove when: review-by: 2020-01-01\n"""\nX = 1\n',
            "shim-retirement-due",
        ),
        ("src/pkg/domain/leak.py", "import sqlalchemy\nX = sqlalchemy\n", "domain-purity"),
        ("src/pkg/domain/leak.py", "from pathlib import Path\nX = Path('.')\n", "domain-purity"),
        ("src/pkg/domain/leak.py", "import sqlite3\nX = sqlite3\n", "domain-purity"),
        ("src/pkg/a.py", 'KEY = "PYTEST_CURRENT_TEST"\n', "no-test-detection-in-src"),
    ],
)
def test_src_checks_reject_deliberate_bypasses(
    tmp_path: Path,
    rel: str,
    code: str,
    expected_rule: str,
):
    repo = _make_repo(tmp_path, {rel: code})
    findings = scan_repository(repo, _strict_config())
    assert any(f.rule == expected_rule for f in findings), [f.format() for f in findings]


def test_shadow_tool_configs_are_blocking(tmp_path: Path):
    repo = _make_repo(
        tmp_path,
        {
            "src/pkg/ok.py": "X = 1\n",
            "src/pkg/services/ruff.toml": "[lint]\nselect = []\n",
            "tests/pytest.ini": "[pytest]\naddopts = -k never\n",
        },
    )
    findings = [
        f for f in scan_repository(repo, _strict_config()) if f.rule == "no-shadow-tool-config"
    ]
    assert {f.path for f in findings} == {"src/pkg/services/ruff.toml", "tests/pytest.ini"}
    assert all(f.blocking for f in findings)


@pytest.mark.parametrize(
    ("remove_when", "lock_ver", "expected_rule"),
    [
        ("demo-pkg >= 2.0.0", "2.1.0", "shim-retirement-due"),
        ("demo-pkg >= 2.0.0", "2.0", "shim-retirement-due"),
        ("demo-pkg >= 2.0.0", "2.0.0.post1", "shim-retirement-due"),
        ("demo-pkg >= 2.0.0", "3.0.0rc1", "shim-retirement-due"),
        ("typo-pkg >= 2.0.0", "1.0.0", "shim-unknown-package"),
    ],
)
def test_shim_retirement_pep440_and_lockfile_validation(
    tmp_path: Path,
    remove_when: str,
    lock_ver: str,
    expected_rule: str,
):
    repo = _make_repo(
        tmp_path,
        {
            "src/pkg/_shims/compat.py": (
                f'"""SHIM(demo-pkg): gap.\nRemove when: {remove_when}\n"""\nVALUE = 1\n'
            ),
        },
        lock_text=f'[[package]]\nname = "demo-pkg"\nversion = "{lock_ver}"\n',
    )
    findings = scan_repository(repo, _strict_config())
    assert any(f.rule == expected_rule for f in findings), [f.format() for f in findings]


def test_anti_monolith_caps_report_exact_metric_values_and_multiple_clones(tmp_path: Path):
    big_file = "".join(f"X_{i} = {i}\n" for i in range(360))
    long_fn = (
        "def long_fn() -> int:\n" + "".join(f"    v = {i}\n" for i in range(62)) + "    return v\n"
    )
    deep_fn = (
        "def deep(x: int) -> int:\n"
        "    if x > 0:\n"
        "        for i in range(x):\n"
        "            while i > 0:\n"
        "                if i % 2 == 0:\n"
        "                    if i > 4:\n"
        "                        return i\n"
        "    return 0\n"
    )
    god_class = "class God:\n" + "".join(
        f"    def m{i}(self) -> int:\n        return {i}\n" for i in range(14)
    )
    dup_block_1 = "".join(f"FIRST_BLOCK_{i} = 'payload_one_{i}'\n" for i in range(11))
    dup_block_2 = "".join(f"SECOND_BLOCK_{i} = 'payload_two_{i}'\n" for i in range(11))
    repo = _make_repo(
        tmp_path,
        {
            "src/pkg/big.py": big_file,
            "src/pkg/long_fn.py": long_fn,
            "src/pkg/deep.py": deep_fn,
            "src/pkg/god.py": god_class,
            "src/pkg/clone_a.py": dup_block_1 + "\nUNIQUE_A = 1\n" + dup_block_2,
            "src/pkg/clone_b.py": dup_block_1 + "\nUNIQUE_B = 2\n" + dup_block_2,
        },
    )
    findings = scan_repository(repo, _strict_config())
    by_rule = {f.rule: f for f in findings}
    assert by_rule["max-file-loc"].metric_value == 360
    assert by_rule["max-function-loc"].metric_value == 64
    assert by_rule["max-nesting-depth"].metric_value == 5
    assert by_rule["max-class-methods"].metric_value == 14
    clone_findings = [f for f in findings if f.rule == "no-duplicate-blocks"]
    assert len(clone_findings) == 2


@pytest.mark.parametrize(
    ("rel", "code", "expected_rule"),
    [
        (
            "tests/test_bare_skip.py",
            "import pytest\n@pytest.mark.skip\ndef test_a():\n    assert True\n",
            "no-unapproved-test-skip",
        ),
        (
            "tests/test_pytestmark.py",
            "import pytest\npytestmark = pytest.mark.xfail\ndef test_a():\n    assert True\n",
            "no-unapproved-test-skip",
        ),
        (
            "tests/test_importorskip.py",
            "import pytest\npytest.importorskip('missing')\n",
            "no-unapproved-test-skip",
        ),
        (
            "tests/conftest.py",
            "collect_ignore = ['test_real.py']\n",
            "no-test-collection-tampering",
        ),
        (
            "tests/conftest.py",
            "def pytest_collection_modifyitems(items):\n    items.clear()\n",
            "no-test-collection-tampering",
        ),
        (
            "tests/test_scrape_lines.py",
            "import inspect\ndef test_a():\n    inspect.getsourcelines(test_a)\n",
            "no-source-scraping-tests",
        ),
        (
            "tests/test_scrape_bytes.py",
            "from pathlib import Path\ndef test_a():\n    Path('src/pkg/a.py').read_bytes()\n",
            "no-source-scraping-tests",
        ),
        (
            "tests/test_scrape_open.py",
            "import json\ndef test_a():\n    open(json.__file__).read()\n",
            "no-source-scraping-tests",
        ),
        (
            "tests/sub/test_guardrails.py",
            "import pytest\n@pytest.mark.skip\ndef test_bypass():\n    assert True\n",
            "no-unapproved-test-skip",
        ),
    ],
)
def test_anti_gaming_checks_reject_bypasses(
    tmp_path: Path,
    rel: str,
    code: str,
    expected_rule: str,
):
    repo = _make_repo(tmp_path, {"src/pkg/ok.py": "X = 1\n", rel: code})
    rules = {f.rule for f in scan_repository(repo, _strict_config())}
    assert expected_rule in rules, rules
