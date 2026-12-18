"""Rule documentation catalog powering `slop-guard explain`."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class RuleDoc:
    """Human- and agent-readable explanation for one guardrail rule."""

    rule: str
    summary: str
    why: str
    fix: str
    grandfatherable: bool = True


RULE_CATALOG: dict[str, RuleDoc] = {
    "missing-src-tree": RuleDoc(
        rule="missing-src-tree",
        summary="Configured source root does not exist.",
        why="A silent empty scan would turn the entire static gate into a false green.",
        fix="Configure `source_roots` in `slop-guard.toml` or `[tool.slop-guard]`.",
        grandfatherable=False,
    ),
    "missing-test-tree": RuleDoc(
        "missing-test-tree",
        "A trusted Python test root is missing or empty.",
        "Removing a suite bypasses its static checks.",
        "Restore the suite or have owners review the root change.",
        grandfatherable=False,
    ),
    "empty-src-tree": RuleDoc(
        rule="empty-src-tree",
        summary="A source root has no Python files.",
        why="Scanning zero files cannot establish compliance.",
        fix="Verify `source_roots` and `exclude_paths` in policy configuration.",
        grandfatherable=False,
    ),
    "escaping-symlink": RuleDoc(
        rule="escaping-symlink",
        summary="Symlink detected in source, tests, tool configuration or a lockfile.",
        why="Symlinks can pull untrusted code outside the repository or disguise files.",
        fix="Replace symlinks with real tracked files inside the repository.",
        grandfatherable=False,
    ),
    "syntax-error": RuleDoc(
        rule="syntax-error",
        summary="Python file failed ast.parse under the active interpreter.",
        why="Unparseable code bypasses AST guardrails or targets a newer Python grammar.",
        fix="Fix the syntax error or run slop-guard on the target repository's Python version.",
        grandfatherable=False,
    ),
    "no-shadow-tool-config": RuleDoc(
        rule="no-shadow-tool-config",
        summary="Tool configuration is absent from the trusted allowlist.",
        why="Subdirectory ruff.toml, pytest.ini, or ty.toml files silently disable root rules.",
        fix="Remove it or seek owner approval for its exact path in allowed_tool_configs.",
        grandfatherable=False,
    ),
    "no-embedded-git-repo": RuleDoc(
        rule="no-embedded-git-repo",
        summary="Embedded git repository metadata detected inside the workspace.",
        why="Nested bare or regular git directories can alter git behavior or hide files.",
        fix="Remove embedded git directories from the repository tree.",
        grandfatherable=False,
    ),
    "tracked-gitignored-file": RuleDoc(
        rule="tracked-gitignored-file",
        summary="Git-tracked file is matched by .gitignore.",
        why="Linters that honor .gitignore can silently skip tracked source or config files.",
        fix="Unignore the tracked file in .gitignore or untrack generated artifacts.",
        grandfatherable=False,
    ),
    "protected-config-modified": RuleDoc(
        rule="protected-config-modified",
        summary="Protected rubric, lockfile, or workflow path was modified.",
        why="Prevent agents from weakening guardrails, workflows, or tool configs in PRs.",
        fix="Revert edits or use --allow-config-changes after owner review of head policy.",
        grandfatherable=False,
    ),
    "engine-version-mismatch": RuleDoc(
        rule="engine-version-mismatch",
        summary="Active slop-guard version does not satisfy `required_version`.",
        why="Prevents silent downgrade of the enforcement engine.",
        fix="Run a slop-guard version matching the policy's `required_version` specifier.",
        grandfatherable=False,
    ),
    "no-hash-comments": RuleDoc(
        rule="no-hash-comments",
        summary="A `#` comment detected in source code.",
        why="Agents use inline comments as permission slips and `# noqa`/`# type: ignore` escapes.",
        fix="Remove comments even in shims. Express intent with names, types or docstrings.",
    ),
    "no-bare-string-comment": RuleDoc(
        rule="no-bare-string-comment",
        summary="Bare non-docstring string statement detected.",
        why="Stray string literals bypass `#`-comment bans without adding runtime value.",
        fix="Remove the bare string literal or express intent via types and naming.",
    ),
    "no-junk-drawer-module": RuleDoc(
        rule="no-junk-drawer-module",
        summary="Grab-bag module or package name (`utils`, `helpers`, `common`, `misc`).",
        why="Junk-drawer modules let agents evade file caps while destroying domain cohesion.",
        fix="Extract cohesive modules named after their actual responsibility.",
    ),
    "max-file-loc": RuleDoc(
        rule="max-file-loc",
        summary="Source file exceeds line-count ceiling.",
        why="Monolith files bloat agent context and invite tangled responsibilities.",
        fix="Split cohesive collaborators into focused modules.",
    ),
    "max-test-file-loc": RuleDoc(
        rule="max-test-file-loc",
        summary="Test file exceeds line-count ceiling.",
        why="Oversized test files become slow to navigate and hard to maintain.",
        fix="Group tests by behavioral domain into separate test modules.",
    ),
    "max-function-loc": RuleDoc(
        rule="max-function-loc",
        summary="Function or method exceeds line-count ceiling.",
        why="Long functions mix orchestration with detail and resist targeted testing.",
        fix="Decompose the function into cohesive, named helper steps.",
    ),
    "max-nesting-depth": RuleDoc(
        rule="max-nesting-depth",
        summary="Function exceeds maximum control-flow nesting depth.",
        why="Deeply nested branches conceal edge cases and degrade readability.",
        fix="Use early returns, guard clauses, or extracted helpers.",
    ),
    "max-class-methods": RuleDoc(
        rule="max-class-methods",
        summary="Class exceeds maximum public method count.",
        why="God classes accumulate unrelated concerns behind one facade.",
        fix="Extract focused collaborator classes or module-level functions.",
    ),
    "no-duplicate-blocks": RuleDoc(
        rule="no-duplicate-blocks",
        summary="Duplicated code block detected across source modules.",
        why="Copy-paste splitting circumvents size caps and creates diverging bug fixes.",
        fix="Extract the shared logic into one cohesive collaborator.",
    ),
    "no-any-outside-shims": RuleDoc(
        rule="no-any-outside-shims",
        summary="`typing.Any` used outside canonical shim quarantine.",
        why="`Any` silently disables static type checking across call graphs.",
        fix="Use concrete types, Protocols, TypeVars, or `object`, or quarantine in shims.",
    ),
    "no-cast-outside-shims": RuleDoc(
        rule="no-cast-outside-shims",
        summary="`typing.cast` used outside canonical shim quarantine.",
        why="Unchecked casts silence type errors without runtime validation.",
        fix="Narrow types with `isinstance`, TypeGuard/TypeIs, or Pydantic validation.",
    ),
    "no-object-setattr-outside-shims": RuleDoc(
        rule="no-object-setattr-outside-shims",
        summary="`object.__setattr__` used outside canonical shim quarantine.",
        why="Bypassing immutability breaks frozen domain invariants.",
        fix="Return a new immutable copy (`model_copy` / `dataclasses.replace`) instead.",
    ),
    "no-dunder-dict-outside-shims": RuleDoc(
        rule="no-dunder-dict-outside-shims",
        summary="Direct `.__dict__` access used outside canonical shim quarantine.",
        why="Direct attribute-dict mutation bypasses frozen models and type safety.",
        fix="Use explicit public attributes or immutable model updates.",
    ),
    "no-model-construct-outside-shims": RuleDoc(
        rule="no-model-construct-outside-shims",
        summary="Pydantic `model_construct()` used outside canonical shim quarantine.",
        why="`model_construct()` skips all boundary validation and invariants.",
        fix="Construct models normally or validate via `model_validate`.",
    ),
    "no-import-patch-outside-shims": RuleDoc(
        rule="no-import-patch-outside-shims",
        summary="Monkey-patching an imported object outside canonical shim quarantine.",
        why="Global runtime patching creates invisible coupling and spooky action at a distance.",
        fix="Inject collaborators cleanly or isolate upstream patches inside shims.",
    ),
    "no-dynamic-import": RuleDoc(
        rule="no-dynamic-import",
        summary="Dynamic import outside configured bootstrap or shim code.",
        why="Dynamic imports silently bypass static layer boundary checkers like Tach.",
        fix="Use static imports or move dynamic plugin loading into configured bootstrap paths.",
    ),
    "domain-purity": RuleDoc(
        rule="domain-purity",
        summary="Domain module imported a module outside the pure allowlist.",
        why="I/O and framework imports inside domain logic make invariants untestable.",
        fix="Depend on pure stdlib/domain types and invert I/O behind Protocol ports.",
    ),
    "no-lazy-registration-import": RuleDoc(
        rule="no-lazy-registration-import",
        summary="Registration module imported with PEP 810 `lazy`.",
        why="Deferring model or route imports breaks metadata registration (e.g. Alembic).",
        fix="Import registration modules eagerly at startup.",
    ),
    "no-test-detection-in-src": RuleDoc(
        rule="no-test-detection-in-src",
        summary="Production code references `pytest` or `PYTEST_CURRENT_TEST`.",
        why="Environment-detecting production code lets tests pass without exercising real logic.",
        fix="Inject test doubles through constructors or settings instead.",
    ),
    "shims-must-be-quarantined": RuleDoc(
        rule="shims-must-be-quarantined",
        summary="Shim marker or `_shims/` directory found outside canonical shim paths.",
        why="Unquarantined shims spread hacks into core code and bypass CODEOWNERS review.",
        fix="Move the workaround into a configured canonical shim directory.",
    ),
    "shim-init-exports-only": RuleDoc(
        rule="shim-init-exports-only",
        summary="Shim initializer or stub contains logic.",
        why="Every shim must live in its own tagged module with an explicit retirement trigger.",
        fix="Use only imports and unannotated literal `__all__` assignments.",
    ),
    "shim-missing-tag": RuleDoc(
        rule="shim-missing-tag",
        summary="Shim module docstring lacks `SHIM(<package>): <reason>`.",
        why="Untagged shims cannot be audited or traced back to an upstream limitation.",
        fix="Document `SHIM(<package>): <concrete limitation>` in the module docstring.",
    ),
    "shim-invalid-reason": RuleDoc(
        rule="shim-invalid-reason",
        summary="Shim reason is a placeholder (`TBD`, `later`, `???`, etc.).",
        why="Placeholder excuses prevent human reviewers from verifying necessity.",
        fix="Describe the concrete upstream bug or missing feature.",
    ),
    "shim-missing-remove-when": RuleDoc(
        rule="shim-missing-remove-when",
        summary="Shim lacks a machine-verifiable `Remove when:` condition.",
        why="Unverifiable prose shims live forever.",
        fix="Specify `Remove when: <pkg> >= <version>` or `Remove when: review-by: YYYY-MM-DD`.",
    ),
    "shim-invalid-threshold": RuleDoc(
        "shim-invalid-threshold",
        "Shim retirement version cannot be verified.",
        "An invalid version could defer retirement forever.",
        "Use a valid PEP 440 version or a dated review.",
        grandfatherable=False,
    ),
    "shim-unknown-package": RuleDoc(
        rule="shim-unknown-package",
        summary="Shim references a package not found in `uv.lock`.",
        why="Typos in package names disable automated retirement checks.",
        fix="Restore the package in the project uv.lock. Without a lock use review-by.",
        grandfatherable=False,
    ),
    "shim-retirement-due": RuleDoc(
        rule="shim-retirement-due",
        summary="Shim reached its lockfile version threshold or review deadline.",
        why="Once the upstream fix lands, dead shims must be deleted rather than left to rot.",
        fix="Verify upstream behavior and delete the shim, or renew the expiry with evidence.",
        grandfatherable=False,
    ),
    "shim-budget-exceeded": RuleDoc(
        rule="shim-budget-exceeded",
        summary="Number of shim modules exceeds configured budget.",
        why="Unbounded shims turn the quarantine into a second codebase.",
        fix="Retire an existing shim before adding another.",
    ),
    "no-cross-test-import": RuleDoc(
        rule="no-cross-test-import",
        summary="Test module imports another `test_*` module.",
        why="Cross-test imports couple test execution order and hide shared fixture bugs.",
        fix="Move shared helpers into `conftest.py` or a dedicated non-`test_` support module.",
    ),
    "no-unapproved-test-skip": RuleDoc(
        rule="no-unapproved-test-skip",
        summary="Unapproved pytest or unittest skip or expected failure found in tests.",
        why="Agents can silence failing tests by skipping them instead of fixing the bug.",
        fix="Fix the underlying failure or record a dated waiver in `waivers.toml`.",
    ),
    "no-test-collection-tampering": RuleDoc(
        rule="no-test-collection-tampering",
        summary="Test collection or execution controls detected in tests or conftest.py.",
        why="Collection hooks can silently drop failing tests from CI runs.",
        fix="Remove test-hiding hooks and empty parameter sets and run the full suite.",
    ),
    "no-source-scraping-tests": RuleDoc(
        rule="no-source-scraping-tests",
        summary="Behavioral test reads or inspects production source text.",
        why="Source-scraping tests assert syntax rather than runtime behavior.",
        fix="Run the script or call public APIs and check outputs or fixture data.",
    ),
    "waiver-expired": RuleDoc(
        rule="waiver-expired",
        summary="An entry in `waivers.toml` has passed its expiry date.",
        why="Temporary waivers must expire so debt cannot become permanent.",
        fix="Fix the waived violation and delete the expired entry from `waivers.toml`.",
        grandfatherable=False,
    ),
    "junit-malformed-xml": RuleDoc(
        rule="junit-malformed-xml",
        summary="JUnit XML file is missing, malformed, or contains DOCTYPE/ENTITY.",
        why="Malformed or entity-bearing XML cannot be trusted for test-count verification.",
        fix="Generate clean JUnit XML directly from pytest (`--junitxml`).",
        grandfatherable=False,
    ),
    "junit-inconsistent-counts": RuleDoc(
        rule="junit-inconsistent-counts",
        summary="JUnit XML header counts disagree with actual `<testcase>` children or duplicates.",
        why="Header-only counts or duplicate testcase names can forge test execution metrics.",
        fix="Emit unmodified JUnit XML with unique testcase identities and matching counts.",
        grandfatherable=False,
    ),
    "junit-test-count-drop": RuleDoc(
        rule="junit-test-count-drop",
        summary="Executed JUnit testcase count dropped below `--min-tests` floor.",
        why="Prevents agents from deleting tests to achieve a green CI run.",
        fix="Restore missing tests or update the floor intentionally after human review.",
        grandfatherable=False,
    ),
    "junit-skipped-tests": RuleDoc(
        rule="junit-skipped-tests",
        summary="JUnit XML reported skipped, disabled, or ignored test cases.",
        why="Skipped tests mask regressions under a green test exit code.",
        fix="Fix and run all tests; zero skips are allowed in gated runs.",
        grandfatherable=False,
    ),
    "junit-test-failures": RuleDoc(
        rule="junit-test-failures",
        summary="JUnit XML reported test failures, errors, or flaky/rerun failures.",
        why="Failing or erroring test cases must block merge.",
        fix="Fix the failing tests before merging.",
        grandfatherable=False,
    ),
}

for _rule, _summary, _fix in (
    ("mutmut-zero-mutants", "No mutants reported.", "Check source_paths and run mutmut again."),
    ("mutmut-no-tests", "Untested mutants.", "Cover untested code and rerun mutmut."),
    ("mutmut-timeout", "Mutants timed out.", "Investigate hangs before rerunning."),
    (
        "mutmut-other",
        "Unknown, duplicate or incomplete mutation results.",
        "Rerun mutmut and use unedited results --all true output.",
    ),
    (
        "mutmut-score-below-threshold",
        "Killed fraction below --mutmut-min-score.",
        "Add assertions for surviving mutants and review equivalent mutants.",
    ),
):
    RULE_CATALOG[_rule] = RuleDoc(
        _rule,
        _summary,
        "The score must account for every mutant exactly once.",
        _fix,
        grandfatherable=False,
    )
