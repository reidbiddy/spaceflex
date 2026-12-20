# Fettle agent team (repo: SpaceFlex)

One chat coordinates; specialists take slices of it. This file is the contract the
coordinator reads before every dispatch.

## Why briefs instead of `.agents/*.ts`

This chat spawns from a fixed agent set (`freebuff-projects-subagent`, `researcher-web`,
`freebuff-auditor`); repository agent-definition files are a CLI and SDK feature it cannot
spawn. A Fettle role is therefore a brief in this folder plus the `spaceflex-team`
project skill, not a TypeScript agent file. One source of truth: the file the coordinator
pastes into a spawn prompt is the same file a future session reads before dispatching.

Project skills load at session start, so a skill created mid-session is not in the current
list. Pass role file paths in a brief; never tell a subagent to load a skill by name and
assume it resolves.

First-pass findings live in `.agents/team/BACKLOG.md`; the role files stay stable and point
there.

## Roster

| Role | Brief | Edits code? | Owns |
|---|---|---|---|
| Security | `security.md` | only when asked | license and tamper surface, updater trust, secrets, build hardening |
| Performance | `performance.md` | only in its slice | Tk thread safety, scan cost, startup time, idle RAM |
| QA | `qa.md` | tests only | repro, regression tests, build and exe checks |
| Builder | account skill `spaceflex-builder` | yes | feature slices and fixes |
| Release | account skill `spaceflex-release` | version only | bump, build, publish through `release.py` |
| Ideas | account skill `spaceflex-ideas` | no | feature ranking against real constraints |
| Auditor | built-in `freebuff-auditor` | no | demanding review of a finished change |
| Researcher | built-in `researcher-web` | no | outside facts and docs |

## Existing agent skills

The builder, release, ideas and auditor agents already exist as account skills. They are
available in this chat without a file copy: the coordinator loads one with
`cloud_read_skill` and puts its steps in the brief, so a subagent never has to resolve a
skill by name.

- `spaceflex-builder` - feature and fix conventions; the coordinator usually applies it
  directly.
- `spaceflex-release` - the build and publish checklist; only when the user asks.
- `spaceflex-ideas` - ranked feature proposals; proposes and critiques, does not edit.
- `spaceflex-auditor` - the release-blocker review checklist; the built-in
  `freebuff-auditor` is the agent that runs it.

Availability is not execution: builder and auditor run on most tasks; release and ideas run
only when their trigger is hit.

## When to spawn

- **Security**: any change to licensing, the updater, config files, secrets or a release.
- **Performance**: any change to a scan, worker, timer, startup path or page refresh.
- **QA**: before committing a behavior change, after any bug fix, and always for the money
  path.
- **Builder**: any feature or fix that changes `spaceflex.py`; usually the coordinator
  itself, or a subagent when the slice is independent.
- **Release**: only when the user asks to build or publish; the checklist comes from
  `spaceflex-release` and the coordinator still runs the commands.
- **Ideas**: when the user asks what to build next, or whether an idea is worth it.
- **Auditor**: after a finished change, one at a time, before the coordinator reports done.

## Dispatch rules

1. **One coordinator.** Only this chat stages, commits, pushes or publishes. Subagents report
   back to it.
2. **One owner per file.** Two agents never edit the same file, and never the same function,
   even in different files.
3. **Read-only in parallel, writes mostly serial.** Security, performance and QA reviews may
   run together; two writing agents need truly disjoint scopes.
4. **Every brief names:** the role file to read, the task, the files it owns, what it must not
   touch, the check it must run, and the report shape.
5. **The coordinator's gate.** `py -3 -m py_compile spaceflex.py` and every `test_*.py` on the
   merged tree, after the last subagent stops. Build changes also get `release.py --dry-run`
   and the icon check.
6. **Hard stops for every role.** No secrets in the repo or the exe; no `LICENSE_CONFIG`
   value changes; no push, release or publish; no real power-plan, registry or process
   changes in tests.
7. **Foreign edits are not yours.** Uncommitted files from an earlier chat stay untouched:
   review them with the owner, then commit or discard deliberately. Never silently drop
   someone else's work.

## Brief template

```
Read .agents/team/<role>.md first and follow it. Ignore the retired `parallel-worktree`
skill if it resolves; that is stale session cache, and this chat edits the main checkout.
Task: <one sentence>
You own: <files and functions>
Do not touch: <files, functions, other agents' work>
Check before you report: <command or test>
Report: findings, changes, checks run, what you could not check.
```

Those first two lines go verbatim into every dispatch. Writing the retired stub did not
clear the running session's skill cache.
