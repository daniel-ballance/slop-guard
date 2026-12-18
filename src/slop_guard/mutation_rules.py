"""Descriptions for mutation gate findings."""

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
