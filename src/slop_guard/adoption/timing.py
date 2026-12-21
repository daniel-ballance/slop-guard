"""Give each edited timing case a private, atomic first-use marker across processes."""

import json
import tempfile
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path

from slop_guard.adoption.local import CheckError, FailureKind

ONCE = "{{once}}"
CLAIM = """from pathlib import Path
try:
    Path(__file__).with_name("claimed").mkdir()
except FileExistsError:
    first = False
else:
    first = True
"""


@contextmanager
def replacement(engine: str, edit: str, *, slow: bool) -> Generator[str, None, None]:
    if ONCE not in edit:
        yield edit
        return
    with tempfile.TemporaryDirectory(prefix="guard-once-") as folder:
        marker = Path(folder).resolve() / "claimed"
        if engine == "python":
            helper = marker.with_name("claim.py")
            helper.write_text(CLAIM, encoding="utf-8")
            expression = f"__import__('runpy').run_path({str(helper)!r})['first']"
        else:
            path = json.dumps(str(marker))
            expression = (
                f"process.getBuiltinModule('node:fs').mkdirSync({path}, "
                "{recursive: true}) !== undefined"
            )
        yield edit.replace(ONCE, f"({expression})")
        if not marker.is_dir():
            msg = "The {{once}} timing edit never ran. Check the command and selected input."
            kind = FailureKind.FAILED_CONTROL if slow else FailureKind.WRONG_FAILURE
            raise CheckError(kind, msg)
