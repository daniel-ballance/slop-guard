"""Generated project launcher stubs and recognized predecessor digests."""

import hashlib
from collections.abc import Set as AbstractSet
from pathlib import Path

from slop_guard.adoption.inventory import Project, read

ADAPTER = "verification/run-guard"
LOCAL = "verification/check-local"
CONSUMER = "verification/check-installed"
BRIDGE = "verification/check-rules"
PREVIOUS_ADAPTER = "7b999b34d8d10f153f15cb5e767e1a3ddb1077c4d8e1a2accd9c0587d831ddef"
LEGACY_ADAPTER = "a0c44d409bb7104a3903188d7ab04a0a3cf3b9b40bab0e67aee6a51713d28a99"
PREVIOUS_LOCAL = "e79c9e58fb9cf1153b5f6185612f310140d99d6acc8374b3488d0f5b14e331f4"

ADAPTER_HASHES = frozenset(
    {
        PREVIOUS_ADAPTER,
        "efe98611bab74a05b20f743cf6780c955c98e2c8020ddd0a49f6924a2a7fbdfc",
        "07ba3addc38127b14e6901b07f26ab3290d632413e75f76a92524131d96249a8",
        LEGACY_ADAPTER,
        "edfd266f81452d15c2ace0102bd4d54e343558bb57023288b9c04af972922b32",
        "b3be9923489f3e0950373e08c0b7b569cd86be96c57798122f3c61325a0d5cab",
        "556ee649681ff8a4121b98b097ae7f6fd69779a97e544a5cfbfdfd99b64a15b9",
    }
)
INSTALLED_HASHES = frozenset(
    {
        "f6e0b76f29a1f5716247f9a8d41473778a564d34216463becb2faed79d701e66",
        "02bc2d5d47b4e22841f152c9e299e3d0709de1357d09d2e9fa9c14e37f708dbb",
    }
)
LOCAL_HASHES = frozenset(
    {
        PREVIOUS_LOCAL,
        "04ff50bedfed73d982d01747a6d14d3f42e2a1f5be1de788035d4a9ce41a63dc",
        "df47a3a42a21db2c23163d8cb7a65e71a6938eda27ba712244cb0ef97025d05c",
    }
)
BRIDGE_HASHES = frozenset(
    {
        "93541ea1bcbfd8e7f7ab7b17822cb902149cb78f492fce8058f345b176e4a850",
    }
)

_BRIDGE_DOC = (
    '"""Delegate to the same isolated Slop Guard installation that started verification."""\n'
)
RULES_BRIDGE = (
    _BRIDGE_DOC
    + """import os
import sys

if python := os.getenv("SLOP_GUARD_SCANNER_PYTHON"):
    entry = "from slop_guard.adoption.rule_runner import main; sys.exit(main())"
    try:
        os.execv(python, [python, "-I", "-c", "import sys; " + entry, *sys.argv[1:]])
    except (OSError, ValueError) as exc:
        sys.stderr.write(f"Cannot start SLOP_GUARD_SCANNER_PYTHON ({python}): {exc}\\n")
        sys.exit(127)
guard = os.getenv("SLOP_GUARD_LAUNCHER", "guard")
try:
    os.execvp(guard, [guard, "rules", *sys.argv[1:]])
except (OSError, ValueError) as exc:
    sys.stderr.write(
        f"Cannot start Slop Guard launcher {guard!r} ({exc}). "
        "Run bin/guard install and put guard on PATH, or set SLOP_GUARD_LAUNCHER "
        "to bin/guard and SLOP_GUARD_PIN to the reviewed 40-character commit SHA.\\n"
    )
    sys.exit(127)
"""
)


def runtime_launcher(task: str) -> str:
    return f'''"""Use the Slop Guard runtime selected by the verification job."""
import os
import sys

args = ["{task}", sys.executable, *sys.argv[1:]]
if python := os.getenv("SLOP_GUARD_SCANNER_PYTHON"):
    try:
        os.execv(python, [python, "-I", "-m", "slop_guard.adoption.runtime", *args])
    except (OSError, ValueError) as exc:
        sys.stderr.write(f"Cannot start SLOP_GUARD_SCANNER_PYTHON ({{python}}): {{exc}}\\n")
        sys.exit(127)
guard = os.getenv("SLOP_GUARD_LAUNCHER", "guard")
try:
    os.execvp(guard, [guard, "runtime", *args])
except (OSError, ValueError) as exc:
    sys.stderr.write(
        f"Cannot start Slop Guard launcher {{guard!r}} ({{exc}}). "
        "Run bin/guard install and put guard on PATH, or set SLOP_GUARD_LAUNCHER "
        "to bin/guard and SLOP_GUARD_PIN to the reviewed 40-character commit SHA.\\n"
    )
    sys.exit(127)
'''


def bridge_command(engine: str, key: str) -> list[str]:
    return ["uv", "run", "--no-project", "--python", "3.12", "python", "-I", BRIDGE, engine, key]


def matches(root: Path, path: str, current: str, hashes: AbstractSet[str]) -> bool:
    original = read(root, path)
    return original == current or hashlib.sha256(original.encode()).hexdigest() in hashes


def upgrades(project: Project, *, extra_adapter: str = "", extra_local: str = "") -> dict[str, str]:
    adapter_hashes = ADAPTER_HASHES | ({extra_adapter} if extra_adapter else set())
    local_hashes = LOCAL_HASHES | ({extra_local} if extra_local else set())
    specs = (
        (ADAPTER, runtime_launcher("runner"), adapter_hashes),
        (CONSUMER, runtime_launcher("installed"), INSTALLED_HASHES),
        (LOCAL, runtime_launcher("local"), local_hashes),
        (BRIDGE, RULES_BRIDGE, BRIDGE_HASHES),
    )
    result: dict[str, str] = {}
    for path, current, hashes in specs:
        if path not in project.files:
            continue
        original = read(project.root, path)
        if original != current and hashlib.sha256(original.encode()).hexdigest() in hashes:
            result[path] = current
    return result
