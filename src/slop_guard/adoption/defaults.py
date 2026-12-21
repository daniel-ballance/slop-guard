"""Check omitted options on simple argparse entry points without executing the project."""

import ast
import tomllib

from slop_guard.adoption.inventory import Project, read

SHORT_OPTION_LENGTH = 2


def _options(entry: ast.FunctionDef) -> list[list[str]]:
    calls = [node for node in ast.walk(entry) if isinstance(node, ast.Call)]
    if any(
        isinstance(c.func, ast.Attribute)
        and c.func.attr in {"add_subparsers", "add_mutually_exclusive_group"}
        for c in calls
    ):
        return []
    parsers = [
        node.targets[0].id
        for node in entry.body
        if isinstance(node, ast.Assign)
        and isinstance(node.targets[0], ast.Name)
        and isinstance(node.value, ast.Call)
        and ast.unparse(node.value.func) in {"argparse.ArgumentParser", "ArgumentParser"}
    ]
    if len(parsers) != 1:
        return []
    options = []
    for node in entry.body:
        if not isinstance(node, ast.Expr) or not isinstance(node.value, ast.Call):
            continue
        call = node.value
        if ast.unparse(call.func) != f"{parsers[0]}.add_argument":
            continue
        keys = {
            arg.arg
            for arg in call.keywords
            if arg.arg != "required"
            or not (isinstance(arg.value, ast.Constant) and arg.value.value is False)
        }
        names = [
            arg.value
            for arg in call.args
            if isinstance(arg, ast.Constant) and isinstance(arg.value, str)
        ]
        if (
            "default" in keys
            and not keys.intersection({"required", None})
            and names
            and len(names) == len(call.args)
            and all(name.startswith("-") for name in names)
        ):
            options.append(names)
    return options


def _supplied(args: list[str], names: list[str]) -> bool:
    for arg in args:
        if arg == "--":
            break
        flag = arg.partition("=")[0]
        if any(
            flag == name
            or (flag.startswith("--") and name.startswith(flag))
            or (len(name) == SHORT_OPTION_LENGTH and flag.startswith(name))
            for name in names
        ):
            return True
    return False


def check_defaults(project: Project, cases: list[dict]) -> None:
    metadata = tomllib.loads(read(project.root, "pyproject.toml")).get("project", {})
    scripts = metadata.get("scripts", {})
    for command, target in scripts.items():
        module, _, function = target.partition(":")
        path = module.replace(".", "/") + ".py"
        source = next((p for p in (f"src/{path}", path) if p in project.files), None)
        if source is None:
            continue
        try:
            nodes = ast.parse(read(project.root, source)).body
        except SyntaxError:
            continue
        valid = [
            case["args"]
            for case in cases
            if case["command"] == command
            and case.get("exit", 0) == 0
            and not {"--help", "-h", "--version"}.intersection(case["args"])
        ]
        for entry in nodes:
            if not isinstance(entry, ast.FunctionDef) or entry.name != function:
                continue
            for names in _options(entry):
                if all(_supplied(args, names) for args in valid):
                    msg = (
                        f"Add a successful [[python.cli]] example for {command} omitting "
                        f"{'/'.join(names)}. Assert the documented default result."
                    )
                    raise ValueError(msg)
