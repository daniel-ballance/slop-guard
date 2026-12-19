# High-Trust Agentic Engineering — Python 3.15 Implementation Spec

Concrete implementation spec for [CONCEPT.md](./CONCEPT.md) targeting **Python 3.15 (standard GIL)**, **self-hosted**, built around the **Astral + Pydantic + FastAPI/Textual + Rust-tooling** ecosystem, with core Web API / HTML / CLI / formal / live-verification paths empirically verified in [reference/](./reference/).

See the [change verification contract](./VERIFICATION.md) and [reference area policy](./reference/pyproject.toml) for the mapping from a Git diff to required tests, coverage, live checks and deeper verification.

## Capability Status Matrix (Honesty Boundary)

| Capability | Status | Where Verified |
| :--- | :--- | :--- |
| **Standalone `slop-guard` CLI & Differential Ratchet** (`init`, `check --base`, `approve --base`, `explain`, `doctor`, JUnit + mutmut gates, isolated `uvx` execution, Python 3.12+) | **Implemented & verified live** | [src/slop_guard/](./src/slop_guard/) + regression tests in [tests/](./tests/) + [action.yml](./action.yml) + [slop-guard-adopt](./skills/slop-guard-adopt/SKILL.md) |
| **Core Python 3.15 stack** (`uv`, `uv_build`, `ruff ALL`, `ty`, `tach` `root_module = "forbid"`, `ast-grep`, `rumdl`, `vulture`) | **Implemented & verified live** | [reference/](./reference/) Tier 1 / Tier 2 |
| **Structural guardrails** (comment ban, shadow-config ban, domain allowlist, canonical `_shims/` + `packaging.version` + budget, anti-monolith, anti-gaming) | **Implemented & verified live** | Consumed via isolated `uvx slop-guard` in [reference/](./reference/) (zero duplicated scripts) |
| **Web API + HTML + SQLAlchemy 2.1 CAS + Alembic** (optimistic concurrency, `lazy="raise"`, FK/WAL pragmas, query budgets, `/health` DB readiness) | **Implemented & verified live** | [reference/src/refsvc/](./reference/src/refsvc/) + integration & live suites |
| **Telemetry & PII/secret scrubbing** (non-blocking `BatchSpanProcessor`, `transform_string`, positive-control canary, decoded OTLP protobuf spans) | **Implemented & verified live** | [telemetry/setup.py](./reference/src/refsvc/telemetry/setup.py) + `--live` |
| **Live Verification Harness** (locked `--require-hashes` wheel install, Alembic, Uvicorn, CAS race + restart, OTLP decode, Tachyon PID attach, Playwright + CDP desktop/mobile, `tmux` PTY Ctrl-C) | **Implemented & verified live** | [scripts/verify_live.py](./reference/scripts/verify_live.py) |
| **Opt-in Formal Verification** (2-actor CAS TLA+ via SHA-256-pinned TLC, SQL trace conformance, Z3 universal proofs + Python correspondence, Hypothesis CrossHair, `manifest.json` drift gate) | **Implemented & verified live** | [reference/verification/](./reference/verification/) (`--formal`) |
| **Ratcheted Mutation Gate** (`mutmut` 3 `forkserver`, counting `no_tests`/`timeout`/`other` in denominator via `slop-guard`) | **Implemented & verified live** | [scripts/check.py](./reference/scripts/check.py) (`--tier 3`) |
| **CI Workflow, Container Smoke & Supply Chain** (trusted isolated static job via `action.yml` + coherent project job, `cz check`, `pip-audit`, `hadolint`, container smoke) | **Authored in workflow (CI-only)** | [action.yml](./action.yml) + [ci.yml](./reference/.github/workflows/ci.yml) + [Dockerfile](./reference/Dockerfile) |
| **Archetype Overlays** (Textual TUI, FastMCP / Pydantic AI, Postgres `testcontainers`, `squawk`, `Schemathesis`, `pytest-benchmark`, `memray`, `axe-core`, Lean 4) | **Proposed overlay (not in `reference/`)** | Documented below; add per project archetype |

## Deploying `slop-guard` in Real Projects (Greenfield & Brownfield)

Do **not** install `slop-guard` inside the guarded repository's `pyproject.toml`/`uv.lock` (`uv add --dev`). Keeping the guard outside the project's dependency graph prevents agents from downgrading/repointing it in PRs and eliminates dependency co-resolution conflicts (`playwright`, `opentelemetry-proto`, `mutmut`, Python 3.12 vs. 3.15).

```bash
uvx --python 3.12 slop-guard doctor                                          # Inspect layout & tools
uvx --python 3.12 slop-guard init --dry-run --github                         # Preview non-destructive setup
uvx --python 3.12 slop-guard init --github                                   # Add Python policy and CI caller
uvx --python 3.12 slop-guard check --base origin/main                      # Differential ratchet
uvx --python 3.12 slop-guard approve --base origin/main                    # Owner-recorded approval
uvx --python 3.12 slop-guard explain no-shadow-tool-config                   # Prescriptive rule docs
```

* **Zero baseline-file churn:** `--base origin/main` compares merge-base vs. head under the exact same engine version and selected policy. Legacy files may shrink, never grow; new violations fail anywhere; fixes erase their allowance automatically on merge; parse errors, shadow configs, expired shims, and expired `waivers.toml` entries are never grandfathered.
* **Two-job CI integrity:** Run [action.yml](./action.yml) in a trusted static job (base policy, no PR dependency installation) alongside a separate project execution job running the PR's coherent `pyproject.toml` + `uv.lock`.
* **Thin opt-in skill:** [skills/slop-guard-adopt/SKILL.md](./skills/slop-guard-adopt/SKILL.md) guides agents through progressive brownfield onboarding without duplicating guardrail logic in prose.

### Mixed repositories and first adoption

Run from the repository root with an isolated engine pinned to a reviewed commit. Choose an interpreter that can parse the target Python grammar. The engine supports Python 3.12+, while the reference service uses Python 3.15 syntax. A directory argument scopes policy, source discovery, and the Git baseline to that directory; for `check` and `approve`, the checked-root argument may be a symbolic link anywhere (inside or outside the repository) as long as it resolves to a directory inside a repository without escaping a repository (existing protections against escaping paths stay, and `doctor`/`init` keep rejecting in-repo symlinks). The checked root is resolved to its real path before deriving the repository root, prefix, and `../` paths. Report filenames are relative to the caller's working directory.

`doctor` lists discovered projects, source and test roots, and missing configured directories. Discovery considers uv workspace manifests, root packages, nested projects with a sibling `src/`, standalone nested Python `scripts/` directories and `tests/` directories. Only directories containing Python modules or stubs qualify as inferred roots. A flat uv workspace member containing only tests contributes no source root. A member's top-level `conftest.py` is checked as test code. Top-level `scripts/` stays out of source discovery. Set explicit paths for unconventional layouts. A missing or empty source root blocks the scan. Removing all Python files from a test root present in the base policy tree also blocks the scan.

`init` appends a missing `[python]` table to an existing `slop-guard.toml`, preserving a sibling `[ts]` table. With no root Python manifest it creates `slop-guard.toml`. With just a root `pyproject.toml`, it appends `[tool.slop-guard]`. When collection controls already exist, `init` writes their exact names together with the defaults in a sorted `allowed_pytest_hooks` list and displays it for owner review. Approving that list permits those forms throughout the repository. Existing Python policy is left intact. If both tables exist, `[python]` takes precedence. Inspect generated files, including any inferred roles, manifest allowlist and the pinned action version, before committing. The workflow takes the highest numeric Python 3 minor in root and nested project `.python-version` files, with a minimum of 3.12. Override it with `--github --python-version 3.15`. Generated allowlists include existing default tools, detected project manifests for review, `slop-guard.toml` and `waivers.toml`. Existing workflows and CODEOWNERS files are preserved. If the repository uses `CODEOWNERS` or `docs/CODEOWNERS`, the initializer suggests a snippet for that file.

```toml
[python]
source_roots = ["scripts/pareto/src", ".pi/skills/pareto/scripts"]
test_roots = ["scripts/pareto/tests", "global/tests"]
domain_paths = ["scripts/pareto/src/pareto/boundaries.py"]
allowed_tool_configs = ["slop-guard.toml", "waivers.toml", "scripts/pareto/pyproject.toml"]
```

* `allowed_tool_configs` replaces the defaults. List each approved file by exact repository-relative path, including the root policy itself. Without an explicit list the default admits conventional root files and manifests present in declared uv workspace members. Discovering another project grants no permission to override tools. Review its entire manifest, including Ruff, ty, pytest and build settings, as part of policy adoption. The guard does not merge or compare those tools' rules. A new subdirectory manifest still blocks even under an approved project.
* Use repository-relative paths. The engine normalizes separators and dot components and rejects absolute paths, parent traversal, embedded NUL bytes, and values resolving to the repository root. A single file in `domain_paths` grants no permission to import its siblings.
* Source exclusions do not suppress trust checks. The engine checks excluded directories for embedded repositories, directory symlinks, shadow configs (including `.ignore` and `.rgignore`) and pytest hooks. The trust walk and protected diff always include tracked paths and walk their parent directories. An untracked `.gitignore` in any such directory is protected. A directory with no tracked descendants is skipped together with its own `.gitignore` when a trusted tree rule ignores it, its own `.gitignore` ignores the directory itself, or its name is `.venv`, `venv`, `node_modules`, `.tox`, `.nox`, `mutants`, `__pycache__`, `.mypy_cache`, `.pytest_cache` or `.ruff_cache`. Outside Git only the cache names apply. The trusted tree is B for unapproved comparisons and the worktree for plain checks and approved changes. Personal exclusions in `.git/info/exclude` and global Git configuration cannot suppress the walk or cause `tracked-gitignored-file`. Repository `.gitignore` files need no tool configuration allowlist entry.
* A plain `check` scans the full working tree under its local policy. `--protect-configs` requires `--base`. `--allow-config-changes` was removed in 0.3.0; passing it is a usage error (exit 2) instructing an owner to record approval with `slop-guard approve --base <ref>`. With `--base B`, pin B to an immutable SHA supplied by trusted automation. The engine reads policy, waivers, root discovery, role paths, allowlists, approved manifests and lock locations from B. It compares structural debt at the merge base and head under that one policy. A head-only exemption cannot authorize itself.
* A change from B to the checked tree in `slop-guard.toml` or `waivers.toml` whose Git entry (`<mode>:<id>`) differs—including additions, deletions, and mode-only changes—or a change in the root `[tool.slop-guard]` table of `pyproject.toml` whose Git entry differs, blocks (checkout-only line-ending or repository clean-filter normalization with an unchanged Git entry does not). For first adoption, an owner reviews the new policy, runs `slop-guard approve --base <ref>` at a terminal, and commits `slop-guard.approval`. Existing debt is measured under the new policy.
* `--protect-configs` extends protection to tool configurations, approved nested manifests, ignore files, `conftest.py`, `.python-version`, `uv.lock` and `protected_paths` (including `scripts/check.sh`, `scripts/check.py` and `.github` by default). Every `git diff` used for path selection passes `--no-relative`, `--ignore-submodules=none`, and `-O/dev/null`, so repository presentation settings such as `diff.relative=true`, `.gitmodules` `ignore = all`, or a configured `diff.orderFile` (present or missing) cannot change or stop path selection or hide submodule revisions from **N** or **W**; unresolved index paths are also considered when protected.
* Owner approval is stored in `slop-guard.approval` at the checked root (only that root file is read). The file is read as bytes, rejects a leading UTF-8 byte order mark (`EF BB BF`), and is decoded as UTF-8 without newline translation before TOML parsing (so bare carriage returns and parser-exhausting nesting/`RecursionError` are malformed). Only the top-level tables `[python]` and `[ts]` are permitted; any other top-level key or table makes the file malformed. A table is well formed only if it has exactly `digest` (`"sha256:"` + 64 lowercase hex digits) and `paths` (an array of strings in strictly ascending UTF-8 byte order with no duplicates and no ASCII control characters). When checking a subdirectory, protected files above the checked root (such as repository `.github/` or a root `uv.lock`) are named relative to the checked root with `../` segments (e.g. `../.github/workflows/ci.yml`) in findings, `config_changes_allowed`, record `paths`, and the manifest; files inside the checked root keep plain relative paths. The digest hashes the UTF-8 manifest `<path>\t<base entry>\t<head entry>\n` over every row of the full protected diff **W** (computed as if `--protect-configs` were set, with head policy consulted and unapproved file visibility preserved so working-tree `.gitignore` edits cannot hide untracked protected paths from **W**, plus inferred root rows below), sorted by UTF-8 bytes.
* Each file side of a manifest row is `<mode>:<id>` (canonical Git mode `100644`, `100755`, `120000`, or `160000` plus object id) or `-`. `<base entry>` comes from `git ls-tree` at exact path P in B (`100644`/`100755`/`120000` blob or `160000` commit; `-` when absent or a tree). `<head entry>` is determined for repository-relative path P by: (1) if any proper ancestor directory of P is a symbolic link in the working tree or a submodule entry (`160000`) in the index, the head entry is `-` (for entry computation, nothing inside a submodule checkout or behind a linked directory is read or hashed; indexed submodule directories are excluded from root inference only when working out **W** below—plain checks and ordinary scans cover the same files as before, and an independent trust scan still flags embedded `.git` metadata if a submodule checkout is populated); (2) otherwise inspect P in the working tree without following links—a symbolic link gives `120000:<blob id of raw OS link bytes from os.readlink without normalization>`, and a regular file gives `<mode>:<git hash-object -- P>` without consulting the index except when repository-local `core.fileMode` is `false`, in which case only the executable bit is taken from a regular-file (`100644`/`100755`) stage-0 index entry (otherwise `100644`, including when absent or when the index holds a symlink/submodule); when `core.fileMode` is not `false`, `<mode>` is `100755` if the owner-executable bit is set and `100644` otherwise; (3) otherwise (P is absent, a directory, or another file type), consult the index at exact P—if the index holds unresolved (unmerged) stages of any mode at P, stop with an operational error naming P; otherwise, if the index has a stage-0 `160000` entry at exact P, the head entry is `160000:<commit id>`, else `-`. An unresolved index entry (stage other than 0) is an operational error only when the index is actually needed for that path: an unresolved entry of any mode at P when P is absent from the working tree or is a directory (or other non-file, non-symlink type), a submodule ancestor needed for **N** or **W**, or a regular file in **N** or **W** when repository-local `core.fileMode` is `false`. Because regular files under normal `core.fileMode` and symbolic links are read directly from the working tree without consulting the index, an unresolved index entry at such a path is not an error; unresolved entries at unrelated paths do not stop `check`. A candidate path counts as a protected change (in **N** or **W**) only when its base and head entries differ, so mode-only changes and file-vs-symlink replacements with identical bytes are protected changes while checkout line-ending conversions and repository-local clean filters (`.gitattributes` and repository-local Git config) with identical entries do not create spurious diffs.
* Considering only the root kinds (`source_roots`, `test_roots`) the head policy leaves to inference, every directory that is a root of a considered kind in the base configuration or in the approved configuration has **base kinds** and **head kinds**, each one of `-` (no considered kind), `source`, `test`, or `source+test`, compared kind by kind before combining. A root row (`<root>/\t<base kinds>\t<head kinds>\n`) exists in **W** whenever base kinds and head kinds differ—so a directory that is already a test root and also gains the source kind produces a `changed root` row (`test` -> `source+test`), and a newly approved test root that later gains the source kind changes from `test` to `source+test` and stops matching the old record. Root rows sort with file rows in **W**, appear as `<root>/` in the record's `paths`, `config_changes_allowed`, and stderr approval disclosure, never add to **N**, and are omitted from the printed `git diff` review command. **W** may consist of root rows alone. When working out **W**, the head's roots are inferred from visible working-tree files—tracked files that are present plus untracked files not ignored by repository `.gitignore`, excluding indexed submodule entries (`160000`) and paths behind symlinked directories—in the same way the base's roots are inferred from the base tree, so an approved commit produces the same **W** in a fresh clone. An empty directory or one holding only ignored or excluded files is not a root for **W**, does not count as still existing for retaining a base-inferred source root under approval, and produces no row; a base-inferred source root whose directory remains on disk with no visible non-excluded file is a `removed root` (while implicit `test_roots` retains baseline test roots for both **W** and the scan, so emptying a baseline test root still triggers `missing-test-tree` unless `test_roots` is changed in policy). Excluding submodule directories and limiting layout discovery to visible files governs **W** (and base-inferred source-root retention under approval) only; plain `check` and the scan performed by approved or unapproved `check --base` keep the same disk layout and file coverage as before. Explicitly configured roots add no rows. On first adoption with inferred roots (base has no Python policy, head adds one), the base has no roots so every inferred root is a new root; when neither base nor head has a Python policy, base roots are inferred from the base tree so a repository with no tracked changes or untracked files outside repository `.gitignore` against the base (even with ignored files, empty directories, or populated submodule checkouts on disk) has an empty **W** and `approve` prints `No protected changes to approve.`. `inferred_roots_added` continues to report newly inferred source roots when both policies infer sources.
* If any path in **N** contains an ASCII control character (U+0000 to U+001F, or U+007F), `check --base` exits 2 naming the path; a control character in a path or root that appears only in **W** causes `check --base` to treat the record as not matching (while `approve` exits 2 for any control character in **W**). Other characters (spaces, quotes, backslashes, non-ASCII) are allowed and written with JSON string escaping. Only `slop-guard.approval` directly in the checked root is exempt from protection, excluded from **W** and the digest, and never reported as a shadow tool configuration; changing or deleting it is always allowed, while a file of that name elsewhere (such as `.github/slop-guard.approval` or `../slop-guard.approval`) is an ordinary file.
* `slop-guard approve [path] --base <ref>` computes **W**, prints `No protected changes to approve.` and exits 0 without touching the file when **W** is empty, otherwise lists each row in the same UTF-8 byte order used by the record: file rows as `added`, `modified`, or `deleted`, and root rows as `new root  <root>/ (<head kinds>)` when base kinds is `-`, `removed root  <root>/ (<base kinds>)` when head kinds is `-`, or `changed root  <root>/ (<base kinds> -> <head kinds>)` otherwise. When **W** contains file rows, it prints `Review with: git --literal-pathspecs -C <checked root> diff --no-relative --ignore-submodules=none <base> -- <paths…>` with shell-quoted arguments (file paths only, in UTF-8 order, with no per-path `:(literal)` prefix) followed by `Read any untracked files directly. Git diff omits them.`; when **W** has no file rows (roots only), both review lines are omitted. It requires both stdin and stdout to be an interactive terminal (exiting 2 otherwise, with no override), prompts for `approve`, and writes `[python]` atomically via a flushed sibling temporary file renamed over `slop-guard.approval` (leaving the prior file intact and removing the temporary file on any write failure). A newly created record gets permission bits `0644`; replacing an existing record preserves its permission bits, independent of umask or temporary-file creation mode. It refuses with exit 2 without touching the target if `slop-guard.approval` exists and is not a regular file (a symlink or directory) or if the file (including leading BOM or excessive nesting) or peer `[ts]` table is malformed. Any other reply prints `Not approved.`, writes nothing, and exits 1. Both `check --help` and `approve --help` explain the record and the interactive-terminal requirement.
* During `check --base B`, the engine computes unapproved protected findings **N** from B. If `slop-guard.approval` has a well-formed `[python]` table, it loads the head policy and computes **W** silently—nothing done while working out **W** writes to stdout or stderr, and `git check-ignore` diagnostics are discarded during that work (in every other Git invocation—including plain checks, unapproved base checks, and `init`—`git check-ignore` diagnostics reach stderr as before). Any failure between reading a well-formed table and comparing it with **W**—including an unparseable head policy or tool configuration, excessive parser nesting (`RecursionError`), embedded NUL bytes in policy values, an unreadable **W**-only file, or a control character only in **W**—is treated as the record not matching rather than exiting 2. A record matches only if **W** is non-empty, its `digest` and `paths` equal **W**'s, **and** every path of **N** is present in **W** with the same entry. When it matches, the run is approved whether or not **N** is empty: the engine suppresses **W**, applies head policy to both scans (using the ordinary disk layout for scan file coverage while retaining base-inferred source roots that still hold a visible non-excluded file in the working tree when neither policy sets explicit `source_roots`, reporting `inferred_roots_added` and binding removed and changed roots via **W** so deleting an inferred root or changing its kinds after approval stops the record matching and deleting a workspace member with its manifest can be approved in one record), discloses every row of **W** as `<path>` on stderr (`Approved by slop-guard.approval: ...`) and in `config_changes_allowed`, and sets `policy_source` to `head`. Otherwise the run is not approved: if **N** is empty, the base policy stays in effect and the record is ignored without any finding, with stdout, stderr, and exit code byte-identical to running without the record file (including when **W** fails or the record is stale or malformed with a BOM or excessive nesting); if **N** is non-empty, **N** blocks—when **W** could not be worked out, there is no extra finding on `slop-guard.approval` and stdout, stderr, and exit code are identical to running without the record file, while a malformed file/table or a completed comparison against a successfully computed **W** that did not match adds one blocking `protected-config-modified` finding on `slop-guard.approval` without printing the expected digest. Because the digest is bound to manifest entries and inferred root kinds rather than commit ids, rebasing onto an unchanged protected base, squashing, or editing unprotected files that do not alter the inferred roots or their kinds keeps a record valid, while any change that alters a protected entry (including mode changes or partial reverts) or changes an inferred root or its kinds (for example adding an unprotected file that creates an inferred root or adds a kind to an existing root) makes the record stop matching (checkout-only edits with identical Git entries do not; undoing a lone mode-only change against an unchanged base leaves no protected change so the base policy passes and the stale record is ignored). Base-tree comparisons and other independent checks remain in force under approval (for example, a test root retained by the approved policy must still contain tests if it contained non-excluded Python files at B, escaping symlinks still block, and shadow configs are checked against the selected policy). **The approval record is a visible, content-bound seatbelt that stops careless self-approval and leaves an auditable record in the diff, not a lock against deliberate forgery.**
* Blocking findings cannot be waived, disabled or grandfathered. They include test collection tampering, syntax errors, symlinks in scanned roots and tool files, embedded Git repositories, and tracked ignored files even under excluded directories. Each `[[waiver]]` needs exactly `rule`, `path`, `reason` (nonempty strings) and an ISO `expires` date. Waivers cover the named path and descendants until the start of that date in UTC. Shim `review-by` deadlines use the same boundary, and both engines agree on it. Waived findings do not count as resolved. `required_version` accepts a PEP 440 specifier or a bare minimum version.

The generated workflow pins the 0.3.0 action by commit SHA and passes no approval input. On a pull request it checks against the base SHA with `--protect-configs`. On a push to `main` it checks against the prior commit (guarding created pushes) without `--protect-configs`. A pull request carrying a matching committed `slop-guard.approval` satisfies protected-change checks on both pull-request and push checks with no CI special case (other independent checks still apply), and the CODEOWNERS snippet protects `/slop-guard.approval @maintainers`. A commit cannot name itself, so `ACTION_REF` names the last commit before the one that sets it; the two differ only in pinned references. Documentation that installs the CLI pins the later commit, whose `init` writes that action reference.

### Test runner integrity

Any Python executed during a test session can change what the session reports. The gates provide these guarantees in order.

1. Owner approval of the exact protected diff is the trust boundary for hooks and plugins. With `--protect-configs`, changes to `conftest.py` or pytest configuration block until approved.
2. The JUnit gate verifies that the named tests ran with no skips or failures as reported. A passing case can still have its assertions disabled at run time.
3. The mutation gate checks whether tests detect changed behavior, including when tests pass without checking anything.
4. The static rule `no-test-collection-tampering` is best-effort defence in depth. It detects the forms below early. Reflection and names constructed at run time are beyond its reach.

The rule blocks even pre-existing controls. Each diagnostic supplies the exact entry an owner may review in `allowed_pytest_hooks`. An explicit list replaces the defaults `pytest_addoption`, `pytest_report_header`, `pytest_assertrepr_compare`, `pytest_make_parametrize_id` and `pytest_terminal_summary`. Unknown forms and wildcard entries are configuration errors (exit 2).

* In `conftest.py` and local plugins named by literal `pytest_plugins` declarations or pytest `addopts` with `-p`, module and class bindings of `pytest_*` hooks and `load_tests` include definitions, assignments and imported hook names. Function locals, parameters, loop targets and ordinary module imports such as `import pytest_asyncio` are outside this check. Only `conftest.py` controls `collect_ignore` and `collect_ignore_glob`.
* Test modules also check module-level `pytest_plugins`, false or unproved `__test__` switches and statically empty parameter sets (`empty parametrization`). An ordinary test helper named `pytest_*` is permitted.
* In `conftest.py`, the rule detects star imports (`import.star`), calls to `builtins.exec`, `builtins.eval` and `builtins.compile`, and module writes via `builtins.setattr` and `object.__setattr__`. Namespace writes use the exact prefix `globals`, `locals`, `vars`, `module.__dict__` or `sys.modules` followed by `.write`, `.update`, `.setdefault` or `.ior` (for `|=`). Simple aliases are followed.
* Across these files, calls to `pluginmanager.register`, `pluginmanager.unregister`, `pluginmanager.set_blocked`, `pluginmanager.import_plugin` and individual `pluginmanager.consider_*` methods are checked. A parameter or attribute named `pluginmanager` in an allowed hook needs its own `pluginmanager` entry. Assignments through fixture `request` or the parameters `item`, `pyfuncitem` and `node` to `obj`, `runtest`, `_obj`, `function` or `_request` use the parameter and final attribute, for example `request.obj` for `request.node.obj`.

### Known limitations

* Empty parameter sets expressed as `range(0, 0)`, `list(())` or `iter([])` may escape static detection. JUnit still checks reported skips.
* A variable starred iterable in `Path(*PARTS)` may hide a read. A variable extension in `Path(__file__).with_suffix(EXT)` may cause a false positive even when `EXT` is `.json`.
* A Windows-style root workspace member written with a trailing backslash (`.\`) may fail validation on Linux. Use `.` or `./`.
* Attribute docstrings used by Sphinx or following PEP 257 may trigger `no-bare-string-comment`. Discovery can include `.github/workflows/scripts` as a source root. PEP 263 encoding cookies parse but still count as comments under `no-hash-comments`.
* The engine invokes Git without the user's global and system configuration (`GIT_CONFIG_NOSYSTEM=1`, `GIT_CONFIG_GLOBAL=/dev/null`). Clean filters or line-ending conversions configured only in global or system Git settings are not applied, so a checkout made under such settings can produce a different approval digest from the one recorded. Configure clean filters and line-ending attributes inside the repository (`.gitattributes` and repository-local Git config).
* Clean filters and line-ending settings configured in the repository are trusted. A filter configured only in a checkout's `.git/config` can therefore make the working-tree content of a policy file differ from the content that is hashed. That is deliberate local tampering, which the approval record does not defend against; a fresh checkout is unaffected.
* Sparse checkouts that leave protected files out of the working tree are not supported: when such a file is selected as changed against the base, it is missing from the working tree and hashes as deleted (`-`).
* An approval record approves a transition between contents, not a moment in time. If an approved change is later reverted without removing its record, making the same change again matches the old record.

### Independent test and mutation reports

Generate fresh reports in trusted automation outside the checkout. Use one `--junit` per report. Either supply one `--min-tests` for each in order, or omit all floors to require at least one execution in each. Repeating the same report, including through a hard link, is an error. Case identities must be unique across all suites within one report. Each report must reconcile named test cases with its own headers and have zero skips, errors and failures. A native `unittest` run emits no XML. Run it separately or use an XML runner. pytest counts successful `unittest.subTest` iterations in the header without writing cases for them. A header total above the named cases is accepted. Floors count named cases only. Multiple failure elements inside one named case count as separate failures. Both suite and case outcomes honor `status` and `result`. A header without cases, a lower total, or any skip, error or failure count that differs from the cases, blocks.

```bash
slop-guard check . --base "$base_sha" --protect-configs \
  --junit "$reports/pareto.xml" --min-tests 298 \
  --junit "$reports/global.xml" --min-tests 14 \
  --mutmut-results "$reports/mutmut.txt" --mutmut-min-score 0.538
```

Use one complete `mutmut results --all true` report, including survivors. The example floor reflects seven kills out of thirteen mutants in one small module. Ratchet it up as coverage improves. Missing reports, duplicate identifiers, malformed rows, unknown outcomes and thresholds supplied without their report cannot pass. The default mutation threshold is 0.80. Report validation cannot establish artifact provenance.

Exit codes are 0 for success, 1 for violations and 2 for usage, configuration or operational errors. With `--json`, check results include counts, findings, the merge-base `base_sha`, `policy_source` (`worktree`, `base` or `head`), `policy_sha` (B for base policy, otherwise null), `config_changes_allowed` (approved differing paths) and `inferred_roots_added` (new inferred source roots under approval). Both lists default to empty. A single JUnit summary uses `gates.junit`. Multiple summaries use `gates.junit_reports` keyed by report path. Text diagnostics for operational errors go to stderr.

---

## Core Baseline Decisions & Self-Hosted Definition

| Axis | Standard Choice | Rationale |
| :--- | :--- | :--- |
| **Runtime** | Python **3.15** pinned via `3.15+gil` (`.python-version`) | Native `frozendict`, `sentinel`, explicit `lazy import`, stdlib Tachyon profiler (`profiling.sampling`), UTF-8 default; `+gil` pins standard CPython explicitly |
| **Package / Build** | **`uv`** + **`uv_build`** + `exclude-newer = "7 days"` | Locked, reproducible installs (`uv sync --locked`), release cooldown against supply-chain attacks, wheel actually installs the package |
| **Lint & Format** | **`ruff`** (aggressive) + **`rumdl`** (Markdown) + **`hadolint`** (Docker) | Sub-second Rust checks pinned inside `uv.lock` (no unpinned `uvx` calls) |
| **Type Checking** | **`ty`** (Astral, explicit enumerated error rules) | Rust-native speed with native Pydantic v2 support; explicit rules avoid `--error all` false positives on SQLAlchemy/Textual |
| **Boundaries & Anti-Monolith** | **`tach`** (`check` + `check-external`) + **`scripts/guardrails.py`** + **`vulture`** | Enforces layer direction, composition root (`bootstrap/`), strict public interfaces, external deps, LOC/nesting/method caps, junk-drawer filename bans, clone detection, and dead code |
| **Custom Prescriptive Rules** | **`ast-grep-cli`** (`sgconfig.yml` + `rules/` + `rule-tests/`) + stdlib `ast`/`tokenize` | Project-specific AST rules with Markdown root-cause notes and snapshot-tested positive/negative fixtures; CPython 3.15 `ast` handles PEP 810 `lazy` imports natively |
| **Escape Hatch & Shims** | **Ara/Hypragent `_shims/` quarantine** + `SHIM(pkg):` + `Remove when:` | Zero `#` comments in `src/` (including `# noqa` / `# type: ignore`); unavoidable upstream workarounds live in `_shims/` with lockfile-checked retirement thresholds |
| **Data & Config** | **`pydantic` v2** + **`pydantic-settings`** + **`httpx2`** | Immutable boundary validation (`frozen=True, extra="forbid"`), JSON serialization, typed config, and maintained HTTP client |
| **Persistence** | **SQLAlchemy 2.1** (`sqlalchemy[asyncio]`, `Mapped[]`, `MappedAsDataclass`) + **`alembic`** | Clean strict typing with `ty`, checked ORM constructors, `lazy="raise"`, migrations kept outside `src/` |
| **Observability & Logging** | **Generic OpenTelemetry (`opentelemetry-api`/`sdk`)** + **`logfire-sdk`** (`send_to_logfire=False` + OTLP) | Vendor-neutral OTLP traces/metrics/logs to self-hosted collector, bridged stdlib `logging`, centralized secret scrubbing, `InMemorySpanExporter` + `capfire` tests |
| **Testing & Verification** | **`pytest`** family + **`Hypothesis`** + **`mutmut` 3** (ratcheted) + **`testcontainers`** + **`Playwright`/CDP** + **`tmux`** | Async-first, randomized, anti-gaming checks, deterministic perf proxies, live built-wheel verification (real browser via Playwright/CDP for web, `tmux` PTY for CLI/TUI, local OTLP + Tachyon); 3e/3f (`everystate`, `Lean`, `Z3`) are **opt-in, human-approved exceptions** |
| **Version Control** | **`prek`** (local `uv run --locked` hooks) + **`commitizen`** | Fast Rust hook runner with zero rev-pin drift; enforces Conventional Commits |
| **Containers** | Multi-stage **`uv` + Python 3.15** Dockerfile + isolated CI runners | Reproducible runtime images; never mount host Docker socket into untrusted agent sandboxes |

**What "self-hosted" means here:** No SaaS telemetry, benchmarking, or CI-hosting dependencies. Production OTLP exports to a self-hosted collector (Grafana Tempo/Loki/Mimir, Jaeger, ClickHouse, or self-hosted Logfire). Build-time package/image pulls can target internal mirrors (PyPI/OCI proxy) with `uv.lock` hashes and pinned base digests. If an Agentic archetype uses cross-family LLM-as-a-judge evals, provision at least two distinct self-hosted model families (or mark judge evals explicitly as external-API opt-in).

---

## Python 3.15 Language Features & Gotchas

* **`frozendict` (PEP 814):** Default immutable mapping in domain models and state tables. Verified live: Pydantic 2.14 validates and JSON-serializes `frozendict[StrictStr, StrictStr]` natively.
* **`sentinel` (PEP 661):** Use internally for unset/missing markers—**do not use native `sentinel` in Pydantic field annotations** (`int | MISSING` currently raises `PydanticSchemaGenerationError` in Pydantic 2.14; quarantine wire-level unset sentinels in `_shims/` until upstream supports PEP 661).
* **Explicit `lazy import` (PEP 810):** Use selectively on CLI entrypoints and heavy optional extras, verified via `python -X importtime` / `sys.modules` subprocess tests.
  * **Never lazy-import registration modules** (e.g., `db.models`, plugin/route registries): deferred model imports cause Alembic autogenerate to emit `drop_table`.
  * **Parser note:** `ast-grep` 0.51 pins `tree-sitter-python` 0.25.0, which lacks PEP 810 `lazy` grammar support. Enforce `lazy` import policies with CPython 3.15's native `ast.Import.is_lazy` / `ast.ImportFrom.is_lazy` (in `scripts/guardrails.py`) plus Ruff's `TID254`/`TID255`.
* **Tachyon (`profiling.sampling`, PEP 799):** Stdlib low-overhead sampling profiler (CPU, wall-clock, async tasks, GIL contention, flamegraphs, live PID attach) for Layer 3c optimization loops and Outer Loop profiling.
* **Typing PEPs (728, 747, 800) & UTF-8 Default (PEP 686):** `TypedDict` `extra_items`, `TypeForm`, `@disjoint_base`, and UTF-8 default text I/O everywhere.

---

## Layer 1: Architecture, Boundaries & Anti-Monolith Design

### Canonical Layout (`src/` + `bootstrap/` Composition Root)

```text
repo/
├── .python-version             # 3.15+gil
├── pyproject.toml              # uv, uv_build, ruff, ty, rumdl, pytest, mutmut, commitizen
├── uv.lock                     # Committed lockfile (source of truth for deps + shim retirement)
├── tach.toml                   # Internal layers, public interfaces, external dependency checks
├── sgconfig.yml                # ast-grep config pointing to rules/ and sibling rule-tests/
├── rules/                      # Project-specific ast-grep YAML rules (no Ruff duplicates)
├── rule-tests/                 # Positive/negative ast-grep test suites + snapshots
├── verification/               # Formal + live verification: feature_map.yaml, tla/, proofs/ (Z3), lean/, bend/, manifest.json, check_sync.py, run_tla.py
├── alembic.ini                 # Alembic config (path_separator = os, script_location = migrations)
├── migrations/                 # Alembic env.py + revisions (OUTSIDE src/ to respect comment ban)
├── .pre-commit-config.yaml     # prek running local `uv run --locked` hooks
├── .github/CODEOWNERS          # Protects rubric/policy/CI/guardrail/_shims/migrations paths
├── Dockerfile                  # Multi-stage uv + Python 3.15 image (linted by hadolint)
├── AGENTS.md                   # Thin Layer 4 entrypoint (< 60 lines)
├── scripts/
│   ├── guardrails.py           # Deterministic AST/tokenize/shim/anti-monolith/anti-gaming scanner
│   ├── verify_live.py          # Reusable live verification driver (real processes, tmux PTY, OTLP, Tachyon)
│   └── check.py                # Single terse check runner (--tier 1 | 2 | 3 | --live | --formal)
├── src/<pkg>/
│   ├── _shims/                 # Quarantined upstream workarounds (SHIM(pkg): + Remove when:)
│   ├── config/                 # pydantic-settings only (sole owner of os.environ)
│   ├── telemetry/              # Generic OTel + logfire-sdk (send_to_logfire=False) + logging bridge
│   ├── domain/                 # PURE business logic, frozen models (ZERO I/O, ZERO framework imports)
│   ├── db/                     # SQLAlchemy 2.1 MappedAsDataclass + lazy="raise" + repositories
│   ├── clients/                # Outbound httpx2 clients with explicit timeouts
│   ├── services/               # Use-case orchestration over Protocol ports (no concrete db/client imports)
│   ├── agents/                 # pydantic-ai agents & tools (if Agentic archetype)
│   ├── interfaces/             # Inbound delivery adapters: api/, mcp/, tui/, cli/
│   └── bootstrap/              # Single composition root wiring concrete dependencies & lifespan
└── tests/
    ├── test_guardrails.py      # Runs guardrails on real repo + proves deliberate violations fail
    ├── unit/                   # Fast pure domain, client MockTransport, OTel/capfire redaction tests
    ├── properties/             # Hypothesis @given + RuleBasedStateMachine suites
    ├── integration/            # FastAPI lifespan, real DB/testcontainers, query budgets, Alembic checks
    ├── snapshots/              # Textual SVG snapshots via syrupy (if TUI archetype)
    └── perf/                   # PEP 810 importtime budget + tracemalloc/memray allocation ceilings
```

### Enforcing Separation of Concerns & Preventing Monoliths

Monolith files and God classes are prevented structurally across four deterministic mechanisms—not prose wishes:

1. **Layered dependency graph + composition root (`tach.toml`):**
   * `domain/` depends on **nothing** (verified both internally by `tach check` and against external I/O packages in `scripts/guardrails.py`).
   * `services/` depends only on `domain/` and `telemetry/`, defining `Protocol` ports for repositories and clients.
   * `interfaces/` depends only on `domain/`, `services/`, and `telemetry/`—never `db/` or `clients/`.
   * Only **`bootstrap/`** wires concrete engines, repositories, clients, and routes together.
   * `[[interfaces]]` blocks restrict cross-module imports strictly to declared public symbols; `forbid_circular_dependencies = true` kills import hairballs immediately.
2. **Hard AST size & complexity caps (`scripts/guardrails.py` + `ruff`):**
   * **File LOC cap:** ≤ 350 LOC in `src/`, ≤ 600 LOC in `tests/` (use a shrinking ratchet JSON only if adopting on a legacy repo).
   * **Function LOC cap:** ≤ 60 LOC per function/method in `src/`.
   * **Max nesting depth:** ≤ 4 nested control-flow blocks (flat `elif` chains not penalized).
   * **Max public methods per class:** ≤ 12 (prevents service/router God facades).
   * **Ruff complexity & shape caps:** `C901` (`max-complexity = 10`), `PLR0911` (returns), `PLR0912` (branches), `PLR0913` (args), `PLR0915` (statements).
3. **Junk-drawer filename ban + clone & dead-code checks:**
   * Ban `utils.py`, `helpers.py`, `misc.py`, `common.py` so agents cannot evade file caps by dumping unrelated helpers into grab-bag files.
   * Token/line-window **duplication check** across `src/` catches copy-paste splitting.
   * **`vulture src --min-confidence 85 --ignore-names cls`** removes orphaned code after refactors.
4. **Deep immutability & strict boundary validation:**
   * `frozen=True` on Pydantic models is shallow—require immutable nested types (`tuple`, `frozenset`, `frozendict`).
   * On FastAPI JSON request models, use `StrictStr`/`StrictInt` on scalars + `strict=True` on leaf value objects (`OrderLine`) rather than blanket `strict=True` on container models (FastAPI passes decoded JSON `list`/`dict` into `model_validate`, which rejects `list` for `tuple` under model-level `strict=True`).

---

## Layer 2: Static Guardrails (Zero-Token Enforcement)

### 1. Astral Stack (`uv` + `ruff` + `ty`) — Verified Config

Key details proven live on CPython 3.15 + Ruff 0.17 + `ty` 1.3/1.4:

* **Keep `select = ["ALL"]`** in Ruff, but explicitly ignore:
  * Formatter conflicts (`COM812`, `ISC001`, `D203`, `D213`).
  * `CPY001` (conflicts with the `#`-comment ban).
  * `D100–D107` (mandating docstrings on every helper/test breeds docstring slop; keep `D2xx`–`D4xx` formatting checks for docstrings you *do* write).
  * `TC001–TC003` (Ruff 0.17 auto-rewrites annotation imports into `lazy from`, which should be an explicit architectural choice rather than an implicit autofix).
* **Scope `per-file-ignores`** narrowly to `tests/**/*.py` (`ANN`, `ARG001`, `INP001`, `PLR2004`, `S101`, `S105`, `S106`, `SLF001`), `scripts/**/*.py` (`INP001`, `S603`, `S607`, `T201`), and explicit CLI stdout adapters (`T201`). Exclude `migrations/` from Ruff and `ty`.
* **Ban legacy/wrong libraries via Ruff `TID`:** Ban `requests`, legacy `httpx` (first-party usage—use `httpx2`), and `unittest` (use `pytest`).
* **Enumerate `[tool.ty.rules]` explicitly** (never naive `ty check --error all`, which breaks on SQLAlchemy `mapped_column()`/`relationship()` and Textual `compose`):
  * Escalate `ambiguous-protocol-member`, `blanket-ignore-comment`, `deprecated`, `disjoint-cast`, `division-by-zero`, `ineffective-final`, `invalid-enum-member-annotation`, `possibly-missing-*`, `possibly-unresolved-reference`, `pydantic-discarded-extra-argument`, `redundant-cast`, `redundant-condition`, `redundant-final-classvar`, `subclass-of-dataclass-with-order`, `suspicious-type-is-narrowing`, `truthiness-test-of-*`, `unknown-rule-in-ignore-comment`, `unresolved-global`, `unsupported-base`, `unused-ignore-comment`, `unused-type-ignore-comment`, `useless-overload-body` (and `unused-coroutine` once `ty >= 1.4.0` clears the 7-day cooldown).
  * Use `[build-system]` (`uv_build`) and `[tool.uv] package = true, exclude-newer = "7 days"`.

### 2. Module Boundaries (`tach.toml`)

* Set **`root_module = "forbid"`** so agents cannot smuggle unclassified bridge modules (e.g. `src/<pkg>/glue.py`) around the layer graph, and ban dynamic imports (`importlib`, `__import__`) outside `bootstrap/`.
* Declare `[[interfaces]]` for **every** layer module (using `from = [...]`, not `from_modules`), and do **not** set `exact = true` (which errors whenever an allowed edge has zero current imports).
* Run both `tach check` and `tach check-external`. List dynamic/non-`src/` runtime dependencies (`aiosqlite`, `alembic`) in `[external] exclude`. Declare **`logfire-sdk`** directly in `[project.dependencies]` (not the `logfire` meta-package, whose module lives in `logfire-sdk`).

### 3. Strict Comment Ban, Shadow-Config Ban & Ara/Hypragent `_shims/` Quarantine

* **Zero `#` comments in `src/`** (both `.py` and `.pyi`), enforced by `tokenize.generate_tokens` in the engine. This bans excuse comments, `# noqa`, `# type: ignore`, and `#!` shebangs (use `[project.scripts]` entrypoints instead).
* **Shadow-config allowlist:** Reject any stray tool configuration file (`ruff.toml`, `pytest.ini`, `pytest.toml`, `.pytest.toml`, `ty.toml`, `uv.toml`, `.rumdl.toml`, `setup.cfg`, `tox.ini`, nested `pyproject.toml`) outside the exact approved paths so agents cannot silently override lint/test settings in subdirectories.
* **Domain import allowlist:** Apply the same check to absolute imports and resolved relative imports. Enforce pure `domain/` modules via an explicit **allowlist** (pure stdlib + `pydantic` + `<pkg>.domain`) rather than a denylist (which misses `pathlib`, `sqlite3`, `importlib`, etc.).
* **Close the bare-string & escape-hatch bypasses:** Reject non-docstring bare string statements in `src/`. Outside canonical `src/<pkg>/_shims/` (never nested `domain/_shims/`), ban `typing.Any` (including in `.pyi` stubs), `typing.cast`, `object.__setattr__` (direct, aliased, or via `getattr`), `.__dict__`, `.model_construct()`, and monkey-patching imported objects (`pkg.x = ...`, `setattr(pkg, ...)`, `vars(pkg)[...] = ...`).
* **The sole sanctioned outlet (`src/<pkg>/_shims/`):**
  * Enforce exact canonical path `src/<pkg>/_shims/`, restrict shim package initializers and their stubs to sibling imports within the same shim package and unannotated literal string lists or tuples for `__all__`, and cap shim modules and stubs with the human-owned `max_shim_files` budget. Set it to zero to prohibit new shim modules.

  * Each upstream bug, missing export, or typing gap gets one isolated module inside `_shims/`, protected by `.github/CODEOWNERS`, with a module docstring declaring:

    ```python
    """Quarantined compatibility adapter.

    SHIM(pydantic): Native Python 3.15 `sentinel` raises PydanticSchemaGenerationError.
    Remove when: pydantic >= 3.0.0 adds native PEP 661 sentinel schema support.
    """
    ```

  * Placeholders (`TBD`, `never`, `later`, `???`, `N/A`, `>= X.Y`) and non-verifiable prose fail CI.

  * **Automated retirement gate (`packaging.version.Version`):** Require every `Remove when:` to specify either a machine-checkable `<pkg> >= <version>` (verifying `<pkg>` actually exists in `uv.lock` with PEP 440 version comparison including pre-/post-releases) or a dated `review-by: YYYY-MM-DD` expiry. CI fails automatically the moment the threshold or deadline is reached so dead shims get `git rm`'d.

  * Lockfile selection uses the nearest ancestor `uv.lock` present in the selected policy tree. A head-only lock can redirect lookups only when owner approval lists that path in the protected diff. The scan reads the version in each compared tree. With multiple resolutions the threshold is due when all locked versions reach it. Numeric thresholds require known locked packages. A dated review alone needs no locked package, including for Python and standard library shims. For a project without a lock, use a dated review. Each tag needs a concrete reason and its own condition. Every listed condition is checked.

  * Keep core/domain modules **100% shim-free** (`tach`-enforced).

### 4. Custom Prescriptive AST Rules (`ast-grep`)

* Never duplicate built-in Ruff rules (`ASYNC251` already bans `time.sleep` in async, `DTZ005` bans naive `datetime.now()`, `T201` bans `print()`, `LOG`/`G` enforce structured stdlib logging, `TID254`/`TID255` check lazy imports).
* Put project-specific YAML rules in `rules/` with Markdown `note:` remediation instructions and sibling test suites in **`rule-tests/`** (never inside `rules/`, which `ast-grep scan` traverses recursively).
* Remember Python keyword-argument matching in tree-sitter requires `stopBy: end` + `kind: keyword_argument` (see [reference/rules/](./reference/rules/)). Run `ast-grep test` in CI so rules themselves never silently break.

### 5. Auxiliary Linting, Supply Chain & Version Control

* **Markdown (`rumdl`):** Installed in `dev` dependency group (`uv run --locked rumdl check .`), configured under `[tool.rumdl]` in `pyproject.toml`.
* **Dockerfiles (`hadolint`):** Lint pinned base digests, non-root execution, and layer hygiene in CI.
* **Conventional Commits (`prek` + `commitizen`):** `.pre-commit-config.yaml` runs all hooks as `repo: local` via `uv run --locked ...` so hook tool versions never drift from `uv.lock`. `commit-msg` runs `uv run --locked cz check --commit-msg-file`.
* **Supply chain:** Require human approval (CODEOWNERS on `pyproject.toml` and `uv.lock`) for new dependencies, `exclude-newer = "7 days"`, locked CI installs (`uv sync --locked`), secret scanning (e.g., `gitleaks`), vulnerability auditing (`pip-audit` / `trivy`), and SBOM/image scanning in CI.

---

## Layer 3: Verification, Telemetry & Performance (Self-Hosted)

### Universal `pytest` Core

```toml
[tool.pytest.ini_options]
asyncio_mode = "auto"
asyncio_default_fixture_loop_scope = "function"
filterwarnings = ["error"]
xfail_strict = true
addopts = ["--strict-markers", "--strict-config", "--timeout=30"]
```

* **Per-tier timeouts & worker limits:** Keep `--timeout=30` for fast unit suites; pass `--timeout=120` for integration/container/Hypothesis suites. Bound `pytest-xdist` workers (`-n 2` or `-n 4`, not blind `-n auto`) and **never** run `inline-snapshot` or `testcontainers` integration suites under unbounded `xdist` without a template-DB isolation strategy (`inline-snapshot` disables itself under `xdist`).
* **Test integrity** covers pytest and unittest skips and expected failures, cross-test imports resolving to local `test_*` modules in test roots, and production references to pytest or `PYTEST_CURRENT_TEST`. Exact trusted `guardrails_test_exempt_paths` bypass skip, cross-test import and source-read checks. File size and collection controls still apply. In Tier 2, enforce `--cov-fail-under=85`, zero JUnit skips and test-count floors. Never pass `--snapshot-update`. Require regression tests for `fix:` PRs to fail on the base branch.
* **Source reads** include inspection APIs and direct or aliased reads of Python source (`.py` and `.pyi`) through loops, comprehensions, `open`, `Path.open`, `read_text` and `read_bytes`. Resolve paths relative to the test file or repository root. A temporary fixture directory named `src` alone does not establish a source read. Static path resolution is best-effort. Each expression retains up to 64 candidate paths of at most 4096 characters. A retained source path triggers `no-source-scraping-tests`. Truncation without a known source path triggers `unresolved-test-read`, which participates in the differential ratchet and can be grandfathered.
* **Generic OTel + `logfire-sdk` testing:**
  * Use **`opentelemetry-api` only** inside pure libraries (never configure the SDK in a library).
  * In apps, bridge stdlib `logging` via `logfire.LogfireLoggingHandler` + scoped `WARNING+` stderr handler, configure `send_to_logfire=False`, non-blocking **`BatchSpanProcessor(OTLPSpanExporter(...))`** (with explicit `force_flush()` in lifespan shutdown—never synchronous `SimpleSpanProcessor` on async request paths), and `logfire.ScrubbingOptions(extra_patterns=..., transform_string=...)` to scrub both sensitive keys AND PII/emails/Bearer tokens under safe keys.
  * Write **positive-control canary redaction tests** proving that disabling scrubbing leaks the canary and email while enabling scrubbing preserves a benign control value, replaces sensitive values with `[Scrubbed`, and leaves zero raw leaks in exported spans or logs.
* **Self-hosted performance checking:**
  * **Strict PR gates:** `python -X importtime` cumulative microsecond ceiling + `sys.modules` lazy-import assertions, SQLAlchemy `before_cursor_execute` query-count budgets (`assert len(queries) <= N`), and controlled `tracemalloc` / `pytest-memray` ceilings (note: `pytest-memray` is sensitive to import/cache order under `pytest-randomly`—warm up first or run on a dedicated perf runner).
  * **Dedicated perf runner / optimization loops:** `pytest-benchmark` with stored baselines + **Python 3.15 Tachyon (`python -m profiling.sampling`)** flamegraphs and async/GIL summaries.
* **Property & ratcheted mutation testing:**
  * Use **`Hypothesis`** (`@given` + `RuleBasedStateMachine`) for any domain invariant or stateful lifecycle; load `--hypothesis-profile=ci` explicitly in Tier 2.
  * Run **`mutmut` 3** (`source_paths = ["src/<pkg>/domain/"]`, `process_isolation = "forkserver"`—critical because OTel/`logfire-sdk` background threads deadlock Linux `os.fork()`—exclude `mutants/` from Ruff/ty, and pass `-p no:timeout -p no:tach -p no:logfire` in `pytest_add_cli_args`) in Tier 3 / nightly with an explicit score-threshold gate (`scripts/check.py` parses `mutmut results --all true`, **counts ALL mutants including `no tests` in the denominator**, fails immediately on `total == 0`, `timeout > 0`, `no_tests > 0`, or `other > 0`, and enforces a ratcheted minimum score) plus human triage for equivalent mutants.
* **Live Verification Harness (`verification/feature_map.yaml` + `scripts/verify_live.py`):** In-process `ASGITransport` tests are not enough to prove the shipped artifact actually works. Every repo maintains:
  1. **Feature Map (`verification/feature_map.yaml`):** User-facing sitemap of live journeys, `api_routes`, entrypoints, and required proof artifacts; verified live against `GET /openapi.json` so unmapped API routes fail CI.
  2. **Reusable Live Driver (`scripts/verify_live.py`, invoked via `--live`):** Builds the real wheel (`uv build --wheel`), exports locked production deps (`uv export --locked --no-dev --format requirements.txt`) and installs them with **`--require-hashes`** + **`--no-deps`** wheel install in an isolated venv outside the checkout, strips ambient `OTEL_*`/`LOGFIRE_*`/`REFSVC_*` env vars, boots real processes (real `uvicorn` over TCP against a real Alembic-migrated DB, fresh desktop + mobile headless Chromium contexts via **Playwright + CDP** with dynamic inputs, `POST` capture, backend readback, and error-state checks, real `tmux` PTY sessions with exact exit-code parsing and live `Ctrl-C` shutdown), drives every mapped journey plus concurrent CAS transitions, server-restart persistence, and live chaos/latency checks, and guarantees verified teardown (`try/finally` + `tmux has-session`).
  3. **Provenance-Stamped Proof Bundle (`artifacts/live/<run-id>/`):** Always emitted (including on failure) with `summary.md`, `report.json` (`uv.lock` SHA-256, wheel SHA-256, artifact hashes, Python/Chromium versions, per-flow pass/fail, latency p50/p95, CDP browser metrics, stderr/console error counts, canary leak count), **decoded OTLP protobuf spans** (`otlp_packets.json` proving expected spans, positive-control marker, `[Scrubbed` presence, and zero leaks), **live Python 3.15 Tachyon flamegraph** verified to contain sampled server/app frames, **Playwright desktop/mobile `.png` screenshots + `playwright_trace.zip`**, and **`tmux` PTY pane captures**. CI runs `--live` independently and uploads the bundle.
* **Built-wheel & container smoke test:** Covered directly by `--live` plus a `Dockerfile` runtime container smoke test in CI (shipping `alembic.ini` + `migrations/` and verifying `GET /health` + `POST /orders`).
* **Opt-in 3e/3f formal verification (`--formal` + `verification/`):** Kept in an opt-in `[dependency-groups] formal` group (`z3-solver`, `hypothesis-crosshair`), excluded from default `ty` so clean non-formal installs (`uv sync --locked`) pass Tier 2 cleanly, and checked via `uv run --locked --group formal python scripts/check.py --formal`:
  * **Spec-to-code drift gate (`verification/manifest.json` + `verification/check_sync.py`):** Tracks SHA-256 digests of covered `src/` files (including `domain/orders.py`, `services/orders.py`, and `db/repository.py`); runs inside **Tier 2** so any PR mutating a formally verified file without reconciling its model/proofs fails CI immediately as `DRIFTED`.
  * **Model checking (`verification/tla/` + `verification/run_tla.py`):** Faithfully models two concurrent actors performing read-validate-CAS-write transitions (matching the repository's atomic `WHERE status = :expected AND version = :expected_version` update), uses pinned TLC for trace export, and supports Rust `everystate` for standalone checks. The SHA-256-pinned `tla2tools-1.7.4.jar` runs via Java with deterministic flags (`-workers 1 -fp 0 -seed 0`).
  * **Universal SMT & symbolic proofs (`verification/proofs/` + CrossHair profile):** `z3-solver` proves universal invariants over unbounded integers **and** checks differential correspondence against Python's real `apply_discount`/`compute_order_total`, while `--hypothesis-profile=crosshair` runs symbolic execution over pure Python functions (avoiding Rust `pydantic-core` boundaries).
  * **Lean 4 (`verification/lean/`):** Opt-in proof target executed with `-DwarningAsError=true` (rejecting `sorry`) when `lake` is installed (or enforced via `--require-lean`). Do not commit comment-only proof stubs (e.g., empty Bend files)—only commit executable, CI-checked proofs.

### Order conformance

Tier 2 and `--formal` run [the order harness](./reference/verification/conformance/) and pass a fresh [version 1 report](./README.md#version-1-report-contract) to isolated `slop-guard`. Each replay starts with a real `OrderService` order in SQLAlchemy/SQLite. Two actors can pause just before the compare-and-swap write. The harness checks the status and version predicates, outcome, returned order and persisted status, version and total after each step.

The bounded graph has 170 states and 928 distinct actor commands for initial totals of 0 and 1,980 cents. This includes 656 invalid reads. TLC omits arguments on rejection self-loops, so the projection recovers them from idle actors and their remaining targets, checking the exact multiplicity. A shortest prefix reaches each state before exercising each outgoing command. Independent Hypothesis schedules also have to follow the graph. Separate controls must expose missing status checks, missing version checks and acceptance of payment while still in draft. This covers selected interleavings at the write boundary. It leaves arbitrary scheduling, other databases and external tax behavior outside the claim.

After reconciling a model change, run `uv run --locked python -m verification.conformance --export-graph` in `reference/`. Review the graph, update `transitions_sha256` to the printed digest when appropriate, then run `uv run --locked python verification/check_sync.py --update` for covered file hashes. Re-run `uv run --locked --group formal python scripts/check.py --formal`. Keep the model, adapter, graph and manifest in the same owner-reviewed change.

---

## Archetype Overlays

### 1. Pure Library / Core Package

* Drop `<3.16` upper Python cap (`requires-python = ">=3.15"`).
* Depend on **`opentelemetry-api` only** (zero SDK lock-in); zero I/O or framework dependencies; strict `__all__` + `tach` interfaces; `frozendict`, `@dataclass(frozen=True, slots=True)`, internal `sentinel`, and PEP 810 `lazy import` for optional extras.
* Verification focus: deep `Hypothesis` properties + ratcheted `mutmut` 3 across public modules + `importtime` & allocation ceilings + opt-in `hypothesis-crosshair` on pure dataclasses.

### 2. Web API / Full-Stack Web App

* **Stack:** `FastAPI` + `Starlette` + `Uvicorn` + **SQLAlchemy 2.1** (`sqlalchemy[asyncio]`, `Mapped[]`, `MappedAsDataclass`, explicit `MetaData` naming convention) + `Alembic` + `Pydantic` v2 + `pydantic-settings` + `httpx2` + `logfire-sdk` (self-hosted OTLP) + **`playwright`** (real headless Chromium + **CDP** for any web/HTML/HTMX/SPA surface).
* **DB & migration safety:**
  * One `AsyncSession` per concurrent task; `lazy="raise"` on every relationship (enforced by `ast-grep`) **plus** query-count assertions (`raiseload` can be bypassed during `flush()`).
  * Migrations live in top-level `migrations/` (`alembic.ini` sets `path_separator = os`).
  * Tier 2 checks: single head (`len(get_heads()) == 1`), `alembic check` (zero autogenerate drift), upgrade → downgrade → upgrade, populated-prior-release upgrade test, DDL lock linting (e.g., `squawk`), immutable merged revisions, and expand-contract N-1 compatibility for rolling deploys.
* **HTTP & Browser (Playwright / CDP) testing:**
  * Fast integration: `httpx2.AsyncClient(transport=httpx2.ASGITransport(app=...))` wrapped in **`asgi_lifespan.LifespanManager`** (exercises startup/shutdown!), `httpx2.MockTransport` for outbound clients, real PostgreSQL/Redis via **`testcontainers`** on isolated runners (never mounting host Docker socket into untrusted agent sandboxes), and **`Schemathesis`** OpenAPI fuzzing in Tier 3.
  * **Live Browser Verification (`playwright` + Chrome DevTools Protocol):** For every HTML, HTMX, Jinja, or SPA route, drive real Chromium against the live booted server—never treat mocked DOM (`jsdom`/`happy-dom`) as live proof:
    * Use Playwright's web-first role/label locators (`get_by_role`, `get_by_label`) and auto-waiting assertions—**ban arbitrary `wait_for_timeout` sleeps**.
    * Attach Playwright `console` / `pageerror` / `response` listeners **and** a live **CDP session** (`context.new_cdp_session(page)`, `Performance.enable` / `Performance.getMetrics`, `Runtime`/`Network` diagnostics; or direct Chromium `--remote-debugging-port` CDP over WebSocket when a lightweight zero-driver probe is preferred).
    * Hard-fail on any `console.error`, uncaught `pageerror`, or unexpected `4xx`/`5xx` browser network response across desktop and mobile viewports.
    * Emit full-page `.png` screenshots, Playwright `trace.zip` (inspectable via `playwright show-trace`), and CDP performance metrics into `artifacts/live/<run-id>/`. Add `axe-core` accessibility audits for user-facing web apps.

### 3. Agent / MCP Service

* **Stack:** `pydantic-ai` + `fastmcp` + `pydantic-evals` + `logfire-sdk` + `httpx2` + `pydantic-settings`.
* **Dependency note:** Verify compatible `pydantic-ai` and `fastmcp` / `fastmcp-slim` versions in `uv.lock`; use Pydantic AI v2's **`MCPToolset`** (replacing legacy `FastMCPToolset`).
* **Deterministic & safety verification:**
  * Set **`pydantic_ai.models.ALLOW_MODEL_REQUESTS = False`** in unit suites; test deterministically with `TestModel` / `FunctionModel` and in-memory MCP servers.
  * Assert tool-call budgets, allowed actions, effects, and telemetry scrubbing via `capfire`.
  * Run **`pydantic-evals`** suites including adversarial datasets (prompt injection, unauthorized tool calls, tenant crossing, runaway loops); enforce permissions in application code, never prompts.

### 4. TUI Application (`Textual`)

* **Stack:** `Textual` (async-first) + `Pydantic` v2 + `pydantic-settings` + `logfire-sdk` (file/OTLP sink—never `stdout`/`stderr`).
* **Architecture:** Keep `interfaces/tui/` thin (widgets, reactive state, CSS); all business logic and state transitions live in pure `domain/`. Note that `ty` catches invalid `reactive[int]` assignments but does not type-check convention-based `watch_*` callbacks—always test callback wiring at runtime.
* **Verification focus:**
  * Headless interaction tests via Textual's **`Pilot`** (`async with app.run_test(size=(120, 40)) as pilot:`).
  * **Real PTY verification via `tmux`:** Run the installed TUI inside an ephemeral **`tmux`** session (`tmux new-session -d -x 120 -y 40`, `send-keys`, `resize-window`, `capture-pane -p -e`, `kill-session` in `finally`) to verify real PTY rendering, ANSI escape codes, `SIGWINCH` resizes, keyboard sequences, and clean alternate-screen teardown—saving captured panes into the live proof bundle.
  * **Visual regression artifacts:** Capture SVGs directly via **`app.export_svg()`** and diff with modern **`syrupy` 7.x** (replacing stale `pytest-textual-snapshot`) across compact and wide terminal dimensions.
  * **UI property fuzzing:** Generate random action lists with **`Hypothesis`** and replay them inside a single async `Pilot` test (bridging Hypothesis's synchronous engine cleanly to Textual's async loop).

### 5. CLI / Background Worker

* **Stack:** `Pydantic` v2 + `pydantic-settings` + `httpx2` + `logfire-sdk` (logs strictly to `stderr` or OTLP, never `stdout` so `--json` and pipes stay clean).
* **Verification focus:** PEP 810 **`lazy import`** startup budget verified via subprocess `sys.modules` / `importtime` test; subprocess exit-code + JSON stdout tests; live **`tmux`** PTY verification for interactive commands, prompts, Ctrl-C handling, and clean terminal state; worker idempotency/retry `RuleBasedStateMachine` tests + Tachyon (`profiling.sampling`) profiles under load.

---

## Verification Cadence (Measured Tiers)

Expose all tiers through one terse command (`uv run --locked python scripts/check.py --tier <1|2|3>` plus `--live` and `--formal`):

| Tier | Trigger | Checks |
| :--- | :--- | :--- |
| **1. Fast Inner Loop** | Every edit / `prek` pre-commit | `ruff check --fix`, `ruff format`, `ty check`, `tach check`, `tach check-external`, `ast-grep scan`, `rumdl check`, `scripts/guardrails.py`, `pytest tests/test_guardrails.py tests/unit -n 2` |
| **2. PR Merge Gate** | Every PR (CI runs policy/rules from base branch) | Strict `ruff check` + `format --check`, `ty`, `tach`, `ast-grep scan` + `ast-grep test`, `rumdl`, `hadolint`, `cz check`, `scripts/guardrails.py`, `verification/check_sync.py`, `vulture`, unit + Hypothesis property suites, integration + Alembic + query-budget + `tests/perf/` (`--timeout=120`), **`--live` built-wheel live verification + proof bundle**, vulnerability/secret scan |
| **3. Heavy / Nightly Gate** | Nightly / Pre-release / Touched critical paths | Ratcheted `mutmut` 3 domain gate (`scripts/check.py` enforces min score), `Schemathesis` deep fuzzing, dedicated-runner `pytest-benchmark` + **Tachyon (`profiling.sampling`)** profiles, `pydantic-evals` adversarial & regression suites, plus opt-in `--formal` gate (`check_sync`, `run_tla`, Z3 proofs, CrossHair profile, Lean/Bend) |

---

## Layer 4 & Layer 5: Protected Rubric, Thin Prose & Graduated Rollout

* **Rubric protection (`.github/CODEOWNERS`):** Require owner approval on `pyproject.toml`, `slop-guard.toml`, `slop-guard.approval`, `uv.lock`, `tach.toml`, `sgconfig.yml`, `rules/`, `scripts/guardrails.py`, `scripts/verify_live.py`, `scripts/check.py`, `tests/test_guardrails.py`, `.pre-commit-config.yaml`, `.github/`, `migrations/`, `verification/`, and `src/<pkg>/_shims/`.
* **Thin `AGENTS.md` (< 60 lines):** Directory map, the 3-tier check commands, protected files, untrusted-input rules, and escalation principles—nothing Layer 2 already enforces.
* **Opt-in skills:** `in-your-own-words`, `verification-ladder`, `statechart`, `perf-investigate` (Tachyon + `memray` + SQL logs).
* **Graduated rollout & human review:** Never auto-merge high-risk paths (auth, billing, migrations, dependencies, shims, CI/guardrail policy, destructive ops). Track real outcome metrics (first-pass green rate, escaped defects, change failure rate, rollback frequency, flaky-test rate, active shim count).
