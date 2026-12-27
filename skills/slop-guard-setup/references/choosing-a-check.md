# Choosing a check

## Checks that worked

| Bug | Check |
| --- | --- |
| Text from outside reaches a terminal or log unescaped | One module writes all output and escapes it. Lint bans every other way to write. Tests put hostile names in every input and read every output stream |
| Code reads a value before anyone validated it | Only the validating function returns the type that has the accessors |
| Another process sends malformed data | Type every incoming field as unknown, so unchecked use does not compile. Send every message type with wrong values |
| A test asserts on a screen or state it never waited for | A lint rule that matches the wait and the assertion |
| State goes wrong after some order of operations | A random-sequence (stateful) test against a simple model |
| Cancelling or crashing leaves work half done | Cancel at every step and check the state each time |
| Another process dies and the real error is lost | Kill it after each message and check that the reported error is the real one |
| A conversion loses or rejects valid input | A property test that compares before and after |
| Two commands should agree but do not | Run both on the same generated inputs and compare |
| It breaks on older dependencies | Core tests on the oldest versions the project allows |
| Tests run the code but do not check the result | Mutation testing. It helps, but it still misses some weak assertions |

## Mistakes to expect

- **The rule matches nothing.** Most first drafts of lint rules did. They look finished because the gate stays green.
- **The test passes on the broken code.** It never reached the case that fails. Replay it before you trust it.
- **It fails for the wrong reason.** A missing module or an unknown option on the old commit is not a caught bug.
- **The gate fails for the wrong reason.** A flaky test can stop it before your check runs. Look for your check's message.
- **The comparison never differs.** Assert that the inputs produced both outcomes.
- **CI examples pass and random ones fail.** Fixed seeds hide this. Run a wide search once before you finish.
- **A refactor drops the coverage.** A helper moved out of a listed function is no longer checked. Select targets by rule, not by name.

## When to skip a check

- The code it would guard has been deleted.
- One regression test already covers the bug and there is no wider class.
- It depends on facts outside the repository that change.
- It needs so many exceptions that people will learn to ignore it.
