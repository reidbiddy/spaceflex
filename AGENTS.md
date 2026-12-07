# SpaceFlex — agent instructions

Single-file CustomTkinter PC optimizer. All code lives in `spaceflex.py` (~4,200 lines);
`release.py` builds and publishes it.

## One repo, one main checkout, one worktree per chat

- Source of truth: `https://github.com/reidbiddy/spaceflex`, default branch `main`.
- Keep the main checkout on `main` for integration and releases. Do not make ad-hoc
  copies or cloned folders; Freebuff Desktop's Worktree runtime is the supported way to
  run several chats against this repo.
- A Freebuff worktree is a real Git checkout on its own branch. Treat it as a chat's
  workspace, not a second source of truth: commit there and merge through Git. Never copy
  files between worktrees, and never use the Downloads junction as a chat folder.
- Version lives in `APP_VERSION` in `spaceflex.py`. Current release: 2.9.5.

## `C:\Users\retro\Downloads\spaceflex` is a junction, not a copy

That path is a Windows **directory junction** to this checkout — the same directory, the
same `.git`, the same `dist/`. Do not treat it as a second working copy: never copy files
between the two paths, never clone into it, never "reconcile" them with git, and never
run a release from one while editing in the other. Edits through either path are the same
files.

Removing the junction only unlinks the name; the real files stay in the project folder.
Verified on this machine against a throwaway target: `rm -rf <junction>`, `cmd /c rmdir
"<junction>"` and PowerShell `Remove-Item -Recurse` each removed the link and left the
target's contents intact. Prefer `cmd /c rmdir "C:\Users\retro\Downloads\spaceflex"`
with no trailing separator, and never delete *through* the junction to clean up the
checkout.

## Parallel chats: use Freebuff's worktrees, not a claim ledger

Freebuff Desktop scopes each concurrent chat to its own git worktree when this git-root
project is opened in **Worktree** mode: each tab gets its own checkout and branch, so two
agents do not edit the same file at once. That is a working-directory scope, not an OS
sandbox: a shell command can still reach another path.

A custom claim ledger was tried here and removed. The built-in Mission/AUTO-RUN judge
cannot be deterministically wired to a repo script from this checkout: it chooses the next
prompt from the chat's transcript and the names of tools it called, not from repo files.
The project skill at `.agents/skills/parallel-worktree/SKILL.md` is the soft lever; Mission
may load it, but nothing forces the judge to.

- One tab = one task. Give every tab a distinct goal and files. Worktrees prevent file
  overwrites; they do not prevent two tabs doing the same task, and they do not prevent a
  semantic merge conflict in the same function. Review before merging.
- Every parallel chat must run in **Worktree** mode, not **Local**. Local is the single
  shared checkout: two local chats overwrite each other. If the runtime selector is not
  visible or the folder is not a Git root, fix that before starting the second chat.
- Check before editing: `git rev-parse --path-format=absolute --git-dir` and
  `git rev-parse --path-format=absolute --git-common-dir`. Equal paths mean the main
  checkout; stop if another chat may be active.
- Keep the main checkout clean for integration. Worktree chats commit on their branches;
  merge or open a PR after review. Run releases from main only after those merges.
- A single chat may use Local only when the user confirms no other chat is touching this
  checkout. Run `git status --short` first; uncommitted files you did not make belong to
  another workspace, so stop rather than edit around them.
- Never overwrite or delete another worktree's files or the Downloads junction. Resolve
  merge conflicts in Git.

## Build

```
python release.py --dry-run     # build only: no bump, no publish
```

- Use the no-version form. `python release.py 3.0.0 --dry-run` rewrites `APP_VERSION`
  to 3.0.0 before building and leaves it there; `--dry-run` does not restore it.
- Produces `dist/SpaceFlex.exe` (onefile, windowed) from the tracked `SpaceFlex.spec`.
- The build **requires `spaceflex.ico`**: both `release.py` and the spec exit with the
  missing path rather than silently building an unbranded exe.
- Build from the spec, never by handing PyInstaller `spaceflex.py` — that rewrites the
  spec with this machine's absolute paths.

## Release

```
python release.py               # from main: bump patch, build, commit, push, gh release
python release.py 3.0.0         # explicit version
```

- The bump is committed to `spaceflex.py` and pushed **before** the release is created,
  and `commit_bump()` refuses to run off the default branch — the version must land on
  `main`. A push git rejects stops the run before anything is tagged or uploaded.
- `gh` must be signed in (`gh auth status`); `release.py` finds `gh.exe` in
  `C:\Program Files\GitHub CLI` even when it is not on `PATH`.
- Publish only when the user asks. A real release reaches every install: the app's
  updater reads `releases/latest` and takes the first `.exe` asset, so the release must
  carry an `.exe` (`release.py` uploads `SpaceFlex.exe`).
- **There is no CI publisher.** A tag-triggered GitHub Actions workflow was removed on
  purpose; do not reintroduce one without also removing `release.py`'s `gh release`
  upload, or two builds race for the same tag.

## Editing rules that have already bitten us

- **Tk thread safety:** never run `psutil.process_iter`, `subprocess`, `powercfg` or
  `winreg` work on the Tk thread. Use the worker + `self.safe_after(...)` pattern; see
  `background_scan()` with its generation counters and `_scan_busy` bookkeeping.
  `safe_after()` returns False when the window is gone — callers that set state must
  undo it on False.
- Long scans must not pile up: `background_scan(..., skip_if_busy=True)` for the 2-second
  tick, and every "SCANNING…" state needs a path back to a populated or empty state.
- Report only confirmed effects: `close_processes()` counts processes verified exited by
  `psutil.wait_procs`, and `_bg_close()` re-checks a pid's name before killing it.
- Licensing: blank `LICENSE_CONFIG["product_id"]`/`product_permalink` means the app runs
  as an unrestricted developer build; filling them activates the premium gate. Only one
  of those is intended per release — ask before changing them.

## Verifying changes

- `python -m py_compile spaceflex.py` always.
- Run the tests before a commit: `for f in test_*.py; do python "$f"; done` — each module is
  a standalone `unittest` runner, and all of them must pass. They fake the registry, the
  power plan, the process table and the network, so they are safe on a working machine.
- `python release.py --dry-run` for anything touching the build, then check the exe:
  `pefile` reporting 7 `RT_ICON` entries and `spaceflex.ico` present in the bundle.
- A GUI smoke test needs a real `mainloop()`. Driving the app with `update()` in a loop
  drops worker `after()` callbacks and makes async pages look stuck when they are fine.
- Do **not** exercise `boost()`, `activate()`, CLOSE SELECTED or a RESTORE of real prior
  state in automated tests: they change the user's power plan, registry and processes.
- The exe is windowed and silent on errors. Run `python spaceflex.py` when you need
  tracebacks.
