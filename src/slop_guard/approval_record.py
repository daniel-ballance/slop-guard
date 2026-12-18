"""Pure manifest digest and canonical TOML I/O for `slop-guard.approval`."""

from __future__ import annotations

import hashlib
import itertools
import json
import os
import re
import stat
import tempfile
import tomllib
from collections.abc import Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from slop_guard.defaults import APPROVAL_FILENAME, has_control_char, validate_protected_path

RECORD_HEADER = (
    "# Written by `slop-guard approve`. An owner records approval here; do not edit by hand."
)
_DIGEST_RE = re.compile(r"sha256:[0-9a-f]{64}", re.ASCII)
_ENGINES = ("python", "ts")
_DEFAULT_RECORD_MODE = 0o644
_ROOT_KINDS = frozenset({"source", "test", "source+test"})


@dataclass(frozen=True, slots=True)
class ManifestRow:
    """Single path entry in the protected-change manifest."""

    path: str
    base: str
    head: str

    @property
    def is_root(self) -> bool:
        """Return True when this row records an inferred root kind change."""
        return self.base in _ROOT_KINDS or self.head in _ROOT_KINDS

    @property
    def status(self) -> str:
        """Describe how the path changed between base and working tree."""
        if self.is_root:
            if self.base == "-":
                return "new root"
            if self.head == "-":
                return "removed root"
            return "changed root"
        if self.base == "-" and self.head != "-":
            return "added"
        if self.base != "-" and self.head == "-":
            return "deleted"
        return "modified"

    @property
    def display_target(self) -> str:
        """Format the path (with root kinds when applicable) for `approve` output."""
        if not self.is_root:
            return self.path
        if self.base == "-":
            return f"{self.path} ({self.head})"
        if self.head == "-":
            return f"{self.path} ({self.base})"
        return f"{self.path} ({self.base} -> {self.head})"


@dataclass(frozen=True, slots=True)
class ApprovalTable:
    """Validated per-engine approval table (`[python]` or `[ts]`)."""

    digest: str
    paths: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class ApprovalReadResult:
    """Result of reading one engine's table from `slop-guard.approval`."""

    status: Literal["missing", "malformed", "ok"]
    table: ApprovalTable | None = None
    error: str | None = None


def compute_manifest(rows: Sequence[ManifestRow]) -> str:
    """Build the canonical UTF-8 manifest text for protected diff rows."""
    ordered = sorted(rows, key=lambda row: row.path.encode("utf-8"))
    lines: list[str] = []
    for row in ordered:
        validate_protected_path(row.path)
        lines.append(f"{row.path}\t{row.base}\t{row.head}\n")
    return "".join(lines)


def compute_digest(rows: Sequence[ManifestRow]) -> str:
    """Compute the `sha256:` approval digest over the canonical manifest."""
    manifest = compute_manifest(rows)
    return f"sha256:{hashlib.sha256(manifest.encode('utf-8')).hexdigest()}"


def _validate_table_paths(engine: str, paths: Sequence[str]) -> tuple[str, ...]:
    for item in paths:
        if has_control_char(item):
            msg = f"[{engine}].paths entry cannot contain ASCII control characters: {item!r}"
            raise ValueError(msg)
    encoded = [item.encode("utf-8") for item in paths]
    if any(prev >= curr for prev, curr in itertools.pairwise(encoded)):
        msg = (
            f"[{engine}].paths must be sorted in strictly ascending UTF-8 order without duplicates"
        )
        raise ValueError(msg)
    return tuple(paths)


def parse_approval_table(engine: str, raw: object) -> ApprovalTable:
    """Validate one engine table from `slop-guard.approval`."""
    if not isinstance(raw, dict):
        msg = f"[{engine}] must be a TOML table"
        raise TypeError(msg)
    if set(raw) != {"digest", "paths"}:
        msg = f"[{engine}] must contain only 'digest' and 'paths'"
        raise ValueError(msg)
    digest = raw["digest"]
    if not isinstance(digest, str) or _DIGEST_RE.fullmatch(digest) is None:
        msg = f"[{engine}].digest must match sha256:<64 lowercase hex digits>"
        raise ValueError(msg)
    paths = raw["paths"]
    if not isinstance(paths, list) or not all(isinstance(item, str) for item in paths):
        msg = f"[{engine}].paths must be an array of strings"
        raise ValueError(msg)
    return ApprovalTable(digest=digest, paths=_validate_table_paths(engine, paths))


def _read_raw_toml(path: Path) -> dict[str, object]:
    raw_bytes = path.read_bytes()
    if raw_bytes.startswith(b"\xef\xbb\xbf"):
        msg = f"{APPROVAL_FILENAME} must not begin with a UTF-8 byte order mark"
        raise ValueError(msg)
    raw_text = raw_bytes.decode("utf-8")
    try:
        data = tomllib.loads(raw_text)
    except RecursionError as exc:
        msg = f"{APPROVAL_FILENAME} exceeds maximum nesting depth"
        raise ValueError(msg) from exc
    unknown = sorted(set(data) - set(_ENGINES))
    if unknown:
        msg = f"Unknown top-level key(s) in {APPROVAL_FILENAME}: {', '.join(unknown)}"
        raise ValueError(msg)
    return data


def _load_approval_toml(path: Path) -> tuple[dict[str, object] | None, str | None]:
    if path.is_symlink():
        return None, f"{APPROVAL_FILENAME} must not be a symlink"
    if not path.is_file():
        return None, f"{APPROVAL_FILENAME} must be a regular file"
    try:
        return _read_raw_toml(path), None
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError, ValueError) as exc:
        return None, str(exc)


def read_approval_table(root: Path, engine: str = "python") -> ApprovalReadResult:
    """Read and validate one engine's table from `<root>/slop-guard.approval`."""
    path = root / APPROVAL_FILENAME
    if not path.is_symlink() and not path.exists():
        return ApprovalReadResult("missing")
    data, error = _load_approval_toml(path)
    if data is None:
        return ApprovalReadResult("malformed", error=error)
    if engine not in data:
        return ApprovalReadResult("missing")
    try:
        table = parse_approval_table(engine, data[engine])
    except (ValueError, TypeError) as exc:
        return ApprovalReadResult("malformed", error=str(exc))
    return ApprovalReadResult("ok", table=table)


def _render_table(engine: str, table: ApprovalTable) -> str:
    validated_paths = _validate_table_paths(engine, table.paths)
    lines = [
        f"[{engine}]",
        f"digest = {json.dumps(table.digest, ensure_ascii=False)}",
        "paths = [",
        *(f"    {json.dumps(item, ensure_ascii=False)}," for item in validated_paths),
        "]",
    ]
    return "\n".join(lines)


def render_approval_record(
    *,
    python: ApprovalTable | None = None,
    ts: ApprovalTable | None = None,
) -> str:
    """Render `slop-guard.approval` in the canonical form shared by both engines."""
    blocks: list[str] = []
    if python is not None:
        blocks.append(_render_table("python", python))
    if ts is not None:
        blocks.append(_render_table("ts", ts))
    if not blocks:
        msg = "Approval record requires at least one engine table"
        raise ValueError(msg)
    return f"{RECORD_HEADER}\n\n" + "\n\n".join(blocks) + "\n"


def _load_other_table(path: Path, other_engine: str) -> ApprovalTable | None:
    if path.is_symlink():
        msg = f"Refusing to write {APPROVAL_FILENAME} through symlink"
        raise ValueError(msg)
    if not path.exists():
        return None
    if not path.is_file():
        msg = f"Expected a regular file at {APPROVAL_FILENAME}"
        raise ValueError(msg)
    try:
        data = _read_raw_toml(path)
    except (UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        msg = f"Cannot preserve existing {APPROVAL_FILENAME}: {exc}"
        raise ValueError(msg) from exc
    if other_engine not in data:
        return None
    return parse_approval_table(other_engine, data[other_engine])


def _write_atomic(path: Path, payload: bytes) -> None:
    mode = stat.S_IMODE(path.stat().st_mode) if path.exists() else _DEFAULT_RECORD_MODE
    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{APPROVAL_FILENAME}.",
        suffix=".tmp",
        dir=path.parent,
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(payload)
            stream.flush()
        tmp_path.chmod(mode)
        tmp_path.replace(path)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        raise


def write_approval_record(root: Path, table: ApprovalTable, *, engine: str = "python") -> Path:
    """Write one engine's table to `<root>/slop-guard.approval`, preserving the other."""
    if engine not in _ENGINES:
        msg = f"Unknown engine table: {engine!r}"
        raise ValueError(msg)
    if _DIGEST_RE.fullmatch(table.digest) is None:
        msg = f"[{engine}].digest must match sha256:<64 lowercase hex digits>"
        raise ValueError(msg)
    other_engine = "ts" if engine == "python" else "python"
    path = root / APPROVAL_FILENAME
    other = _load_other_table(path, other_engine)
    rendered = render_approval_record(
        python=table if engine == "python" else other,
        ts=table if engine == "ts" else other,
    )
    _write_atomic(path, rendered.encode("utf-8"))
    return path


def matches_approval(
    table: ApprovalTable,
    rows: Sequence[ManifestRow],
    digest: str,
    *,
    required_paths: AbstractSet[str] = frozenset(),
) -> bool:
    """Return True when the table's digest and sorted paths match W and W covers N."""
    expected_paths = tuple(
        row.path for row in sorted(rows, key=lambda item: item.path.encode("utf-8"))
    )
    return (
        table.digest == digest
        and table.paths == expected_paths
        and required_paths <= frozenset(expected_paths)
    )
