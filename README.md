# Slop Guard

**Never correct your agent twice.**

When you correct a coding agent, the correction usually lasts until the end of the chat. Next week another agent makes the same mistake. Slop Guard is a habit, and a field guide, for making corrections stick.

There is nothing to install in your project. It is one skill for your agent and four short chapters to read.

## The habit

Each time you correct your agent, stop and ask:

1. **Can I change the code so this mistake is impossible?**
2. **If not, can a tool catch it** and say what to do instead?
3. **If only running the code shows it**, can a test or a real run catch it?
4. **If it needs judgement**, what is the one line that would have helped?

Then fix every other place with the same problem, because agents copy what they see.

Do this for a while and there is less to look for in review. When you have mostly stopped finding things to correct, you can let agents do more alone. Automating before that only produces mistakes faster.

## The layers

Work from the top. Each layer down costs more and guarantees less.

| Layer | What it does | What's in the chapter |
| --- | --- | --- |
| [1. Codebase](skills/slop-guard/references/codebase.md) | Makes good code the easy thing to write | One safe way to do things, types that rule out mistakes, clear folders, a pure core, cleaning up old patterns, quarantined workarounds |
| [2. Static analysis](skills/slop-guard/references/static-analysis.md) | Catches mistakes without running the code | Linting, strict types, your own rules, import boundaries, size limits, duplicate and dead code, dependencies and secrets |
| [3. Verification](skills/slop-guard/references/verification.md) | Shows that it works by running or proving it | Real runs, property tests, fuzzing, breaking things on purpose, performance budgets, mutation testing, model checking, proofs |
| [4. Context](skills/slop-guard/references/context.md) | Helps the agent understand what you want | Saying it back, project instructions, skills, shared vocabulary, fresh reviewers, testing your prompts |
| 5. You | Decides what is worth building and whether it is good | Not something to hand over |

## Start from what you notice

You don't need to know the name of a technique to need it.

| You notice | Reach for |
| --- | --- |
| Files growing to thousands of lines | [Size limits](skills/slop-guard/references/static-analysis.md#size-and-complexity-limits) and [small files with one job](skills/slop-guard/references/codebase.md#small-files-with-one-job) |
| The same workaround spreading everywhere | [Clean up old patterns](skills/slop-guard/references/codebase.md#clean-up-old-patterns) |
| The same helper written five times | [Duplicate code](skills/slop-guard/references/static-analysis.md#duplicate-code) checks |
| Leftovers nobody uses | [Dead code](skills/slop-guard/references/static-analysis.md#dead-code) checks |
| Code reaching into places it shouldn't | [Import boundaries](skills/slop-guard/references/static-analysis.md#import-boundaries) |
| Type errors silenced instead of fixed | [Escape hatches](skills/slop-guard/references/static-analysis.md#escape-hatches) |
| A comment explaining why a hack is fine | [Comments](skills/slop-guard/references/static-analysis.md#comments) and [quarantined workarounds](skills/slop-guard/references/codebase.md#quarantine-workarounds) |
| The same API misused again and again | [One right way](skills/slop-guard/references/codebase.md#one-right-way), then [your own rule](skills/slop-guard/references/static-analysis.md#your-own-rules) |
| "It works" when it doesn't | [Let the agent run the real thing](skills/slop-guard/references/verification.md#let-the-agent-run-the-real-thing) |
| A rule that holds in one place but not another | [Every route](skills/slop-guard/references/verification.md#every-route), then [one right way](skills/slop-guard/references/codebase.md#one-right-way) |
| Bugs from inputs nobody thought of | [Property tests](skills/slop-guard/references/verification.md#property-tests) and [fuzzing](skills/slop-guard/references/verification.md#fuzzing) |
| Bugs that need several steps to appear | [Random sequences](skills/slop-guard/references/verification.md#random-sequences) |
| Races, retries and sync bugs | [Break it on purpose](skills/slop-guard/references/verification.md#break-it-on-purpose), then [model checking](skills/slop-guard/references/verification.md#model-checking) |
| Tests that pass but don't check anything | [Mutation testing](skills/slop-guard/references/verification.md#mutation-testing) |
| It works here but not once shipped | [Test what you ship](skills/slop-guard/references/verification.md#test-what-you-ship) |
| The app getting slower | [Performance budgets](skills/slop-guard/references/verification.md#performance-budgets) |
| Good code for the wrong thing | [Say it back](skills/slop-guard/references/context.md#say-it-back) |
| Instructions the agent ignores | [Keep instructions short](skills/slop-guard/references/context.md#project-instructions) and [test them](skills/slop-guard/references/context.md#test-your-prompts) |

## Use it with your agent

Copy the `skills/slop-guard` folder into the place your agent loads skills from. For Claude Code that is `~/.claude/skills/`. Then:

- **`/slop-guard`** right after a correction. The agent finds the highest layer that would have caught the mistake, builds the check, proves it works and cleans up the other cases.
- **`/slop-guard what am I missing?`** in any project. The agent looks at what has gone wrong there and suggests up to three techniques, including ones you may not have heard of.

The guide says what each technique is and when it is worth it. It leaves out most of the how, because that depends on your language, your project and this month's tools. Your agent can work that out.

## Don't use all of it

This is a menu. A weekend project may need a formatter, a type checker and a way to run the app. Add the next thing when something goes wrong that it would have caught. A check that has never caught anything and never will is just slower.

## Where this comes from

The layers and the habit are Lauren Tan's ([@poteto](https://x.com/poteto)). Start with the talk [All Code Is Slop (Except Mine)](https://youtu.be/O_zcc6Xl12g), then [this conversation on software factories](https://youtu.be/7_kbBlaCQ9k). This is my reading of those ideas and not an official version of them.

The rest I learned by getting it wrong. This repository used to be a 34,000-line scanner with its own rules, reports and setup process. It was a very thorough way to avoid the point. It is still there under the [`scanner-final`](https://github.com/daniel-ballance/slop-guard/tree/scanner-final) tag.
