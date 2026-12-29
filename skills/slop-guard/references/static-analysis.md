# 2. Static analysis

These checks read the code without running it. They are fast, they give the same answer every time and they use no tokens. If a machine can decide it from the text of the code, it belongs here.

## Formatting

**You notice:** changes full of spacing noise.

One formatter, with its default settings, run automatically. It ends a whole kind of discussion for almost nothing.

## Linting

**You notice:** common mistakes that experienced people spot at a glance, such as a forgotten `await`.

A linter knows hundreds of known mistakes. Turn on the rules that find real bugs, and make warnings fail. A warning that doesn't fail is a comment nobody reads.

**It misleads you when** you turn on everything at once. Agents then spend their effort on style, and people learn to ignore the output.

**Search for:** the standard linter for your language, and its type-aware rules if it has them.

## Strict types

**You notice:** crashes from missing values, wrong shapes or misspelled fields.

Use a type checker in its strict mode. The strict settings are usually off by default, and they are where most of the value is. Look for missing values, unchecked list access and implicit "anything" types.

**It misleads you when** some files are not included. Check that it covers every file you ship, plus tests and scripts.

## Your own rules

**You notice:** you have made the same correction three times, and no linter knows about it.

Write a small rule for your project. This is the most useful idea in this chapter, and agents write these rules well. Good candidates are:

- a framework feature that is easy to misuse, such as `useEffect` in React
- database access that quietly runs one query per row
- reading settings from the environment outside the settings module
- the old way of doing something you have replaced

**Write the message for the next agent.** Say why it is blocked and what to use instead. It arrives at exactly the right moment, which makes it better guidance than anything in a document.

**It misleads you when** the rule matches nothing. Most of our first drafts did, and they looked finished because everything was green. Give each rule an example it must catch and one it must allow, and run it on the code you corrected.

**Search for:** banned imports and banned functions in your linter first. Then ast-grep or Semgrep, which work across languages, or a custom plugin for your linter.

## Import boundaries

**You notice:** the user interface talks straight to the database, or two modules import each other.

Say which parts may use which, and fail the build when code crosses the line. This turns your [folder layout](codebase.md#folders-that-say-where-code-goes) from a hint into a fact. Also block circular imports.

**It misleads you when** the tool sees no code. One of ours found zero modules, reported no problems and passed. Break the rule on purpose once to see it fail.

**Search for:** Tach or Import Linter for Python, dependency-cruiser for JavaScript and TypeScript, ArchUnit for Java, or module visibility in your language or build tool.

## Size and complexity limits

**You notice:** 10,000-line files, functions that scroll forever and `if` inside `if` inside `if`.

Set a limit for file length, function length, nesting and branching. Agents add to whatever file is open, so without a limit files only grow. We used about 350 lines for a file and 60 for a function. The exact number matters less than having one.

**It misleads you when** the agent dodges the limit by moving code to a junk drawer or squeezing lines together. The message should ask for a split by responsibility.

**Skip it for** generated files, data tables and other long but simple things.

## Duplicate code

**You notice:** a bug fixed in one place and alive in four others.

A duplicate finder reports blocks that appear more than once. Agents often write a new helper because they never saw the old one, so this matters more than it used to.

**It misleads you when** two things look alike but change for different reasons. Joining those makes things worse.

**Search for:** jscpd, which covers many languages, or PMD's copy-paste detector.

## Dead code

**You notice:** functions, files, exports and packages that nothing uses. Agents leave them behind after a change and then copy from them.

A dead code finder lists them. Run it after every large change, and delete rather than keep "just in case". Git remembers.

**It misleads you when** code is reached in ways the tool can't see, such as plugins, routes found by name or a public library API. Tell it about those entry points.

**Search for:** Knip for JavaScript and TypeScript, Vulture for Python, or your compiler's unused warnings.

## Escape hatches

**You notice:** `any`, forced casts, "ignore this line" comments and swallowed errors. The check is green because someone turned it off at that spot.

Block these in ordinary code and allow them in one [quarantined place](codebase.md#quarantine-workarounds). Also report "ignore" comments that no longer do anything.

**It misleads you when** you block one form. Agents under pressure find the next one, so think about the kind of escape and not one spelling of it.

## Comments

**You notice:** a long comment that explains why the wrong thing is fine here.

Lauren's team banned almost all comments, because agents used them to justify hacks and other agents then believed them. Comments also go stale, and nothing enforces them.

You may not want to go that far. The useful question for each comment is whether a name, a type or a test could say it instead.

## Dependencies and secrets

**You notice:** a new package for something ten lines could do, or a package nobody has heard of.

- **Lock versions**, and install from the lock file in CI.
- **Wait a few days** before you take a new release. Many bad releases are caught quickly.
- **Scan** for known vulnerabilities and for secrets in the code.
- **Limit install scripts**, which run other people's code on your machine.
- **Have a person approve new packages.** Agents sometimes invent names, and attackers register them.

**Search for:** your package manager's audit command and minimum release age setting, gitleaks, Dependabot or Renovate.

## Everything that isn't app code

**You notice:** the app is checked carefully, but the deploy script isn't.

There are linters for most file types: documentation, shell scripts, Dockerfiles, CI workflows, database migrations, API descriptions and commit messages. A migration that locks a big table can hurt more than most bugs.

**Search for:** ShellCheck, Hadolint, actionlint, zizmor for workflow security, Squawk for Postgres migrations, or a Markdown linter.

## Adding checks to a messy project

**You notice:** you turn on a good rule and get 2,000 errors.

Fail only on new problems and let the old ones shrink. Record the current count or list, fail if it grows, and lower it as you clean up. Many linters can do this for you. Then remove the old cases, because agents are still copying them.

**It misleads you when** the list of old problems becomes permanent.

**Search for:** baselines, bulk suppressions, or running the linter only on changed lines.

## How green lies to you

Before you trust a check, make it fail once. We were caught by each of these:

- It looked at no files, or skipped a folder.
- It read the code with an older version of the language and reported nonsense.
- A second settings file deeper in the project quietly changed the rules.
- It ran on your machine but was never added to CI.
- Its failure was hidden, because a later command in the same line succeeded.
