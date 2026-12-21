"""Resolve a single, unambiguous identifier in a literal project edit."""

import json
import re

IDENTIFIER = "{{id}}"
NAME = re.compile(r"(?<![\w$])[a-zA-Z_$][\w$]*(?![\w$])")


def validate(case: dict) -> None:
    current = case["current"]
    edits = [case.get(field, "") for field in ("slow", "defect")]
    if IDENTIFIER not in current:
        if any(IDENTIFIER in edit for edit in edits):
            msg = "Capture {{id}} in current before using it in an edit."
            raise ValueError(msg)
        return
    if (
        current.count(IDENTIFIER) != 1
        or not current.replace(IDENTIFIER, "").strip()
        or case.get("capability") == "supply"
    ):
        msg = "Use one {{id}} with fixed surrounding text in current. Keep lock edits literal."
        raise ValueError(msg)


def resolve(text: str, case: dict[str, str]) -> dict[str, str]:
    validate(case)
    current = case["current"]
    if IDENTIFIER not in current:
        return case
    before, after = current.split(IDENTIFIER)
    names = (
        m.group()
        for m in NAME.finditer(text)
        if text.endswith(before, 0, m.start()) and text.startswith(after, m.end())
    )
    name = next(names, None)
    if name is None or next(names, None) is not None:
        msg = f"Expected one identifier matching {current[:160]!r} in {case['source']}."
        raise ValueError(msg)
    resolved = dict(case)
    for key in ("current", "slow", "defect"):
        if key in case:
            resolved[key] = case[key].replace(IDENTIFIER, name)
    fields = [resolved[k] for k in ("current", "slow", "defect") if k in resolved]
    if len(set(fields)) != len(fields):
        msg = "The resolved probe must make a distinct change."
        raise ValueError(msg)
    return resolved


MAX_EDIT = 180
MIN_EXPRESSION = 5
ASSIGNMENT = re.compile(r"(?:(?:const|let|var)\s+)?([\w$]+)\s*=\s*(?!=)(.+)", re.DOTALL)
ARITHMETIC = re.compile(r"(?<![.\w$])([a-zA-Z_$][\w$]*)\s*[-+*/%]+\s*\d+\b")


def _suggestion(current: str, defect: str) -> tuple[str, str, str] | None:
    original = ASSIGNMENT.fullmatch(current)
    changed = ASSIGNMENT.fullmatch(defect)
    if original and changed and original[1] == changed[1]:
        name = original[1]
        if (
            original[2] != changed[2]
            and len(original[2].strip()) >= MIN_EXPRESSION
            and current[: original.start(2)] == defect[: changed.start(2)]
        ):
            return original[2], changed[2], name
        if operand := ARITHMETIC.match(original[2]):
            name = operand[1]
    else:
        arithmetic = ARITHMETIC.search(current)
        if not arithmetic:
            return None
        name = arithmetic[1]
    if not NAME.fullmatch(name):
        return None
    token = re.compile(rf"(?<![\w$]){re.escape(name)}(?![\w$])")
    if len(token.findall(current)) != 1 or len(token.findall(defect)) != 1:
        return None
    return token.sub(IDENTIFIER, current), token.sub(IDENTIFIER, defect), name


def advice(text: str, case: dict, location: str) -> str:
    """Only recommend edits that produce exactly the same source on this checkout."""
    current, defect = case.get("current"), case.get("defect")
    if (
        not isinstance(current, str)
        or not isinstance(defect, str)
        or "slow" in case
        or IDENTIFIER in defect
        or "\n" in current + defect
        or case.get("capability") == "supply"
        or IDENTIFIER in current
        or not current
        or len(current) > MAX_EDIT
        or len(defect) > MAX_EDIT
        or text.count(current) != 1
        or current == defect
    ):
        return ""
    proposal = _suggestion(current, defect)
    if not proposal:
        return ""
    before, after, name = proposal
    try:
        resolved = resolve(text, {**case, "current": before, "defect": after})
    except ValueError:
        return ""
    if text.count(resolved["current"]) != 1 or text.replace(
        resolved["current"], resolved["defect"]
    ) != text.replace(current, defect):
        return ""
    key = case.get("capability", case.get("test"))
    hint = (
        f"Fragile probe {key} in {location} depends on {name!r} in {case['source']}. "
        f"Try current = {json.dumps(before)} and defect = {json.dumps(after)}. "
        "They produce the same edit here. Recheck the intended failure after a rename."
    )
    if name in str(case.get("failure", "")):
        hint += " The expected diagnostic also names this identifier. Use a stable specific part."
    return hint
