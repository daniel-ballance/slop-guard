# 1. Codebase

Your code is the biggest thing your agent reads, and it copies what it finds. This layer comes first because a mistake that can't be written never has to be caught.

## One right way

**You notice:** every agent does the same job slightly differently, and some of the ways are wrong.

Build one function, component or module that does the job safely, and use it everywhere. Examples are one way to call other services that always sets a timeout, one place that writes output and always escapes it, or one hook for loading data. Then [block the other ways](static-analysis.md#your-own-rules).

**Worth it when** something needs care to use correctly. If you need to be an expert to use it safely, wrap it.

**It misleads you when** the wrapper exists but the old way still works. Agents will find the old way.

## Make mistakes impossible

**You notice:** code uses a value before checking it, mixes up two IDs, or handles a state that should never exist.

Let types carry the facts:

- **Check once, at the edge.** Only the function that checks the input returns the type the rest of the code accepts. Skipping the check won't compile.
- **Give similar values different types.** A user ID and an order ID are both text, but swapping them should be an error.
- **Write states as alternatives.** "Loading, or failed with an error, or done with data" leaves no room for "done, with an error and no data".
- **Make every case count.** When you add a new state, the compiler should list every place that needs to handle it.

**Worth it when** the same check keeps being forgotten.

**It misleads you when** someone can force a value into the type. See [escape hatches](static-analysis.md#escape-hatches).

**Search for:** "parse, don't validate", branded types, newtypes, tagged unions, exhaustive matching, schema validation libraries.

## Folders that say where code goes

**You notice:** new code lands in odd places, or browser code pulls in server code.

Name folders after what they hold and what they may use. An agent that sees `server/` next to `browser/` gets the rule for free. Then enforce it with [import boundaries](static-analysis.md#import-boundaries).

**It misleads you when** the names are vague. `utils`, `helpers`, `common` and `misc` invite anything, so they fill up with everything.

## A pure core

**You notice:** you can't test a pricing rule without a database, a network and a fake clock.

Keep the decisions in plain functions that take values and return values. Keep databases, networks, clocks and randomness in a thin layer around them. Connect the pieces in one place at startup.

The core is then quick to test, and it is the part where [property tests](verification.md#property-tests), [mutation testing](verification.md#mutation-testing) and [proofs](verification.md#proofs) work well.

**Skip it when** the program is mostly glue and there are few decisions to protect.

**Search for:** functional core and imperative shell, ports and adapters, dependency injection, composition root.

## Small files with one job

**You notice:** a file nobody can read in one go, and an agent that edits it without seeing half of it.

Split by responsibility, so that a change usually touches one place. Add a [size limit](static-analysis.md#size-and-complexity-limits) to stop it growing back.

**It misleads you when** the split is only about line count. Cutting a 3,000-line file into `part1`, `part2` and `helpers` makes it harder to follow.

## Clean up old patterns

**You notice:** agents keep using the approach you gave up on last year.

To an agent, the most common pattern looks like the approved one. When you change your mind about a pattern, convert or delete every old copy. Agents are good at this kind of large, dull change.

Stop new cases first, then clean up the old ones. In the other order, they grow back while you work.

**It misleads you when** a migration stops at 80%. Now there are two patterns, and the agent has to guess.

## Data that can't change underneath you

**You notice:** a value is right in one place and wrong in another, and nobody can say who changed it.

Make shared data read-only by default. To change it, make a new copy.

**It misleads you when** only the outer layer is locked. A read-only object holding an ordinary list can still have its list changed.

**Search for:** immutable or frozen data types, read-only types, persistent collections.

## Safe with the outside world

**You notice:** a slow service freezes everything, or a retry charges someone twice.

Decide these once and build them into the [one right way](#one-right-way):

- **Timeouts** on every outside call.
- **Limits** on retries and on how much runs at once.
- **Repeat-safe actions**, so doing it twice has the same effect as doing it once.
- **Clear owners** for database transactions and long-running tasks.
- **Permission checks in code**, next to the action they protect.

**Search for:** idempotency keys, exponential backoff, circuit breakers, structured concurrency.

## Quarantine workarounds

**You notice:** hacks for other people's bugs are scattered through your code.

Put each workaround in its own file in one folder. Write down what it works around and when it can go, as a version number or a date. A small check can fail when that day comes.

**Worth it when** you depend on fast-moving libraries.

**It misleads you when** the reason is "temporary" and there is no date.

## Generate the repeated parts

**You notice:** every new screen, endpoint or plugin needs the same six files, and agents forget one.

Write a script or template that creates them. The script gives the same result every time and costs fewer tokens than asking a model to remember.

**Better still,** design the need for the six files away.
