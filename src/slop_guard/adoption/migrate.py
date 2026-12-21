"""Safe migration of legacy [tool.slop-guard] policy to slop-guard.toml and task runner."""

import contextlib
import tempfile
import tomllib
from dataclasses import fields, replace
from pathlib import Path

from slop_guard.adoption.inventory import POLICY, Project, file_at
from slop_guard.adoption.migrate_tasks import plan_tasks
from slop_guard.adoption.policy_text import (
    append_section,
    read_raw,
    remove_legacy_python_sections,
    render_python_policy,
    replace_python_verification,
    require_equal,
    update_python_disabled_rules,
)
from slop_guard.adoption.setup import TASK_RUNNER, Changes
from slop_guard.defaults import REMOVED_RULES
from slop_guard.init import validate_policy_pair
from slop_guard.requirements import parse_verification

_SKIP_CONFIG_FIELDS = frozenset(
    {"policy_path", "allowed_tool_configs", "disabled_rules", "verification"}
)


def _inspect_tables(
    py_data: dict[str, object], sg_data: dict[str, object]
) -> tuple[str | None, dict[str, object], dict[str, object] | None]:
    tool = py_data.get("tool")
    tool_dict = tool if isinstance(tool, dict) else {}
    has_legacy = "slop-guard" in tool_dict
    has_legacy_v = "slop-guard-verification" in tool_dict
    has_sg = "python" in sg_data
    has_sg_v = "python-verification" in sg_data
    if (has_legacy or has_legacy_v) and (has_sg or has_sg_v):
        msg = "Competing Python policy found in both pyproject.toml and slop-guard.toml."
        raise ValueError(msg)
    if has_legacy_v and not has_legacy:
        msg = "Orphan [tool.slop-guard-verification] in pyproject.toml without [tool.slop-guard]."
        raise ValueError(msg)
    if has_sg_v and not has_sg:
        msg = "Orphan [python-verification] in slop-guard.toml without [python]."
        raise ValueError(msg)
    if has_legacy:
        return _unpack_pair("pyproject.toml", tool_dict, "slop-guard")
    if has_sg:
        return _unpack_pair(POLICY, sg_data, "python")
    return None, {}, None


def _unpack_pair(
    source: str, parent: dict[str, object], key: str
) -> tuple[str, dict[str, object], dict[str, object] | None]:
    section = parent[key]
    if not isinstance(section, dict):
        msg = f"{source} requires a table for {key!r}."
        raise TypeError(msg)
    v_key = f"{key}-verification"
    has_v = v_key in parent
    if has_v and "verification" in section:
        msg = f"Duplicate verification policy in {source}."
        raise ValueError(msg)
    if has_v:
        verif = parent[v_key]
        if not isinstance(verif, dict):
            msg = f"{source} requires a table for {v_key!r}."
            raise TypeError(msg)
        return source, dict(section), dict(verif)
    if "verification" in section:
        verif = section["verification"]
        if not isinstance(verif, dict):
            msg = f"{source} requires a table for verification."
            raise TypeError(msg)
        policy = {k: v for k, v in section.items() if k != "verification"}
        return source, policy, dict(verif)
    return source, dict(section), None


def _clean_retired_rules(
    raw_policy: dict[str, object], warnings: list[str]
) -> tuple[bool, list[str]]:
    if "disabled_rules" not in raw_policy:
        return False, []
    disabled = raw_policy["disabled_rules"]
    if not isinstance(disabled, list) or not all(isinstance(item, str) for item in disabled):
        return False, []
    removed = sorted({rule for rule in disabled if rule in REMOVED_RULES})
    if not removed:
        return False, []
    kept = [rule for rule in disabled if rule not in REMOVED_RULES]
    warnings.extend(f"Removed retired rule {rule!r} from disabled_rules." for rule in removed)
    return True, kept


def _transform_policy(raw_policy: dict[str, object], warnings: list[str]) -> dict[str, object]:
    policy = dict(raw_policy)
    if "allowed_tool_configs" in policy:
        allowed = policy["allowed_tool_configs"]
        if not isinstance(allowed, list) or not all(isinstance(item, str) for item in allowed):
            msg = "Expected list of strings for allowed_tool_configs."
            raise TypeError(msg)
        if POLICY not in allowed:
            policy["allowed_tool_configs"] = [*allowed, POLICY]
    changed, kept = _clean_retired_rules(policy, warnings)
    if changed:
        if kept:
            policy["disabled_rules"] = kept
        else:
            policy.pop("disabled_rules")
    return policy


def _verify_config_pair(old_py: str, old_sg: str, new_py: str, new_sg: str, *, tasks: bool) -> None:
    old_cfg = validate_policy_pair(old_py, old_sg)
    new_cfg = validate_policy_pair(new_py, new_sg)
    expected_disabled = tuple(rule for rule in old_cfg.disabled_rules if rule not in REMOVED_RULES)
    expected_verif = (
        replace(old_cfg.verification, runner=tuple(TASK_RUNNER)) if tasks else old_cfg.verification
    )
    if (
        new_cfg.policy_path != POLICY
        or set(new_cfg.allowed_tool_configs) - {POLICY}
        != set(old_cfg.allowed_tool_configs) - {POLICY}
        or new_cfg.disabled_rules != expected_disabled
        or new_cfg.verification != expected_verif
    ):
        msg = "Migrated policy failed semantic round-trip verification."
        raise ValueError(msg)
    for item in fields(old_cfg):
        if item.name in _SKIP_CONFIG_FIELDS:
            continue
        if getattr(new_cfg, item.name) != getattr(old_cfg, item.name):
            msg = f"Migrated policy changed field {item.name!r}."
            raise ValueError(msg)


def _plan_existing_policy(
    project: Project,
    py_raw: str,
    sg_raw: str,
    policy_pair: tuple[dict[str, object], dict[str, object] | None],
    *,
    tasks: bool,
) -> Changes:
    raw_policy, verif_dict = policy_pair
    changes = Changes()
    updated_sg = sg_raw
    retired_changed, kept_rules = _clean_retired_rules(raw_policy, changes.warnings)
    if retired_changed:
        updated_sg = update_python_disabled_rules(updated_sg, kept_rules)
    if tasks:
        updated_verif, task_edits = plan_tasks(project, verif_dict)
        changes.contents.update(task_edits)
        if parse_verification(verif_dict or {}).runner != tuple(TASK_RUNNER):
            updated_sg = replace_python_verification(updated_sg, updated_verif)
    if updated_sg != sg_raw:
        _verify_config_pair(py_raw, sg_raw, py_raw, updated_sg, tasks=tasks)
        changes.contents[POLICY] = updated_sg
    return changes


def plan_migration(project: Project, *, tasks: bool = False) -> Changes:
    """Plan safe relocation of legacy Python policy and optional task-runner conversion."""
    py_raw = read_raw(project.root, "pyproject.toml")
    sg_raw = read_raw(project.root, POLICY)
    py_data = tomllib.loads(py_raw) if py_raw else {}
    sg_data = tomllib.loads(sg_raw) if sg_raw else {}
    source, raw_policy, verif_dict = _inspect_tables(py_data, sg_data)
    changes = Changes()
    if source is None:
        if tasks:
            msg = "No Python policy found in pyproject.toml or slop-guard.toml."
            raise ValueError(msg)
        return changes
    if source == POLICY:
        return _plan_existing_policy(project, py_raw, sg_raw, (raw_policy, verif_dict), tasks=tasks)
    updated_py = remove_legacy_python_sections(py_raw)
    policy_dict = _transform_policy(raw_policy, changes.warnings)
    if tasks:
        verif_dict, task_edits = plan_tasks(project, verif_dict)
        changes.contents.update(task_edits)
    updated_sg = append_section(sg_raw, render_python_policy(policy_dict, verif_dict))
    expected_sg = {**sg_data, "python": policy_dict}
    if verif_dict is not None:
        expected_sg["python-verification"] = verif_dict
    require_equal(tomllib.loads(updated_sg), expected_sg, "rendering slop-guard.toml")
    _verify_config_pair(py_raw, sg_raw, updated_py, updated_sg, tasks=tasks)
    changes.contents[POLICY] = updated_sg
    changes.contents["pyproject.toml"] = updated_py
    return changes


def _write_atomic(path: Path, data: bytes, mode: int | None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        tmp.write(data)
        tmp_path = Path(tmp.name)
    try:
        if mode is not None:
            tmp_path.chmod(mode)
        tmp_path.replace(path)
    except Exception:
        with contextlib.suppress(OSError):
            tmp_path.unlink()
        raise


def _rollback(written: list[tuple[Path, bytes | None, int | None]]) -> None:
    for path, orig_bytes, orig_mode in reversed(written):
        with contextlib.suppress(OSError):
            if orig_bytes is None:
                path.unlink(missing_ok=True)
            else:
                _write_atomic(path, orig_bytes, orig_mode)


def apply_migration(root: Path, changes: Changes, *, preview: bool) -> list[dict[str, str]]:
    """Preflight and apply migration changes in order with rollback on write failure."""
    actions: list[dict[str, str]] = []
    snapshots: list[tuple[Path, str, bytes | None, int | None]] = []
    for name, content in changes.contents.items():
        path = file_at(root, name)
        if path.exists() and not path.is_file():
            msg = f"Expected a regular file at {name!r}"
            raise ValueError(msg)
        exists = path.exists()
        actions.append({"path": name, "kind": "update" if exists else "create", "content": content})
        if not preview:
            orig_bytes = path.read_bytes() if exists else None
            orig_mode = (path.stat().st_mode & 0o777) if exists else None
            snapshots.append((path, content, orig_bytes, orig_mode))
    if preview:
        return actions
    written: list[tuple[Path, bytes | None, int | None]] = []
    try:
        for path, content, orig_bytes, orig_mode in snapshots:
            _write_atomic(path, content.encode("utf-8"), orig_mode)
            written.append((path, orig_bytes, orig_mode))
    except Exception:
        _rollback(written)
        raise
    for action in actions:
        action.pop("content", None)
    return actions
