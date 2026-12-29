---
name: slop-guard
description: Make a correction stick by turning it into a design change, a check, a test or one line of guidance. Also reviews a project and suggests which techniques it is missing.
disable-model-invocation: true
---

# Slop Guard

The aim is that nobody has to make the same correction twice. There are two ways to use this skill.

- **After a correction** (the default): make the last correction in this conversation stick. A bug report or a review comment counts too.
- **"What am I missing?"**: look at the project and suggest techniques that would have prevented real trouble.

## The layers

Use the highest layer that catches the mistake.

1. **[Codebase](references/codebase.md):** change the design so the mistake is impossible or the right way is easiest.
2. **[Static analysis](references/static-analysis.md):** catch it without running the code.
3. **[Verification](references/verification.md):** catch it by running the code, or prove it can't happen.
4. **[Context](references/context.md):** write guidance, for things that need judgement.

Layers 1 and 2 work best together: build one right way, then block the others.

The chapters say what each technique is, when to use it and how it can mislead you. The tool names are places to start looking. Work out the details for this project, and check current documentation before you rely on a tool.

## After a correction

1. **Name the kind of mistake** in one sentence, wider than the one example. Say it back to the person if you are unsure. If you can't find a correction, ask which one they mean.
2. **Decide whether it is worth it.** If it won't happen again, just fix it and say so.
3. **Find the other cases before you build.** Test the ones you suspect, because reading alone misleads. They show whether you need a small fix or one shared path.
4. **Pick the highest layer that works**, and read its chapter. Prefer the tools the project already has. Ask before you add a dependency.
5. **Build it.** Any failure message must say what to do instead, because the next agent will read it.
6. **Prove it.** Run it on the code from before the fix and see it fail for the right reason. A missing import, a bad option or a mistake in the test is not a catch. Then see it pass on the fix. If nothing is fixed yet, it should find the problem as it is now. For a design change, show that the old way no longer compiles or is blocked. Guidance can't be proved like this, so say so.
7. **Clean up the other cases** if there are few. If there are many, stop new ones now, report the count and suggest how to clean up the rest.
8. **Make sure it runs without being asked**, in the project's usual check command and in CI.
9. **Report briefly:** the kind of mistake, the layer you chose, the proof, and what you found elsewhere.

## What am I missing?

Only read at this stage. Read all four chapters first, because the person may not know that a technique exists.

1. **Look for trouble that has already happened.** Issues and pull request discussions usually say more than commit messages. Also look at reverts, very large files, copied code, silenced errors and flaky tests. Stop when you have a few patterns with evidence.
2. **See what is already in place.** Read the check command, CI, tool settings and project instructions. Check that the settings cover all the code, and that an agent can run the app by itself.
3. **Suggest three techniques at most.** Prefer ones that would have prevented trouble you found. A basic that is missing, such as a type checker, can take a place without an incident behind it, but say that. For each one, give the evidence, what the technique is in plain words, what it costs, and the first small step.
4. **Name about five others you ruled out**, with a short reason for each, so the person learns what else exists.
5. **Recommend where to start and let them choose.** Then add one at a time. Prove each check as above. A technique that finds unknown problems, such as fuzzing or mutation testing, proves itself by finding one that you already know about.

## Always

- Don't loosen a check, skip a test or raise a limit to get a pass. If a check is wrong, say so and ask.
- If a rule flags good code, narrow the rule. Don't collect exceptions.
- Suggest removing checks and guidance that no longer earn their place.
