"""Create a disposable project for adoption challenges."""

import json
import sys

from slop_guard.adoption import provision, replay, rules
from slop_guard.adoption.inventory import POLICY, inspect_project
from slop_guard.adoption.setup import ADAPTER, TASK_RUNNER, TASKS, Changes, apply

GOOD = [sys.executable, "-I", "-c", "pass"]
PROBE = """
[[python.probe]]
capability = "examples"
source = "src/rates.py"
current = "PRICE = 42"
defect = "PRICE = 43"
failure = "wrong price"
"""
CHECK = [
    sys.executable,
    "-I",
    "-c",
    "import runpy; assert runpy.run_path('src/rates.py')['PRICE']==42, 'wrong price'",
]


def project(root):
    (root / "verification").mkdir()
    (root / "src").mkdir()
    (root / "tests").mkdir()
    (root / "src/rates.py").write_text("PRICE = 42\n")
    (root / "tests/test_rates.py").write_text("def test_rate():\n    assert True\n")
    (root / "pyproject.toml").write_text('[project]\nname="parcel"\nversion="1.0"\n')
    (root / POLICY).write_text(
        f"[python-verification]\nrunner={json.dumps(TASK_RUNNER)}\n"
        '[python]\nsource_roots=["src"]\ntest_roots=["tests"]\nmax_function_loc=60\n'
    )
    (root / ADAPTER).write_text(provision.launcher("runner"))
    (root / TASKS).write_text("[python]\n[python.checks]\n")
    (root / rules.MANIFEST).write_text(rules.template(("python",)))
    replay._git(root, "init", "-b", "main")
    replay._git(root, "add", ".")
    replay._git(
        root, "-c", "user.name=A", "-c", "user.email=a@example.org", "commit", "-m", "initial"
    )
    replay._git(root, "update-ref", "refs/remotes/origin/main", "HEAD")
    return inspect_project(root)


def update(root):
    changes = Changes()
    provision.provision(inspect_project(root), changes)
    apply(root, changes, preview=False)
    return inspect_project(root)


def justify(root):
    (root / "verification").mkdir(exist_ok=True)
    (root / rules.MANIFEST).write_text(
        "[python.rationale]\n"
        'composition={source="pyproject.toml", evidence="[project]", '
        'reason="Keep tooling dependencies separate from runtime dependencies"}\n'
        'custom-rules={source="pyproject.toml", evidence="name", '
        'reason="Keep the public distribution name stable"}\n'
    )
