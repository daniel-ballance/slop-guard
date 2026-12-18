"""Owner-reviewed collection controls and scoped plugin detection."""

import ast
import json

import pytest

from slop_guard.checks import check_test_file
from slop_guard.cli import main
from slop_guard.config import SlopGuardConfig, load_config
from slop_guard.defaults import DEFAULT_ALLOWED_PYTEST_HOOKS
from slop_guard.scan import scan_repository


def _controls(text, path="conftest.py", allowed=DEFAULT_ALLOWED_PYTEST_HOOKS):
    config = SlopGuardConfig(allowed_pytest_hooks=allowed)
    return [
        f
        for f in check_test_file(path, text, ast.parse(text), config)
        if f.rule == "no-test-collection-tampering"
    ]


@pytest.mark.parametrize(
    ("text", "name"),
    [
        ("from helper import *", "import.star"),
        ("exec('pass')", "builtins.exec"),
        ("from builtins import eval as e; e('1')", "builtins.eval"),
        ("c=compile; c('pass','x','exec')", "builtins.compile"),
        ("ns=globals(); ns[key]=f", "globals.write"),
        ("from builtins import globals as g; g()[key]=f", "globals.write"),
        ("ns=globals(); ns.update(data)", "globals.update"),
        ("globals().setdefault(key, value)", "globals.setdefault"),
        ("ns=locals(); ns |= data", "locals.ior"),
        ("mutate=vars().update; mutate(data)", "vars.update"),
        ("import sys as s; d=s.modules[__name__].__dict__; d[key]=f", "module.__dict__.write"),
        ("import helper as h; h.__dict__.update(x)", "module.__dict__.update"),
        ("from sys import modules as m; m[key] = plugin", "sys.modules.write"),
        ("import sys; mod=sys.modules[__name__]; mod.name = hook", "sys.modules.write"),
        (
            "import sys; put=object.__setattr__; put(sys.modules[__name__], key, f)",
            "object.__setattr__",
        ),
        ("import sys; put=setattr; put(sys.modules[__name__], key, f)", "builtins.setattr"),
        ("import helper as h; setattr(h, key, f)", "builtins.setattr"),
        ("def pytest_addoption(parser, pluginmanager): pass", "pluginmanager"),
        ("def pytest_report_header(config): return config.pluginmanager", "pluginmanager"),
        ("from x import pytest_pyfunc_call", "pytest_pyfunc_call"),
        ("class P:\n async def pytest_configure(self): pass", "pytest_configure"),
        ("collect_ignore_glob = ['*']", "collect_ignore_glob"),
        ("def load_tests(): pass", "load_tests"),
        ("__test__ = False", "__test__"),
        ("pytest.mark.parametrize('x', [])", "empty parametrization"),
    ],
)
def test_control_has_exact_owner_route(text, name):
    (item,) = _controls(text)
    assert item.blocking
    assert item.fingerprint == name
    assert item.message.endswith(
        f'To accept it, an owner adds "{name}" to allowed_pytest_hooks in the slop-guard policy.'
    )
    assert not _controls(text, allowed=(*DEFAULT_ALLOWED_PYTEST_HOOKS, name))


@pytest.mark.parametrize("path", ["conftest.py", "tests/test_x.py"])
@pytest.mark.parametrize(
    "method", ["register", "unregister", "set_blocked", "import_plugin", "consider_module"]
)
def test_plugin_calls(path, method):
    code = f"pm = config.pluginmanager\ncall = pm.{method}\ncall(plugin)"
    assert [f.fingerprint for f in _controls(code, path)] == [f"pluginmanager.{method}"]


@pytest.mark.parametrize("parameter", ["request", "item", "node", "pyfuncitem"])
@pytest.mark.parametrize("attr", ["obj", "function", "runtest", "_request", "_obj"])
def test_item_writes(parameter, attr):
    code = f"""import pytest as pt
@pt.fixture(autouse=True)
def patch({parameter}):
    target = {parameter}.node
    target.{attr} = lambda: None
"""
    assert [f.fingerprint for f in _controls(code, "tests/test_x.py")] == [f"{parameter}.{attr}"]


def test_only_hook_bindings_in_plugin_scopes():
    text = """import pytest_asyncio
from x import pytest as pytest_plugin
def f(pytest_args):
    pytest_local = 0
    def pytest_not_a_hook(): pass
    for pytest_option in pytest_args: pass
    request.node.obj = 1
    item.function = None
    __test__ = False
"""
    assert not _controls(text)
    text += """collect_ignore = []
collect_ignore_glob = []
def pytest_helper(): pass
class C:
    pytest_plugins = []
"""
    assert not _controls(text, "tests/test_x.py")
    assert [f.fingerprint for f in _controls(text + "pytest_plugins = []", "tests/test_x.py")] == [
        "pytest_plugins"
    ]


@pytest.mark.parametrize(
    ("file", "config"),
    [
        ("pytest.ini", "[pytest]\naddopts=-p local_plugin"),
        ("pyproject.toml", '[tool.pytest.ini_options]\naddopts = ["-plocal_plugin"]'),
        ("pytest.toml", '[pytest]\naddopts = ["-p", "local_plugin"]'),
        ("tests/test_x.py", 'pytest_plugins = ["local_plugin"]'),
        ("conftest.py", 'pytest_plugins = "local_plugin"'),
    ],
)
def test_named_plugin_modules(tmp_path, file, config):
    (tmp_path / "tests").mkdir()
    (tmp_path / "src").mkdir()
    (tmp_path / "src/app.py").touch()
    (tmp_path / file).write_text(config)
    (tmp_path / "local_plugin.py").write_text("from helpers import pytest_pyfunc_call")
    assert ("local_plugin.py", "pytest_pyfunc_call") in {
        (v.path, v.fingerprint) for v in scan_repository(tmp_path)
    }


def test_init_lists_controls_and_defaults(tmp_path, capsys):
    (tmp_path / "src").mkdir()
    (tmp_path / "src/app.py").touch()
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests/test_x.py").write_text("pytest_plugins = []")
    (tmp_path / "conftest.py").write_text(
        "collect_ignore=[]\ndef pytest_configure(config): config.pluginmanager.register(p)"
    )
    assert main(["init", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    expected = sorted(
        [
            *DEFAULT_ALLOWED_PYTEST_HOOKS,
            "collect_ignore",
            "pytest_plugins",
            "pytest_configure",
            "pluginmanager",
            "pluginmanager.register",
        ]
    )
    assert list(load_config(tmp_path).allowed_pytest_hooks) == expected
    assert "allowed_pytest_hooks" in out
    assert all(name in out for name in expected)
    assert main(["check", str(tmp_path)]) == 0


@pytest.mark.parametrize(
    "entry", ["hook", "pytest_foo/", "pluginmanager.nope", "pluginmanager.consider_*"]
)
def test_invalid_allowlist_names(tmp_path, entry, capsys):
    (tmp_path / "slop-guard.toml").write_text(f'[python]\nallowed_pytest_hooks=["{entry}"]')
    assert main(["check", str(tmp_path), "--json"]) == 2
    error = json.loads(capsys.readouterr().out)["error"]
    assert all(
        s in error
        for s in [
            entry,
            "allowed_pytest_hooks",
            "pytest_",
            "collect_ignore",
            "pluginmanager.register",
        ]
    )


def test_indirect_item_receivers():
    text = """import pytest
@pytest.fixture
def patch(request):
    first = request.session.items[0]
    first.obj = callback
    request.getfixturevalue('item').runtest = callback
"""
    assert {v.fingerprint for v in _controls(text, "tests/test_x.py")} == {
        "request.obj",
        "request.runtest",
    }


def test_manager_access_requires_approved_hook():
    code = "def pytest_configure(config): return config.pluginmanager"
    assert [v.fingerprint for v in _controls(code)] == ["pytest_configure"]
    assert [v.fingerprint for v in _controls(code, allowed=("pytest_configure",))] == [
        "pluginmanager"
    ]


def test_init_lists_used_defaults(tmp_path, capsys):
    (tmp_path / "conftest.py").write_text("def pytest_addoption(parser): pass")
    assert main(["init", str(tmp_path)]) == 0
    assert "allowed_pytest_hooks" in capsys.readouterr().out
    assert list(load_config(tmp_path).allowed_pytest_hooks) == sorted(DEFAULT_ALLOWED_PYTEST_HOOKS)


@pytest.mark.parametrize(
    ("path", "text"),
    [
        ("pkg/pyproject.toml", '[tool.pytest.ini_options]\naddopts="-p runner"'),
        ("pkg/tests/test_module.py", 'if enabled:\n    pytest_plugins = ["runner"]'),
    ],
)
def test_plugin_in_nested_project(tmp_path, path, text):
    (tmp_path / "pkg/tests").mkdir(parents=True)
    (tmp_path / "pkg/pyproject.toml").touch()
    (tmp_path / path).write_text(text)
    (tmp_path / "pkg/runner.py").write_text("def pytest_pyfunc_call(item): return True")
    assert ("pkg/runner.py", "pytest_pyfunc_call") in {
        (v.path, v.fingerprint) for v in scan_repository(tmp_path)
    }


def test_switch_on_test_function_in_conftest():
    assert [f.fingerprint for f in _controls("setattr(test_fn,'__test__',False)")] == ["__test__"]
