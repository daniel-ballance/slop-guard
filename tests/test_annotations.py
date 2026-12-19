from pathlib import Path

import pytest

from slop_guard.config import SlopGuardConfig
from slop_guard.scan import scan_repository


@pytest.mark.parametrize(
    "annotation",
    [
        'def read(value: "list[t.Any]") -> None: ...',
        'async def read() -> dict[str, "A"]: ...',
        'def read() -> "t.Annotated[A, 0]": ...',
        "def read() -> \"list[\\'A\\']\": ...",
        "def read() -> A: ...",
    ],
)
def test_any_forward_references_are_reported_at_source(tmp_path: Path, annotation: str):
    target = tmp_path / "src/api.pyi"
    target.parent.mkdir()
    target.write_text(
        f"import typing as t\nfrom typing_extensions import Any as A\n{annotation}\n",
        encoding="utf-8",
    )
    findings = scan_repository(tmp_path, SlopGuardConfig(source_roots=("src",)))
    assert [(f.rule, f.line, f.symbol) for f in findings] == [("no-any-outside-shims", 3, "read")]


def test_extensions_cast_alias_and_literal_metadata(tmp_path: Path):
    target = tmp_path / "src/api.py"
    target.parent.mkdir()
    target.write_text(
        "from typing_extensions import Any, Annotated, Literal, cast as assume\n"
        'x: "Annotated[int, AnyLabel]"\n'
        'y: Literal["Any"]\n'
        'z: Annotated[str, "Any"] = "Any"\n'
        "a: \"Literal[\\'Any\\']\"\n"
        "b = assume(str, z)\n",
        encoding="utf-8",
    )
    findings = scan_repository(tmp_path, SlopGuardConfig(source_roots=("src",)))
    assert [(f.rule, f.line) for f in findings] == [("no-cast-outside-shims", 6)]


def test_unparseable_forward_reference_is_skipped_without_hiding_later_any(tmp_path: Path):
    target = tmp_path / "src/api.py"
    target.parent.mkdir()
    target.write_text(
        'from typing_extensions import Any as A\nx: "list["\ny: "A"\n',
        encoding="utf-8",
    )
    findings = scan_repository(tmp_path, SlopGuardConfig(source_roots=("src",)))
    assert [(f.rule, f.line) for f in findings] == [("no-any-outside-shims", 3)]
