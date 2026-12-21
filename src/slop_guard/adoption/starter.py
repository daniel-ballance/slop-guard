"""Produce small runnable projects without installing dependencies or touching an existing tree."""

import json
import tempfile
from pathlib import Path

from slop_guard.adoption.inventory import inspect_project
from slop_guard.adoption.setup import Changes, Options, apply, propose

PYTHON = """[project]
name = "service"
version = "0.1.0"
requires-python = ">=3.12"
dependencies = %s

[dependency-groups]
dev = ["pytest>=8.3", "pytest-cov>=6.0"]

[tool.pytest.ini_options]
pythonpath = ["src"]
"""
API = """from fastapi import FastAPI

from service.domain import greeting

app = FastAPI()


@app.get("/hello")
def hello(name: str) -> dict[str, str]:
    return {"message": greeting(name)}
"""
POSTGRES = """
import os

import psycopg


@app.get("/ready")
def ready() -> dict[str, bool]:
    with psycopg.connect(os.environ["DATABASE_URL"], connect_timeout=3) as connection:
        return {"ready": connection.execute("select 1").fetchone() == (1,)}
"""
API_TEST = """from fastapi.testclient import TestClient

from service.api import app


def test_http_greeting():
    response = TestClient(app).get("/hello", params={"name": "Ada"})
    assert response.status_code == 200
    assert response.json() == {"message": "Hello Ada"}
"""


def _python(packages: set[str]) -> dict[str, str]:
    files = {
        "src/service/__init__.py": "",
        "src/service/domain/__init__.py": """def greeting(name: str) -> str:
    return f"Hello {name}"
""",
        "tests/test_domain.py": """from service.domain import greeting


def test_greeting():
    assert greeting("Ada") == "Hello Ada"
""",
    }
    deps = []
    if "api" in packages:
        deps.extend(["fastapi", "uvicorn", "httpx2"])
        files["tests/test_api.py"] = API_TEST
        files["src/service/api.py"] = API
        if "database" in packages:
            deps.append("psycopg[binary]")
            imports, route = POSTGRES.split("@app")
            files["src/service/api.py"] = imports.strip() + "\n\n" + API + "\n\n@app" + route
    files["pyproject.toml"] = PYTHON % json.dumps(deps)
    return files


def _ts() -> dict[str, str]:
    pkg = {
        "name": "service",
        "private": True,
        "type": "module",
        "scripts": {"test": "vitest run", "typecheck": "tsc --noEmit"},
        "devDependencies": {
            "typescript": "7.0.2",
            "vitest": "5.1.2",
            "@vitest/coverage-v8": "5.1.2",
        },
    }
    return {
        "package.json": json.dumps(pkg, indent=2) + "\n",
        "tsconfig.json": """{
  "compilerOptions": {
    "strict": true,
    "target": "ES2023",
    "module": "NodeNext",
    "noEmit": true,
    "allowImportingTsExtensions": true
  },
  "include": ["src", "tests"]
}
""",
        "src/greeting.ts": """export function greeting(name: string) {
  return "Hello " + name;
}
""",
        "tests/greeting.test.ts": """import { expect, test } from "vitest";
import { greeting } from "../src/greeting.ts";

test("greets by name", () => {
  expect(greeting("Ada")).toBe("Hello Ada");
});
""",
    }


def starter(root: Path, packages: set[str], options: Options) -> Changes:
    if root.exists() or root.resolve() != root or root.is_symlink():
        msg = "Use a new directory for guard new."
        raise ValueError(msg)
    if ("database" in packages and "api" not in packages) or (
        "api" in packages and "python" not in packages
    ):
        msg = "The PostgreSQL starter needs --api and the API starter needs --python."
        raise ValueError(msg)
    files = {
        ".gitignore": ".venv/\n__pycache__/\n.pytest_cache/\n.coverage\nnode_modules/\ncoverage/\n"
    }
    warnings = []
    if "python" in packages:
        files.update(_python(packages))
        warnings.append("Review Python dependencies, run uv lock and commit uv.lock.")
    if "ts" in packages:
        files.update(_ts())
        warnings.append(
            "Review JS dependencies, run pnpm install --ignore-scripts and commit the lock."
        )
    with tempfile.TemporaryDirectory() as directory:
        sample = Path(directory).resolve()
        apply(sample, Changes(files), preview=False)
        setup = propose(inspect_project(sample), options)
    return Changes({**files, **setup.contents}, [*warnings, *setup.warnings])
