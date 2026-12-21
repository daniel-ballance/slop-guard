"""Tests for stdlib-only TOML relocation, round-trip checks, and taskfile helpers."""

import tomllib

import pytest

from slop_guard.adoption.policy_text import (
    _header_path,
    append_section,
    deep_equal,
    format_key,
    format_value,
    read_raw,
    remove_legacy_python_sections,
    render_python_policy,
    replace_python_verification,
    require_equal,
    update_python_disabled_rules,
)
from slop_guard.adoption.taskfiles import (
    bind_checks,
    merge_python_tasks_section,
    render_tasks,
)


def test_remove_legacy_preserves_crlf_comments_multiline_strings_and_arrays():
    td = '"' * 3
    ts = "'" * 3
    raw = (
        "[project]\r\n"
        'name = "demo"\r\n'
        f"description = {td}\r\n"
        "[tool.slop-guard]\r\n"
        f'fake = "quoted \\"value\\" still inside"{td}"\r\n'
        f"raw = {ts}\r\n"
        "[tool.slop-guard-verification]\r\n"
        f"not_a_table = true{ts}\r\n"
        "items = [\r\n"
        '  ["nested"],\r\n'
        '  "single \\"escaped\\"",\r\n'
        "  'literal',\r\n"
        "] # trailing comment\r\n"
        "\r\n"
        '[tool."slop-guard"] # legacy header\r\n'
        'source_roots = ["src"]\r\n'
        "\r\n"
        '[[tool."slop-guard-verification".areas]]\r\n'
        'id = "core"\r\n'
        'paths = ["src"]\r\n'
        "\r\n"
        "# keep this comment for ty\r\n"
        "[tool.ty]\r\n"
        'python-version = "3.12"\r\n'
    )
    updated = remove_legacy_python_sections(raw)
    assert "\r\n" in updated
    assert "\n" not in updated.replace("\r\n", "")
    assert "# keep this comment for ty\r\n[tool.ty]\r\n" in updated
    assert '[tool."slop-guard"]' not in updated
    assert "slop-guard" in tomllib.loads(updated)["project"]["description"]
    assert tomllib.loads(updated)["tool"] == {"ty": {"python-version": "3.12"}}


def test_remove_legacy_preserves_explicit_tool_table_and_missing_final_newline():
    with_tool = '[tool]\n\n[tool.slop-guard]\nsource_roots = ["src"]\n'
    updated_tool = remove_legacy_python_sections(with_tool)
    assert tomllib.loads(updated_tool) == {"tool": {}}

    at_start = '[tool.slop-guard]\nsource_roots = ["src"]\n\n[project]\nname = "élan"'
    updated_start = remove_legacy_python_sections(at_start)
    assert updated_start == '[project]\nname = "élan"'

    at_end = (
        '[project]\nname = "demo"\n\n'
        "[tool.slop-guard.verification]\nmin_tests = 2\n"
        '[tool.slop-guard]\nsource_roots = ["src"]'
    )
    updated_end = remove_legacy_python_sections(at_end)
    assert updated_end == '[project]\nname = "demo"\n'


@pytest.mark.parametrize(
    "raw",
    [
        '[tool]\nslop-guard = { source_roots = ["src"] }\n',
        "tool.slop-guard.max_file_loc = 100\n",
        "[tool]\nslop-guard-verification = { min_tests = 2 }\n",
        '[tool.slop-guard]\nsource_roots = ["src"]\nverification = { runner = ["pytest"] }\n',
        '[tool.slop-guard]\nsource_roots = ["src"]\nverification.runner = ["pytest"]\n',
    ],
)
def test_remove_legacy_rejects_inline_and_dotted_layouts(raw: str):
    with pytest.raises(ValueError, match=r"Unsupported|unsupported"):
        remove_legacy_python_sections(raw)


def test_render_python_policy_formatting_and_append_section():
    policy = {
        "source_roots": ["src"],
        "max_file_loc": 300,
        "required_version": ">=0.3.0",
        "verification": {"ignored": True},
    }
    verification = {
        "runner": ["uv", "run", "--locked", "pytest"],
        "min_tests": 5,
        "mutation_score": 0.85,
        "profiles": {"ios.v2": {"runner": ["pytest", "-m", "ios"]}},
        "areas": [
            {
                "id": "core",
                "paths": ["src"],
                "regressions": {"test.case": "expected érror"},
                "profile_checks": {"ios.v2": ["sim"]},
            },
            {
                "id": "empty",
                "paths": ["src"],
                "regressions": {},
            },
        ],
    }
    rendered = render_python_policy(policy, verification)
    parsed = tomllib.loads(rendered)
    assert parsed["python"] == {
        "source_roots": ["src"],
        "max_file_loc": 300,
        "required_version": ">=0.3.0",
    }
    assert parsed["python-verification"]["profiles"]["ios.v2"]["runner"] == ["pytest", "-m", "ios"]
    assert parsed["python-verification"]["areas"][0]["regressions"] == {
        "test.case": "expected érror"
    }
    assert parsed["python-verification"]["areas"][1]["regressions"] == {}
    assert format_key("plain_key-1") == "plain_key-1"
    assert format_key("dotted.key") == '"dotted.key"'
    assert format_value(value=True) == "true"
    assert format_value(value=False) == "false"
    assert format_value(1.5) == "1.5"
    assert append_section("", "[python]\n") == "[python]\n"
    assert append_section("[ts]\n\n", "[python]\n") == "[ts]\n\n[python]\n"
    assert append_section("[ts]\n", "[python]\n") == "[ts]\n\n[python]\n"
    assert append_section("[ts]", "[python]\n") == "[ts]\n\n[python]\n"


def test_format_and_render_error_paths_and_deep_equal():
    assert deep_equal({"a": [1, True]}, {"a": [1, True]})
    assert not deep_equal(1, right=True)
    assert not deep_equal([1], [1, 2])
    with pytest.raises(ValueError, match="non-finite"):
        format_value(float("nan"))
    with pytest.raises(TypeError, match="Unsupported TOML value"):
        format_value(object())
    with pytest.raises(TypeError, match="verification profile"):
        render_python_policy({}, {"profiles": {"bad": "nope"}})
    with pytest.raises(TypeError, match="verification area"):
        render_python_policy({}, {"areas": ["bad"]})


def test_replace_python_verification_and_merge_python_tasks():
    raw = (
        '[ts]\nsource_roots = ["web"]\n\n'
        '[python]\nsource_roots = ["src"]\n\n'
        "[python.verification]\nmin_tests = 3\n"
    )
    updated = replace_python_verification(raw, {"runner": ["pytest"], "min_tests": 3})
    parsed = tomllib.loads(updated)
    assert parsed["ts"] == {"source_roots": ["web"]}
    assert parsed["python"] == {"source_roots": ["src"]}
    assert parsed["python-verification"] == {"runner": ["pytest"], "min_tests": 3}

    inline = '[python]\nsource_roots = ["src"]\nverification = { min_tests = 2 }\n'
    with pytest.raises(ValueError, match="unsupported"):
        replace_python_verification(inline, {"runner": ["pytest"]})

    fresh = merge_python_tasks_section("", ["pytest"], always_run_suite=True)
    assert tomllib.loads(fresh)["python"]["always_run_suite"] is True
    ts_only = '[ts]\nsuite = ["vitest"]\n'
    appended = merge_python_tasks_section(ts_only, ["pytest"], always_run_suite=False)
    assert tomllib.loads(appended)["ts"]["suite"] == ["vitest"]
    assert tomllib.loads(appended)["python"]["suite"] == ["pytest"]
    no_suite = '[python]\n\n[python.checks]\nlint = ["ruff"]\n'
    filled = merge_python_tasks_section(no_suite, ["pytest"], always_run_suite=True)
    assert tomllib.loads(filled)["python"]["suite"] == ["pytest"]
    assert tomllib.loads(filled)["python"]["always_run_suite"] is True
    assert merge_python_tasks_section(filled, ["pytest"], always_run_suite=True) == filled
    with pytest.raises(ValueError, match="Cannot safely update"):
        merge_python_tasks_section(
            '[python.checks]\nlint = ["ruff"]\n', ["pytest"], always_run_suite=True
        )


def test_read_raw_refuses_symlinks_and_directories(tmp_path):
    (tmp_path / "dir").mkdir()
    with pytest.raises(ValueError, match="regular file"):
        read_raw(tmp_path, "dir")
    target = tmp_path / "real.toml"
    target.write_text("[project]\n", encoding="utf-8")
    (tmp_path / "link.toml").symlink_to(target)
    with pytest.raises(ValueError, match="symlink"):
        read_raw(tmp_path, "link.toml")
    assert read_raw(tmp_path, "missing.toml") == ""
    assert _header_path("[invalid header") is None
    with pytest.raises(ValueError, match="Round-trip verification failed"):
        require_equal({"a": 1}, {"a": 2}, "testing")


def test_non_bmp_unicode_and_taskfile_merge_edge_cases():
    emoji_suite = [
        "uv",
        "run",
        "--locked",
        "pytest",
        "--cov=src/🚀",
        "--junitxml={evidence}/junit.xml",
    ]
    fresh = merge_python_tasks_section("", emoji_suite, always_run_suite=True)
    assert tomllib.loads(fresh)["python"]["suite"] == emoji_suite
    assert tomllib.loads(fresh)["python"]["always_run_suite"] is True

    ts_only = '[ts]\nsuite = ["vitest"]\n'
    appended = merge_python_tasks_section(ts_only, emoji_suite, always_run_suite=False)
    assert tomllib.loads(appended)["python"]["suite"] == emoji_suite

    existing_py = "[python]\n\n[python.checks]\n"
    merged_emoji = merge_python_tasks_section(existing_py, emoji_suite, always_run_suite=False)
    assert tomllib.loads(merged_emoji)["python"]["suite"] == emoji_suite

    rendered = render_tasks({"python": emoji_suite}, {})
    assert tomllib.loads(rendered)["python"]["suite"] == emoji_suite
    bound = bind_checks(rendered, "python", {"check.😀": ["echo", "😀"]})
    assert tomllib.loads(bound)["python"]["checks"]["check.😀"] == ["echo", "😀"]

    always_false = '[python]\nsuite = ["pytest"]\nalways_run_suite = false\n'
    flipped = merge_python_tasks_section(always_false, ["pytest"], always_run_suite=True)
    assert tomllib.loads(flipped)["python"]["always_run_suite"] is True

    always_false_crlf = "[python]\r\nalways_run_suite = false\r\n"
    flipped_crlf = merge_python_tasks_section(always_false_crlf, ["pytest"], always_run_suite=True)
    assert tomllib.loads(flipped_crlf)["python"] == {
        "suite": ["pytest"],
        "always_run_suite": True,
    }

    no_nl_header = "[python]"
    spliced = merge_python_tasks_section(no_nl_header, ["pytest"], always_run_suite=True)
    assert tomllib.loads(spliced)["python"] == {"suite": ["pytest"], "always_run_suite": True}

    inline_false = 'python = { suite = ["pytest"], always_run_suite = false }\n'
    with pytest.raises(ValueError, match="Cannot safely update"):
        merge_python_tasks_section(inline_false, ["pytest"], always_run_suite=True)


def test_empty_areas_and_profiles_round_trip_and_disabled_rules_update():
    verification = {"runner": ["pytest"], "profiles": {}, "areas": []}
    rendered = render_python_policy({"source_roots": ["src"]}, verification)
    assert tomllib.loads(rendered)["python-verification"] == verification

    existing = '[ts]\nsource_roots = ["web"]\n\n[python]\nsource_roots = ["src"]\n'
    updated_verif = replace_python_verification(existing, verification)
    assert tomllib.loads(updated_verif)["python-verification"] == verification

    multiline_sg = (
        '[ts]\nsource_roots = ["web"]\n\n'
        "[python]\n"
        'source_roots = ["src"]\n'
        "disabled_rules = [\n"
        '  "shim-budget-exceeded",\n'
        '  "max-file-loc",\n'
        "]\n\n"
        "[python-verification]\n"
        "min_tests = 2\n"
    )
    kept_one = update_python_disabled_rules(multiline_sg, ["max-file-loc"])
    parsed_kept = tomllib.loads(kept_one)
    assert parsed_kept["ts"] == {"source_roots": ["web"]}
    assert parsed_kept["python"]["disabled_rules"] == ["max-file-loc"]
    assert parsed_kept["python-verification"] == {"min_tests": 2}

    removed_all = update_python_disabled_rules(multiline_sg, [])
    parsed_removed = tomllib.loads(removed_all)
    assert "disabled_rules" not in parsed_removed["python"]
    assert parsed_removed["ts"] == {"source_roots": ["web"]}

    no_nl_sg = '[python]\nsource_roots = ["src"]\ndisabled_rules = ["shim-budget-exceeded"]'
    assert (
        "disabled_rules" not in tomllib.loads(update_python_disabled_rules(no_nl_sg, []))["python"]
    )
    assert tomllib.loads(update_python_disabled_rules(no_nl_sg, ["max-file-loc"]))["python"][
        "disabled_rules"
    ] == ["max-file-loc"]

    inline_py = 'python = { source_roots = ["src"], disabled_rules = ["shim-budget-exceeded"] }\n'
    with pytest.raises(ValueError, match="Cannot safely update"):
        update_python_disabled_rules(inline_py, [])
