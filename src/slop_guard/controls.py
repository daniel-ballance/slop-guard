"""Exact names shared by collection checks and owner-approved policy parsing."""

from __future__ import annotations

NAMESPACES = frozenset({"globals", "locals", "vars"})
MUTATORS = frozenset({"update", "setdefault"})
ITEM_ATTRIBUTES = frozenset({"obj", "runtest", "_obj", "function", "_request"})
ITEM_PARAMETERS = frozenset({"item", "node", "pyfuncitem"})
IGNORE_CONTROLS = frozenset({"collect_ignore", "collect_ignore_glob"})
DYNAMIC_CALLS = frozenset({"exec", "eval", "compile"})
_CONTROLS = {
    *IGNORE_CONTROLS,
    "load_tests",
    "pytest_plugins",
    "__test__",
    "empty parametrization",
    "import.star",
    "builtins.setattr",
    "object.__setattr__",
    "pluginmanager",
    *(f"builtins.{call}" for call in DYNAMIC_CALLS),
    *(
        f"pluginmanager.{method}"
        for method in ("register", "unregister", "set_blocked", "import_plugin")
    ),
    *(f"{param}.{attr}" for param in (*ITEM_PARAMETERS, "request") for attr in ITEM_ATTRIBUTES),
    *(
        f"{namespace}.{action}"
        for namespace in (*NAMESPACES, "module.__dict__", "sys.modules")
        for action in (*MUTATORS, "ior", "write")
    ),
}


def plugin_method(name: str) -> bool:
    method = name.removeprefix("pluginmanager.")
    return name in _CONTROLS or (
        method.startswith("consider_") and method != "consider_" and method.isidentifier()
    )


def validate_controls(names: tuple[str, ...]) -> tuple[str, ...]:
    for name in names:
        if name in _CONTROLS or (
            name.startswith("pytest_") and name != "pytest_" and name.isidentifier()
        ):
            continue
        if name.startswith("pluginmanager.") and plugin_method(name):
            continue
        msg = (
            f"Unknown allowed_pytest_hooks entry {name!r}. Accepted forms are exact "
            f"pytest_* and pluginmanager.consider_* identifiers and {', '.join(sorted(_CONTROLS))}."
        )
        raise ValueError(msg)
    return names
