#!/usr/bin/env bash
set -euo pipefail

work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
result=0
SLOP_GUARD_PIN= bin/guard python --help > "$work/nopin" 2>&1 || result=$?
test "$result" = 2
grep -F 'bin/guard install' "$work/nopin"
bin/guard install "$work/guard"
cd "$work"
./guard --help | grep -F 'rules'
./guard rules --help | grep -F -- '--list'
./guard new app --python --ts --tasks --owner @sample/maintainers
cd app
git init --quiet -b main
uv lock
pnpm install --ignore-scripts
pnpm run typecheck
git add .
git -c user.name=Fixture -c user.email=fixture@example.org commit -qm 'Initial application'

../guard adopt --tasks --owner @sample/maintainers --agents
test -z "$(git status --porcelain)"
../guard verify --full --base main --receipts "$work"
../guard evidence --full --base main --receipts "$work" > "$work/clean"
test "$(grep -c 'verification overhead' "$work/clean")" = 2
sed -i 's/{name}/{name.strip()}/' src/service/domain/__init__.py
sed -i 's/+ name;/+ name.trim();/' src/greeting.ts
../guard verify --full --base main --receipts "$work"
test -s "$work/python.json"
test -s "$work/ts.json"
../guard audit --base main --receipts "$work"

printf '\nexport const stale = true;\n' >> src/greeting.ts
result=0
../guard evidence --full --base main --receipts "$work" > "$work/replay" || result=$?
test "$result" = 1
grep -F 'Stale evidence' "$work/replay"

printf '\n// forbidden\n' >> src/greeting.ts
result=0
../guard check --base main > "$work/check" || result=$?
test "$result" = 1
grep -F 'src/greeting.ts' "$work/check"

cd "$work"
mkdir -p parcel/src/parcel parcel/tests
cd parcel
git init --quiet -b main
cat > pyproject.toml <<'TOML'
[project]
name = "parcel"
version = "1.0.0"
requires-python = ">=3.12"
[project.scripts]
parcel = "parcel:main"
[build-system]
requires = ["uv_build>=0.11,<0.12"]
build-backend = "uv_build"
[dependency-groups]
dev = ["pytest>=8", "pytest-cov>=7", "coverage>=7.10"]
TOML
cat > src/parcel/__init__.py <<'PY'
import argparse


def main():
    parser = argparse.ArgumentParser(prog="parcel")
    parser.parse_args()
PY
cat > tests/test_example.py <<'PY'
import subprocess
import sys


def test_example(tmp_path):
    script = tmp_path / "pool_cleanup.py"
    script.write_text("assert 2 + 2 == 4\n")
    subprocess.run([sys.executable, str(script)], check=True)
PY
printf '.venv/\n__pycache__/\n.coverage\n.pytest_cache/\n' > .gitignore
uv lock
../guard adopt --tasks
empty_path=$(mktemp -d "$work/empty-path.XXXXXX")
python_bin=$(command -v python3)
result=0
env -i PATH="$empty_path" "$python_bin" -I verification/check-installed > "$work/stub" 2>&1 || result=$?
test "$result" = 127
grep -F 'SLOP_GUARD_LAUNCHER' "$work/stub"
if grep -qF 'Traceback' "$work/stub"; then exit 1; fi
git add .
git -c user.name=Fixture -c user.email=fixture@example.org commit -qm 'Adopt CLI checks'
../guard adopt --tasks
test -z "$(git status --porcelain)"
sed -i 's/prog="parcel"/prog="parcel", description="Shipping"/' src/parcel/__init__.py
../guard verify --base HEAD --full
../guard audit --base HEAD
printf '\ndef unused():\n    return 42\n' >> src/parcel/__init__.py
result=0
../guard verify --base HEAD --full > "$work/missed" || result=$?
test "$result" = 1
grep -F 'zero executions' "$work/missed"
git restore src/parcel/__init__.py
sed -i 's/^parcel = /parcel-alt = /' pyproject.toml
result=0
../guard verify --base HEAD > "$work/missing" 2>&1 || result=$?
test "$result" = 1
grep -F "Missing installed command 'parcel'" "$work/missing"
