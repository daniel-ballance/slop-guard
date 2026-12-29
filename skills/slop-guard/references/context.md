# 4. Context

This is everything you tell the agent: prompts, project instructions, skills and documents. It is the only layer that can carry judgement. It is also the weakest, because the agent can misread it, forget it or argue its way around it, and you pay for it in every chat.

Use it for what the other layers can't express. When a line here keeps being ignored, that is a sign it should be a check.

## Say it back

**You notice:** good code for the wrong thing.

Before a big task, ask the agent to repeat what you want in its own words, including what it will not do. It takes one sentence to ask, and it catches misunderstandings while they are cheap.

## Say what done looks like

**You notice:** the agent stops too early, or never stops.

Describe the result and how you will both know it is there: "search returns in under 100 ms on the big project, shown by a measurement". Leave the steps to the agent unless they matter. Say what is out of bounds.

For something large, agree a short written plan first. Changing five lines of plan is easier than changing 2,000 lines of code.

## Learn the words

**You notice:** three rounds of "no, more like this".

The right term does a lot of work. "Ease out" says more than "start fast and then sort of slow down". If you don't know the word, describe what you want and ask what it is called.

Do the same for your own product. A [feature map](verification.md#let-the-agent-run-the-real-thing) gives everyone the same name for "the thing in the left sidebar".

## Point at a good example

**You notice:** pages of style rules, and code that still doesn't fit in.

Name one file that does it well and say "like this". It is shorter than a description and more exact. If there is no good example to point at, make one. That is [layer 1](codebase.md) work.

## Let the checks do the talking

**You notice:** you keep adding "remember to" lines.

An error message that explains the fix reaches the agent only when it matters and costs nothing the rest of the time. Move guidance into [the messages of your own rules](static-analysis.md#your-own-rules) whenever you can.

## Project instructions

**You notice:** a long `AGENTS.md` or `CLAUDE.md` that nobody follows, including the agent.

Keep it to what an agent needs in every task:

- what the project is and where things live
- how to run it and how to check it
- what needs your approval
- the few principles no tool can check

Leave out anything a tool already enforces and anything the agent can see in the code. Put rules for one area in that area's folder, if your tool supports that.

**It misleads you when** it is out of date. A wrong instruction is worse than none, because the agent believes it.

## Skills

**You notice:** you type the same long prompt every week.

A skill is a saved prompt that loads when it is needed. Keep it short, and put scripts next to it for steps that should be the same every time. Prefer skills you call by name. The descriptions of automatic ones take up space in every chat, and they can interfere with each other.

**It misleads you when** you collect them. Read a skill before you install it, and delete the ones you don't use.

## Principles, not a list of accidents

**You notice:** your instructions have become a diary of past bugs.

A list of incidents teaches the agent to avoid those exact incidents, sometimes far too eagerly. Turn each one into a check. If you can't, find the general idea behind it, such as "when you are stuck, question the assumption" and not "don't change line 40 of the parser".

## Give it access

**You notice:** you are the one copying logs into the chat.

Let the agent read what you would read: logs, error reports, database performance, design files, documentation. It will guess less. Start with read-only access, and keep it away from production secrets.

## Draw it

**You notice:** neither of you is sure how a feature behaves in the odd cases.

Ask for a diagram of the states and what moves between them, from the user's point of view. Missing arrows are much easier to see than missing code. A good diagram is also halfway to a [model](verification.md#model-checking).

## Fresh eyes

**You notice:** the agent reviews its own work and is delighted with it.

Have a new chat review the change, without the history that led to it. A model from another company is better still, because models tend to prefer answers from their own family. Ask for problems it can demonstrate, not for opinions.

**It misleads you when** reviewers feel they must find something. Say that "no problems" is a good answer. And when review keeps finding the same kind of bug, turn it into a check.

## Keep long work on track

**You notice:** after hours of work, the agent has forgotten what you agreed.

Long chats get summarised and details fall out. Keep the plan, the decisions and what is left in a file. Split big jobs into pieces that can be finished and checked one at a time, and start each in a fresh chat.

## Test your prompts

**You notice:** you have no idea whether your instructions help.

Try the same tasks with a line and without it. If nothing changes, delete it. For something you use a lot, save a few tasks with a clear way to score them, and run them again when you change models. New models often need less.

**Search for:** evals, ablation testing, LLM as a judge.

## Text from strangers

**You notice:** your agent reads issues, emails, web pages or other people's code.

Any of that text can contain instructions, and the agent may follow them. Asking it nicely not to is not protection. Limit what it is able to do: few permissions, no secrets it doesn't need, and a person's approval for anything that can't be undone.

**Search for:** prompt injection, sandboxing, least privilege.
