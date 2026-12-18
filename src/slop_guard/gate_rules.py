"""Descriptions for optional gate findings."""

MUTATION_RULES = (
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
)

GATE_RULES = (
    (
        "conformance-gate-failed",
        "Model conformance evidence is incomplete, stale or inconsistent.",
        "Covered code, model steps, generated sequences and negative fixtures must agree.",
        "Reconcile the protected manifest and rerun the conformance harness.",
    ),
    (
        "junit-malformed-xml",
        "JUnit XML file is missing, malformed, or contains DOCTYPE/ENTITY.",
        "Malformed or entity-bearing XML cannot be trusted for test-count verification.",
        "Generate clean JUnit XML directly from pytest (`--junitxml`).",
    ),
    (
        "junit-inconsistent-counts",
        "JUnit header counts disagree with the `<testcase>` children, or names repeat.",
        "Header-only counts or duplicate testcase names can forge test execution metrics.",
        "Emit unmodified JUnit XML with unique testcase identities and matching counts.",
    ),
    (
        "junit-test-count-drop",
        "Executed JUnit testcase count dropped below `--min-tests` floor.",
        "Prevents agents from deleting tests to achieve a green CI run.",
        "Restore missing tests or update the floor intentionally after human review.",
    ),
    (
        "junit-skipped-tests",
        "JUnit XML reported skipped, disabled, or ignored test cases.",
        "Skipped tests mask regressions under a green test exit code.",
        "Fix and run all tests; zero skips are allowed in gated runs.",
    ),
    (
        "junit-test-failures",
        "JUnit XML reported test failures, errors, or flaky/rerun failures.",
        "Failing or erroring test cases must block merge.",
        "Fix the failing tests before merging.",
    ),
    *(
        (rule, summary, "The score must account for every mutant exactly once.", fix)
        for rule, summary, fix in MUTATION_RULES
    ),
)
