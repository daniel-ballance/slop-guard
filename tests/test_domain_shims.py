"""Fine-grained domain boundaries and verifiable shim retirement."""

from pathlib import Path

import pytest

from slop_guard.config import SlopGuardConfig
from slop_guard.scan import scan_repository

SHIM = "src/pkg/_shims"


@pytest.mark.parametrize("root", ["myapp", "src/myapp"])
def test_flat_and_src_domain_packages(tmp_path: Path, root):
    domain = tmp_path / root / "domain"
    domain.mkdir(parents=True)
    (domain.parent / "__init__.py").touch()
    (domain / "types.py").write_text("class Value: pass")
    (domain / "model.py").write_text(
        "from .types import Value\nfrom myapp.domain.types import Value"
    )
    config = SlopGuardConfig(
        source_roots=("myapp" if root == "myapp" else "src",),
        domain_paths=(f"{root}/domain",),
    )
    assert scan_repository(tmp_path, config) == []


@pytest.mark.parametrize(
    "statement",
    [
        "from . import impure",
        "from .impure import X",
        "from pkg.domain import impure",
        "from pkg.domain.impure import X",
        "import pkg.domain.impure",
    ],
)
def test_single_domain_file_cannot_import_siblings(tmp_path: Path, statement):
    domain = tmp_path / "src/pkg/domain"
    domain.mkdir(parents=True)
    (domain / "impure.py").write_text("X=1")
    (domain / "pure.py").write_text(statement)
    config = SlopGuardConfig(source_roots=("src",), domain_paths=("src/pkg/domain/pure.py",))
    assert [f.rule for f in scan_repository(tmp_path, config)] == ["domain-purity"]


def test_domain_can_import_other_approved_files(tmp_path: Path):
    domain = tmp_path / "src/pkg"
    domain.mkdir(parents=True)
    (domain / "types.py").write_text("X=1")
    (domain / "pure.py").write_text("from . import types\nfrom .types import X")
    config = SlopGuardConfig(
        source_roots=("src",), domain_paths=("src/pkg/pure.py", "src/pkg/types.py")
    )
    assert scan_repository(tmp_path, config) == []


def _shim(repo, filename, text):
    directory = repo / SHIM
    directory.mkdir(parents=True)
    (directory / filename).write_text(text)
    (repo / "uv.lock").write_text('[[package]]\nname="real"\nversion="3.0"')
    config = SlopGuardConfig(source_roots=("src",), shim_paths=(SHIM,))
    return scan_repository(repo, config)


def test_barrel_annotation_must_not_execute(tmp_path):
    findings = _shim(tmp_path, "__init__.py", '__all__: print("executed") = ["X"]')
    assert [v.rule for v in findings] == ["shim-init-exports-only"]


def test_stub_barrel_checked_for_escapes(tmp_path):
    findings = _shim(tmp_path, "__init__.pyi", "object.__setattr__(x,'a',1)")
    assert "no-object-setattr-outside-shims" in {v.rule for v in findings}


@pytest.mark.parametrize(
    ("pkg", "expected"),
    [
        ("real", "shim-invalid-threshold"),
        ("fake-pkg", "shim-unknown-package"),
    ],
)
def test_malformed_threshold_blocks(tmp_path, pkg, expected):
    doc = f'"""SHIM({pkg}): concrete issue\nRemove when: {pkg} >= 3.0.badver"""'
    assert [v.rule for v in _shim(tmp_path, "x.py", doc) if v.blocking] == [expected]


@pytest.mark.parametrize(
    "condition",
    [
        "real >= 9.0 Remove when: review-by: 2000-01-01",
        "review-by: 2099-01-01 Remove when: real >= 3.0",
        "real >= 3.0.0.",
    ],
)
def test_each_condition_evaluated(tmp_path, condition):
    doc = f'"""SHIM(real): concrete issue\nRemove when: {condition}"""'
    assert [v.rule for v in _shim(tmp_path, "x.py", doc) if v.blocking] == ["shim-retirement-due"]


@pytest.mark.parametrize("name", ["__init__.py", "__init__.pyi"])
@pytest.mark.parametrize(
    "stmt",
    [
        "from typing import Any, cast",
        "import typing",
        "from .. import escapes",
        "from other._shims.types import Any",
    ],
)
def test_barrel_cannot_import_outside_shims(tmp_path, name, stmt):
    directory = tmp_path / SHIM
    directory.mkdir(parents=True)
    (directory / name).write_text(f"{stmt}\n__all__=['Any', 'cast']")
    config = SlopGuardConfig(source_roots=("src",), shim_paths=(SHIM,), max_shim_files=0)
    assert [v.rule for v in scan_repository(tmp_path, config)] == ["shim-init-exports-only"]


def test_barrel_sibling_imports(tmp_path):
    text = "from .fix import X\nfrom pkg._shims.fix import Y\nimport pkg._shims.fix as z"
    assert not _shim(tmp_path, "__init__.py", text)


@pytest.mark.parametrize("stmt", ["from . import secret_io", "from pkg.domain import secret_io"])
def test_domain_initializer_cannot_import_sibling(tmp_path, stmt):
    package = tmp_path / "src/pkg/domain"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text(stmt)
    (package / "secret_io.py").write_text("import os")
    config = SlopGuardConfig(source_roots=("src",), domain_paths=("src/pkg/domain/__init__.py",))
    assert [f.rule for f in scan_repository(tmp_path, config)] == ["domain-purity"]


def test_review_by_without_locked_python(tmp_path):
    text = '"""SHIM(python): Missing stdlib support\nRemove when: review-by: 2099-01-01"""'
    assert not _shim(tmp_path, "compat.py", text)
