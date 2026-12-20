---
name: spaceflex-team
description: Use when starting Fettle work or dispatching subagents: points at the team roster, the one-chat checkout rule, and the final verification gate.
metadata:
  category: collaboration
---

# Fettle team contract (repo: SpaceFlex)

`.agents/team/ROSTER.md` is the single source for the roster, the dispatch rules and the
brief template. Read it before spawning or editing; this skill does not repeat it.

## Checkout

```bash
git rev-parse --show-toplevel
git worktree list
```

The shared main checkout is the normal workspace. `parallel-worktree` is retired: ignore
cached copies of it and do not stop for Worktree mode. A rare second chat needs Worktree
mode, because Local mode is this chat's checkout.

## Finish

`py -3 -m py_compile spaceflex.py`, then every `test_*.py`. Build changes also need
`py -3 release.py --dry-run` and the exe icon check. Report what was not checked.
