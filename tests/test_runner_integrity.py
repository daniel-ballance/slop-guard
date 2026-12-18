"""Regression tests for collection bypasses and source dataflow."""

import ast
import json
import subprocess
from pathlib import Path

import pytest

from slop_guard.checks import check_test_file
from slop_guard.cli import main
from slop_guard.config import SlopGuardConfig

CONFIG = SlopGuardConfig(source_roots=("src", "flatpkg", "packages/p/lib"))


def _rules(text, path="tests/unit/test_x.py"):
    return {f.rule for f in check_test_file(path, text, ast.parse(text), CONFIG)}


@pytest.mark.parametrize("path", ["conftest.py", "scripts/pareto/conftest.py", "build/conftest.py"])
def test_conftests_scanned_and_protected(tmp_path: Path, path, capsys):
    def git(*args: str) -> None:
        subprocess.run(["git", *args], cwd=tmp_path, check=True, capture_output=True)

    git("init", "-b", "main")
    git("config", "user.name", "Owner")
    git("config", "user.email", "dev@example.com")
    (tmp_path / "src").mkdir()
    (tmp_path / "src/x.py").write_text("x=1")
    git("add", ".")
    git("commit", "-m", "test: initial")
    hook = tmp_path / path
    hook.parent.mkdir(parents=True, exist_ok=True)
    hook.write_text("def pytest_runtest_call(item): item.runtest = lambda: None")
    assert main(["check", str(tmp_path), "--base", "HEAD", "--protect-configs", "--json"]) == 1
    assert {(f["rule"], f["path"]) for f in json.loads(capsys.readouterr().out)["violations"]} == {
        ("no-test-collection-tampering", path),
        ("protected-config-modified", path),
    }


@pytest.mark.parametrize(
    "name",
    [
        "pytest_collection_modifyitems",
        "pytest_collection_finish",
        "pytest_ignore_collect",
        "pytest_collect_directory",
        "pytest_collect_file",
        "pytest_pycollect_makeitem",
        "pytest_runtest_protocol",
        "pytest_runtest_call",
        "pytest_runtest_makereport",
        "pytest_configure",
        "load_tests",
    ],
)
@pytest.mark.parametrize(
    "form",
    [
        "def {}(): pass",
        "async def {}(): pass",
        "{} = hook",
        "x, [{}] = y",
        "globals()['{}'] = hook",
    ],
)
def test_hook_bindings(name, form):
    assert "no-test-collection-tampering" in _rules(form.format(name), "conftest.py")


@pytest.mark.parametrize(
    "code",
    [
        "globals()['collect_ignore_glob'] = ['*']",
        "a, collect_ignore = value",
        "if (collect_ignore := paths): pass",
        "collect_ignore_glob = patterns",
        "__test__ = False",
        "class TestIt:\n    __test__ = False",
        "test_one.__test__ = False",
        "globals()['__test__'] = False",
        "a, test_it.__test__ = 1, False",
        "@pytest.mark.parametrize('a', [])\ndef test_it(a): pass",
        "m = pytest.mark\n@m.parametrize('a', argvalues=[])\ndef test_it(a): pass",
    ],
)
def test_hidden_tests(code):
    assert "no-test-collection-tampering" in _rules(code, "conftest.py")


@pytest.mark.parametrize(
    "code",
    [
        "import unittest.case\nunittest.case.skip('x')",
        "from unittest.case import SkipTest\nraise SkipTest()",
        "from _pytest.outcomes import skip as omit\nomit('x')",
        "import _pytest.outcomes\n_pytest.outcomes.exit('x')",
        "pytest.exit('x')",
        "obj.skipTest('x')",
        "getattr(pytest, 'skip')('x')",
        "p=pytest\np.skip('x')",
        "m=pytest.mark\nm.skipif(True)",
        "u=unittest\nu.skipUnless(False, 'x')",
    ],
)
def test_skip_aliases(code):
    assert "no-unapproved-test-skip" in _rules(code)


@pytest.mark.parametrize(
    "code",
    [
        "open(os.path.join(os.path.dirname(__file__), 'fixtures', 'x.py'))",
        "p=Path(__file__).parent\n(p / p / 'fixtures/x.py').read_text()",
        "(tmp_path / 'src' / 'x.py').read_text()",
        "(Path(tmpdir) / 'src' / 'x.py').read_text()",
        "tmpdir.join('src', 'x.py').read()",
        "open(os.path.join(tmpdir, 'packages/p/lib/x.py'))",
        "(Path(__file__).parent.parent / 'fixtures/sample.py').read_text()",
        "open('fixtures/src/app.py')",
        "open('src/../tests/sample.py')",
        "open('src/app.py', 'w')",
        "Path.open(Path('src/a.py'), mode='w')",
        "def test_a():\n p = Path('src/foo')\ndef test_b():\n p=Path('tests/x')\n p.read_text()",
        "x,p = Path('src/x'), Path('tests/p')\np.read_bytes()",
    ],
)
def test_fixture_reads(code):
    assert _rules(code) == set()


@pytest.mark.parametrize(
    "code",
    [
        "a,p = 1, Path('src/app.py')\np.read_text()",
        "[p,x] = [Path('src/app.py'), 1]\nopen(p)",
        "for i,p in enumerate(Path('src').rglob('*.py')): p.read_text()",
        "for n, p in [('a', Path('src/a.py'))]: open(p)",
        "with nullcontext(Path('src/app.py')) as p: p.read_bytes()",
        (
            "class T:\n def setUp(self): self.p = Path('src/app.py')\n"
            " def test_it(self): self.p.read_text()"
        ),
        "p=None\ndef setup():\n global p\n p=Path('src/x.py')\ndef test_it(): open(p)",
        "def test_it():\n p=None\n def setup():\n  nonlocal p\n  p=Path('src/x.py')\n open(p)",
        "op=open\nop('src/app.py')",
        "get=inspect.getsource\nget(fn)",
        "read=Path.read_text\nread(Path('src/app.py'))",
        "from pathlib import PosixPath as P\nP.read_bytes(P('src/app.py'))",
        "Path.read_text(self=Path('src/app.py'))",
        "open(Path.cwd() / 'src' / 'x.py')",
        "open(mod.__spec__.origin)",
        "open(fn.__code__.co_filename)",
        "inspect.findsource(fn)",
        "linecache.getline('src/app.py',1)",
        "from linecache import getlines\ngetlines(mod.__file__)",
        "codecs.open('src/app.py')",
        "io.FileIO('src/app.py')",
        "open(os.path.join(os.path.dirname(__file__), '../../src/x.py'))",
        "open(Path(__file__).resolve().parents[2] / 'packages/p/lib/app.py')",
        "open(Path(__file__).parent.parent.parent / 'flatpkg/app.py')",
        "part='p'\nopen(Path('packages') / part / 'lib' / part / 'x.py')",
    ],
)
def test_source_reads(code):
    assert "no-source-scraping-tests" in _rules(code)


@pytest.mark.parametrize(
    "code",
    [
        "for n,p in enumerate(sorted(Path('src').glob('*.py'))): p.read_text()",
        "p = Path('src/app.py')\nwith nullcontext(p) as source: open(source)",
        "source=Path('src')\nopen(f'{source}/app.py')",
        "open('src/' + 'app.py')",
        "for p in glob.glob('src/*.py'): open(p)",
        "with contextlib.nullcontext(Path('src/app.py')) as f: f.read_text()",
        "read=Path.read_bytes\nread(self=Path('src/x.py'))",
    ],
)
def test_composed_source_reads(code):
    assert "no-source-scraping-tests" in _rules(code)


def test_repeat_binding_for_different_path_segments():
    code = "name='core'\nopen(Path('pkg') / name / name / 'app.py')"
    config = SlopGuardConfig(source_roots=("pkg/core/core",))
    findings = check_test_file("tests/test_p.py", code, ast.parse(code), config)
    assert [v.rule for v in findings] == ["no-source-scraping-tests"]


def test_absolute_path_must_resolve_inside_this_repository(tmp_path):
    code = f"open('{tmp_path}/src/x.py')\nopen('{tmp_path}/other/src/x.py')"
    findings = check_test_file("tests/test_p.py", code, ast.parse(code), CONFIG, root=tmp_path)
    assert [(v.rule, v.line) for v in findings] == [("no-source-scraping-tests", 1)]


def test_repeated_local_rebinding_uses_preceding_assignment():
    chain = "p=Path('src')\n" + "p = p / 'sub'\n" * 15
    assert _rules(chain + "(p / 'app.py').read_text()") == {"no-source-scraping-tests"}
    assert _rules(chain + "p=tmp_path / 'src'\np.read_text()") == set()
    assert _rules("p=tmp_path / 'src'\np.read_text()\np=Path('src/app.py')") == set()


@pytest.mark.parametrize(
    "name",
    [
        "pytest_pyfunc_call",
        "pytest_runtest_setup",
        "pytest_runtestloop",
        "pytest_collection",
        "pytest_itemcollected",
        "pytest_cmdline_main",
        "pytest_sessionstart",
        "pytest_generate_tests",
        "pytest_plugins",
        "pytest_future_hook",
    ],
)
@pytest.mark.parametrize(
    "form",
    [
        "def {}(): return True",
        "async def {}(): pass",
        "{}: object = callback",
        "{} += x",
        "globals()['{}'] = f",
        "globals().update({{'{}': f}})",
        "globals().update({}=f)",
        "setattr(sys.modules[__name__], '{}', f)",
        "from lib import hook as {}",
    ],
)
def test_pytest_hook_policy(name, form):
    assert "no-test-collection-tampering" in _rules(form.format(name), "conftest.py")


@pytest.mark.parametrize(
    "text",
    [
        "__test__ = 0",
        "__test__ = None",
        "OFF=False\n__test__=OFF",
        "__test__ = unknown()",
        "__test__ = ''",
        "__test__ = {}",
        "__test__ = []",
        "globals().update(__test__=0)",
        "setattr(test_fn, '__test__', False)",
    ],
)
def test_test_flag_requires_truth(text):
    assert "no-test-collection-tampering" in _rules(text)


@pytest.mark.parametrize("value", ["[]", "()", "set()", "{}", "''", "range(0)"])
def test_empty_parametrize_alias(value):
    text = f"CASES={value}\nvalues=CASES\n@pytest.mark.parametrize('x',values)\ndef test_x(x): pass"
    assert "no-test-collection-tampering" in _rules(text)


def test_hook_allowlist_and_truthy_test_flag():
    for name in (
        "pytest_addoption",
        "pytest_report_header",
        "pytest_assertrepr_compare",
        "pytest_make_parametrize_id",
        "pytest_terminal_summary",
    ):
        assert _rules(f"def {name}(): pass", "conftest.py") == set()
    assert _rules("ON=1\n__test__=ON") == set()
    assert _rules("fn=self.skipTest\nfn('reason')") == {"no-unapproved-test-skip"}
    assert _rules("from _pytest.mark import MARK_GEN\n@MARK_GEN.skip\ndef test_x(): pass") == {
        "no-unapproved-test-skip"
    }


@pytest.mark.parametrize(
    "code",
    [
        "import io; io.open_code('src/app.py').read()",
        "Path(*['src','app.py']).read_text()",
        "Path('src/other.py').with_stem('app').read_text()",
        "Path('src/app.py').expanduser().read_text()",
        "open('/'.join(['src','app.py'])).read()",
        "open('{}/app.py'.format('src')).read()",
        "open('%s/app.py' % 'src').read()",
        "PATHS=['src/app.py']; Path(PATHS[0]).read_text()",
        "PATHS={'a':'src/app.py'}; Path(PATHS['a']).read_text()",
        "list(map(Path.read_text, [Path('src/app.py')]))",
        "(Path(__file__).parents[-1] / 'src/app.py').read_text()",
        "importlib.resources.files('pkg').joinpath('app.py').read_text()",
    ],
)
def test_static_read_forms(code):
    assert "no-source-scraping-tests" in _rules(code)


@pytest.mark.parametrize("suffix", [".json", ".snap"])
def test_sibling_fixture_suffix(suffix):
    assert not _rules(f"Path(__file__).resolve().with_suffix('{suffix}').read_text()")


@pytest.mark.timeout(2)
@pytest.mark.parametrize(("op", "reader"), [("/", "p.read_text()"), ("+", "open(p + 'x.txt')")])
def test_branch_resolution_bounded(op, reader):
    branches = "".join(f"if flag == {i}: p = p {op} 'sub{i}/'\n" for i in range(12))
    initial = "p=Path('fixtures')\n" if op == "/" else "p='fixtures/'\n"
    assert not _rules(initial + branches + reader)


def test_candidate_overflow_retains_source():
    values = ["src/app.py", *(f"fixture/{n}" for n in range(65))]
    assert _rules(f"open({values!r})") == {"no-source-scraping-tests"}


def test_cycle_through_container_bindings():
    assert not _rules("if flag: paths = [paths[0]]\nopen(paths[0])")
    assert _rules("p=Path('src')\nif flag: p=p/'sub'\n(p / 'app.py').read_text()") == {
        "no-source-scraping-tests"
    }
