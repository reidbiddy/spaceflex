# SpaceFlex — agent instructions

Single-file CustomTkinter PC optimizer. All code lives in `spaceflex.py` (~4,200 lines);
`release.py` builds and publishes it.

## One repo, one working copy

- Source of truth: `https://github.com/reidbiddy/spaceflex`, default branch `main`.
- Work in a single clone of that repo. Do not keep parallel copies or re-created
  histories; pull before you start and push what you commit. If two folders exist,
  `git status` in both and reconcile before touching code — divergent clones have
  already caused "which build am I running" confusion here.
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

## Parallel agent chats: one claim per workstream

Several chats can work in this checkout at once. They must not pick the same workstream:
two agents editing one function overwrite each other, and the tests then describe a state
neither agent wrote. `agent_coord.py` is the arbiter; `agent_tasks.json` is the shared
board and `.agent-claims.json` is the local ledger (ignored by git).

- Start new work with `python agent_coord.py next --agent <chat-label>`. It atomically
  claims one open workstream that does not overlap any live claim, and prints the exact
  prompt to follow. An auto-prompt generator must call this per chat with a fresh label
  (its chat id) and paste only the returned prompt; never send one generic prompt to two
  chats. `next` refuses a label that already holds work unless you add `--resume` for the
  same chat, so a reused label cannot hand two chats the same assignment.
- If the request does not fit an area on the board, register it first with
  `python agent_coord.py add <id> --title ... --goal ... --files a,b [--symbols ...]
  [--verify ...]`, then claim it. `claim` prints the same full assignment prompt as
  `next`, so a chat that knows its area takes `claim` instead of next's first queue item.
  Do not squeeze a different area's files into a task. `add` is the only command that
  writes the board without a claim; it appends one workstream and never edits source.
- A workstream whose files already have uncommitted changes is refused (or skipped by
  `next`): those edits may belong to another chat. `--allow-dirty` adopts them only when
  the chat knows they are its own.
- To resume work you already hold, run `python agent_coord.py claim <workstream> --agent
  <chat-label>`. Before editing and before committing, run `python agent_coord.py check
  <workstream> --agent <chat-label>`; a missing claim means stop, not force.
- Long runs need `python agent_coord.py heartbeat <workstream> --agent <chat-label>`
  at least hourly; claims expire after 90 minutes without one, so a dead chat cannot
  block a workstream.
- Edit only the files and functions listed in your claim. A chat holds one claim at a
  time; release it before taking another. `spaceflex.py` is the one file two chats may
  share, and only when both claims name different functions; every other file is
  exclusive. In `spaceflex.py` use targeted replacements only, never a whole-file rewrite,
  because another chat may hold different functions in it. A workstream that creates new
  `spaceflex.py` functions declares no functions and owns the whole file, so it runs
  alone. If a change needs something outside the scope, stop and release instead of
  widening it.
- Before claiming, run `git status --short`: files already modified without a claim are
  another chat's live work. Pick a different workstream rather than editing around them.
- Finish with `python agent_coord.py release <workstream> --agent <chat-label> --done`.
  Release without `--done` hands the workstream back open.
- When no workstream is available, report that and stop. Do not invent a duplicate task
  another chat may already own; add or reorder areas in `agent_tasks.json` deliberately.

The tool is stdlib-only, never edits source, and is safe to run on a working machine.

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
