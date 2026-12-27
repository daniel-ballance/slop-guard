---
name: slop-guard-setup
description: Turn bugs that escaped review into deterministic checks, so agent pull requests that repeat them cannot merge. Use when setting up guardrails in a repository, when a bug gets past the merge gate, or when asked to move review feedback into types, lint rules or tests. It works with the project's own tools and does not install the Slop Guard scanner.
---

# Set up escaped-bug checks

The goal is a merge gate that only lets through pull requests the owner would accept. Checks must give the same answer every time. Never use an agent's review for something a check can decide.

**Every bug that escapes gets a check that fails on the old code and passes on the fix.** If that is not possible, write down why.

## 1. Learn the gate

Read `AGENTS.md`, the CI workflows and the local check command. Note which commands must pass before a merge, how long they take, whether they stop at the first failure and which files need owner review. Read the lint configuration before you write code, because the gate may ban things such as comments. Use the project's existing lint, type and test tools. Ask before you add a dependency.

## 2. List the escaped bugs

1. Read the review comments on the last 5 to 10 merged pull requests. Keep the real bugs. With no review history, use the latest 15 to 20 `fix` commits and skip any whose code is gone.
2. Record the commit that fixed each bug. The bad commit is usually its parent, `FIX^`.
3. Look for the same bug elsewhere on the main branch. A first fix often covers only the reported case.

Report the list before you build anything. Say which bugs you will convert and which you will not.

## 3. Place each check as high as it will go

Take the first layer that can catch the bug.

| Layer | Use it when |
| --- | --- |
| 1. Codebase | A type, one helper or a module boundary can make the mistake impossible |
| 2. Static analysis | The mistake has a recognisable shape in the code |
| 3. Verification | The mistake shows only when code runs |
| 4. Prose, such as `AGENTS.md` | It needs judgement but can be stated clearly |
| 5. Human review | It depends on taste, intent or facts outside the repository |

Layers 1 and 2 work best as a pair. Build one safe way to do something, then ban every other way with a lint rule. Layers 4 and 5 cannot block a merge, so treat anything there as a candidate to move up.

Read [choosing a check](references/choosing-a-check.md) for the test types that worked and for when to skip a check.

## 4. Prove each check

Run the check on the old commit and on the fix with [replay.py](scripts/replay.py). It needs Python 3.12 or later and Git. Run it from the target repository.

```sh
python3 /path/to/slop-guard-setup/scripts/replay.py \
  --bad OLD_COMMIT --copy tests/test_names.py --expect "unescaped control character" \
  -- uv run pytest -q tests/test_names.py
```

- `--bad` is a commit that has the bug. Repeat it to test several.
- `--copy` is a file or folder the check needs, such as a new test or rule. It replaces that path in a temporary copy of the old commit. Never copy the fix itself. For a layer 1 check, copy only the file with the new type or helper, so the old callers fail to compile.
- `--expect` is text that only the right failure prints. Without it, a missing import on the old commit looks like a caught bug.
- The command after `--` runs in your working copy and in each temporary copy. Use relative paths.

The temporary copy holds only committed files, so the command must also prepare it.

- **Node:** install the locked packages first, such as `-- bash -c 'pnpm install --frozen-lockfile >/dev/null && npx --no-install tsx --test test/names.test.ts'`.
- **Python:** `uv run` prepares its own environment. If the old commit refuses your tool version, call the test runner directly with the old source first on the path, such as `env PYTHONPATH=src python -m pytest`.
- **Pipes:** a pipe hides a failing exit code. Leave it out or use `bash -o pipefail -c`.

The working copy must pass, so fix what the check finds on the main branch first. Then replay it against the main branch too, which proves that it found those bugs.

Exit 0 means proven, 1 means not proven and 2 means the replay could not run. The command executes project code, so use it only on a repository you trust.

Then confirm each point.

- [ ] It covers the whole class of bug, not only the reported example.
- [ ] It ran on all of the main branch, and every hit was fixed or explained.
- [ ] It used the same settings as the merge gate.
- [ ] A test that compares two things proves it saw both outcomes.
- [ ] A random test ran once with far more examples than CI uses. Anything it found is pinned. A test that already tries every case does not need this.
- [ ] A test with processes, timers or cancellation passed at least 20 runs in a row on two CPUs, such as with `taskset -c 0,1`. A failure there is often a real bug.
- [ ] A custom lint rule has a good and a bad example as its own test.
- [ ] The failure message says what to do instead.
- [ ] The merge gate runs it. Break the code on purpose in a throwaway copy, one check at a time, and confirm that the gate fails with this check's message.

## 5. Keep the gate honest

- Existing rules, thresholds and tests only get stricter. Loosening one needs the owner's approval.
- New code is covered without anyone adding it to a list.
- Results repeat. Pin versions and seeds, and wait for a condition instead of sleeping.
- If a rule flags correct code, narrow the rule. Do not collect exceptions.
- Measure the time each check adds to the gate and report it.

## 6. Hand over

Run the project's full gate, then report these points.

- each bug, its check, its layer and the replay result
- new bugs found on the main branch and whether they are fixed
- bugs not converted, with the reason
- time added to the gate
- files changed that need owner review

Commit, push or open a pull request only when asked.

## Is it working?

For each pull request, count the bugs review finds after the gate has passed, and the review rounds it takes. Both should fall. If they have not after about 10 pull requests, the checks target the wrong bugs.
