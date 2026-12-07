---
name: parallel-worktree
description: Use when another SpaceFlex chat may be active, or when starting work in this repo. Confirms this chat has its own git worktree and one declared task before editing, and stops work in the shared main checkout.
metadata:
  category: collaboration
---

# Parallel worktree guard

Use this before editing when more than one SpaceFlex chat may be running.

## Check the checkout

Run these from the project root:

```bash
git rev-parse --show-toplevel
git rev-parse --path-format=absolute --git-dir
git rev-parse --path-format=absolute --git-common-dir
git worktree list
```

- If the two absolute paths are **different**, this is a linked worktree: it has its own
  checkout and branch. Continue.
- If they are the **same**, this is the shared main checkout. Stop before editing and ask
  the user to switch this chat to Worktree mode. The main checkout is integration-only;
  do not do task edits there.
- A branch badge that says `main` is not proof of Worktree mode. In the shared checkout
  that is the branch; a Worktree chat must show a linked entry in `git worktree list` on a
  different branch.
- Never use the Downloads junction as a chat folder.

## Declare one task

State in one sentence the task and the files or functions this chat owns. Keep it to one
task per chat. If the request spans another task, stop and hand it back rather than
widening this one.

## Stay in this worktree

Work only with paths inside this checkout. Never edit, delete, copy into, or reset another
worktree or the main checkout. If a change requires another checkout's file, stop.

Commit on this worktree's branch. Merge or review through Git; a merge conflict is the
remaining boundary after file isolation. Worktrees prevent file overwrites, not two chats
choosing the same task, so do not assume a worktree makes duplicate work safe.
