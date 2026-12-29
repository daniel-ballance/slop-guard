# 3. Verification

These techniques show that the software works by running it, or by reasoning about every case. Many used to be too expensive for ordinary projects. Agents have made them much cheaper, so ones you once ruled out may now be worth it.

Climb only as far as the risk deserves. [How far to go](#how-far-to-go) is at the end.

## Let the agent run the real thing

**You notice:** the agent says it works, and it plainly doesn't.

Give the agent a way to start the app and use it like a person would: a browser it can drive, a terminal it can type in, a phone simulator, or a client for your API. Then it can find and fix its own mistakes before you see them. **If you add one thing from this chapter, add this.**

- **Wrap it in a small command**, so each agent doesn't have to work it out again.
- **Write a feature map:** a short list of what the app does and how to get to each part, from the user's point of view.
- **Give it debugging tools too**, such as browser developer tools, logs and a profiler.

**It misleads you when** the agent tests a development version that differs from what you ship, or looks at one happy path. Ask for errors, empty states and small screens too.

**Search for:** Playwright, the Chrome DevTools Protocol, tmux for terminal apps, or simulator automation.

## Example tests

**You notice:** something that used to work has stopped.

You choose an input and state the answer. These are fast and easy to read, and they show what you meant. Add one for every bug you fix, and see it fail on the old code first.

**It misleads you when** the test repeats what the code does, replaces everything with fakes, or never checks the result. See [mutation testing](#mutation-testing).

## Every route

**You notice:** a safety rule holds in the main flow, but not in the side door someone added later.

List every way to do the thing: the page, the API, the import, the background job. Run the same check on each one. For example, a rule that hides passwords should hold for the live request, the retry and the summary written overnight.

**Worth it when** breaking the rule is serious, such as for privacy, permissions or money.

**It misleads you when** a new route isn't on the list. Add [your own rule](static-analysis.md#your-own-rules) that stops new ones until they are.

## Property tests

**You notice:** bugs from inputs nobody thought to try.

Instead of examples, you state something that must always be true, and the tool tries hundreds of inputs to break it. When you split a bill, the parts must add up to the total. Four people sharing 100 passes. The tool finds that two people sharing 1 loses a penny, and it gives you the smallest failing case.

Good things to state:

- Saving and loading gives back the same thing.
- Doing it twice is the same as doing it once.
- Nothing is lost, and the total stays the same.
- It never crashes, whatever the text.

**Worth it when** you have parsers, conversions, money, dates, permissions or anything with many combinations.

**It misleads you when** the inputs are too tame. Check that the hard cases really come up. Also run it once with far more tries than usual, then keep what it finds as an example test.

**Search for:** Hypothesis for Python, fast-check for JavaScript and TypeScript, proptest for Rust, or QuickCheck and its relatives.

## Random sequences

**You notice:** a bug that needs five steps in an unlucky order.

This is property testing for things that change over time. The tool makes up sequences of actions such as add, undo, reconnect and delete. After each step it compares your app with a very simple version of what should be true.

**Worth it when** you have editors, carts, queues, caches, sync or anything with undo.

**Search for:** stateful or model-based testing in your property testing library.

## Fuzzing

**You notice:** real users do things you never would.

Let a program use the software at random and very fast. For an interface, it clicks and types everything while checking that nothing breaks. For an API, it reads the API description and sends strange requests. For a parser, it feeds in broken files. An agent can also explore a build like a curious user, which finds different problems.

**It misleads you when** it never gets past the login page. Check what it reached.

**Search for:** Bombadil for web interfaces, Schemathesis for APIs, or your language's fuzzer.

## Compare two answers

**You notice:** you can't say what the right answer is, but you have two ways to get it.

Run both on the same inputs and compare them: old code and new code during a rewrite, the fast version and the simple one, or two commands that should agree.

**It misleads you when** both sides always say the same thing because the inputs are too easy. Make sure you saw both a yes and a no.

## Break it on purpose

**You notice:** it works until the network drops, someone cancels or two things happen at once.

Cause the failure yourself. Cancel at each step. Kill the other process. Send broken data. Make the disk full or the service slow. Send the same message twice. Have two people save at the same moment. Then check that nothing is half done and that the error shown is the real one.

**Worth it when** you have background work, payments, sync, or more than one process.

**It misleads you when** the test depends on timing. Wait for a condition, never for a number of seconds.

**Search for:** fault injection, chaos testing, race detectors.

## Test what you ship

**You notice:** all tests pass, and the installed app won't start.

Build the real package or container, install it somewhere clean and use it. Also test the things only a release does: upgrading a database that has data in it, restarting without losing anything, and running on the oldest versions you say you support.

## Screens and snapshots

**You notice:** a change to one page quietly breaks another.

Save a picture or a text copy of the output and compare it after each change. Check different screen sizes. Automatic accessibility checks fit well here, because they find missing labels and poor contrast.

**It misleads you when** the agent simply accepts every new snapshot. Someone has to look at the difference.

**Search for:** visual regression testing, snapshot testing, axe for accessibility.

## Performance budgets

**You notice:** everything gets a little slower each week and no single change is to blame.

Pick numbers and fail when they are passed. Counting gives steadier results than timing, so prefer the number of database queries, the size of the download, or what gets loaded at startup. Keep real timings for a quiet machine and compare many runs.

To make something faster, give the agent a profiler and a number to improve. That works far better than "make it faster".

**It misleads you when** the timing varies more than the change you are looking for.

## Logs and traces

**You notice:** something failed and nobody can say what happened.

Record what the software does in a form that people and agents can search. Agents fix bugs much better when they can read what happened. Then test two things: the events you need are there, and passwords and personal data are not. To test the second, send a fake secret through and look for it on the other side.

**Search for:** structured logging, OpenTelemetry, redaction.

## Mutation testing

**You notice:** plenty of tests, high coverage, and bugs still get through.

A tool makes small changes to your code, such as `<` to `<=`, and runs your tests each time. If the tests still pass, they weren't checking that. Coverage tells you a line ran. This tells you whether anyone would notice if it were wrong. It suits tests written by agents, which can look thorough and check little.

**Worth it when** you have a small core of important logic. It is slow, so aim it there and run it at night or on changed code.

**It misleads you when** you chase 100%. Some changes make no real difference. Also count the changes that no test reached, or the score will look better than it is.

**Search for:** Stryker for JavaScript and TypeScript, mutmut for Python, PIT for Java, cargo-mutants for Rust.

## Model checking

**You notice:** a bug that depends on the exact order of events between devices, users or services, and you can't reproduce it.

You write a small description of the system: its states, what can happen, and what must never happen. A tool then tries **every** possible order. If something bad is possible, it shows you the exact steps.

For example: you read a notification on your laptop, but your phone had already checked and was about to show it. Few people would write that test. A model checker finds it in moments.

Writing the description is useful by itself, because it shows whether you and the agent mean the same thing. You decide what must never happen, and the agent can write the notation.

**Worth it when** you have sync, notifications, retries, locks, payments or any process with several actors.

**Skip it when** one user does one thing at a time.

**It misleads you when** the model and the code drift apart. The model proves things about the model. To connect them, replay the model's steps against the real code, and look at the model again when that code changes. It also only covers the sizes you try, such as two devices.

**Search for:** TLA+, Quint, Alloy, P.

## Proofs

**You notice:** a small piece of logic that has to be right for every possible input.

Property tests try many cases. A proof covers all of them. Some tools do this automatically for rules about numbers and logic. Others need the proof written out, which agents are getting better at. Lauren's team used this for the scrolling logic in a list, to rule out flicker.

**Worth it when** you have a tiny, critical, stable piece: money rounding, permissions, layout maths or a clever algorithm.

**Skip it for** almost everything else.

**It misleads you when** you prove the wrong statement, or prove a copy of the code and not the code itself. Read the statement carefully. It is the part only you can judge.

**Search for:** Z3 for automatic solving, CrossHair for Python functions, Lean or Dafny for written proofs, Kani for Rust.

## If your product uses a model

**You notice:** tests that fail at random, cost money or pass because the model was in a good mood.

Use a fake model in ordinary tests, so they check your code. Test the real model separately with a set of scored examples. Enforce permissions in code: a refused action must have no effect, whatever the model says.

## Evidence you can review quickly

**You notice:** you are reading 2,000 lines to answer "does it work?".

Ask for proof made for a person: a short video, before and after pictures, a diagram of the states, a measured number or the failing test that now passes. Look at the behaviour first, and keep careful reading for the risky parts.

**It misleads you when** the evidence comes from an earlier version. It should come from the code you are about to merge.

## How tests lie to you

- They pass on the broken code, because they never reach the case that fails.
- They were skipped, or fewer ran than last week.
- They wait for a number of seconds, so they fail at random and people learn to run them again.
- The code behaves differently when it knows it is being tested.
- They read the source code and check its text, not what it does.

## How far to go

| What you are changing | Usually enough |
| --- | --- |
| A page, a script or some glue | Types, a few examples and a real run |
| Anything with many inputs or steps | Add property tests or random sequences |
| Core rules such as money or permissions | Add mutation testing, and perhaps a proof |
| Several devices, users or services at once | Add breaking it on purpose and model checking |
| Logins, payments, deleting data, migrations | All that fits, and read the change yourself |
