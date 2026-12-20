# Fettle — agent instructions (repo and exe: SpaceFlex)

Single-file CustomTkinter PC optimizer. All code lives in `spaceflex.py`; `release.py`
builds and publishes it. The product name is **Fettle** ("PRECISION SYSTEM TUNING").

## Brand and design system

- Use `APP_NAME` for user-facing product copy instead of hardcoding Fettle. A full rename
  also changes `APP_TAGLINE`, the mark in `make_icon.py`, tests and docs, so it is not a
  one-line change. `release.py` derives release titles/notes from `APP_NAME`; only the
  uploaded asset name stays `SpaceFlex.exe`.
- **Legacy SpaceFlex names stay on purpose**: the repo, `SpaceFlex.spec`, `SpaceFlex.exe`,
  `dist/SpaceFlex.exe`, `%APPDATA%\SpaceFlex`, `HKCU\Software\SpaceFlex`, the Run-key value,
  the single-instance mutex and the power-plan marker. The updater replaces `SpaceFlex.exe` in place, and existing
  settings, licences, trial anchors and applied power plans must survive. Never "finish" the
  rebrand by renaming those paths; ask first if a change seems to need it.
- Visual system (supersedes the old `spaceflex-builder` palette/radius note): Segoe UI for
  the interface, Consolas only for dense numeric tables; near-black
  `BG`/`PANEL`; 10px card radius, 6px controls; one ember accent (`ACCENT`) with steel `LINE2`
  as the only secondary. Use `panel()`, `head()`, `button()`, `field()`, `Toggle`, `SegBar`,
  `Graph`, `Meter` and the existing palette constants rather than new colours.

## One repo, one chat, a team of agents

**The `parallel-worktree` skill is retired.** Ignore its cached description and any cached
copy: this chat edits the main checkout. The live contract is
`.agents/skills/spaceflex-team/SKILL.md`.

- Source of truth: `https://github.com/reidbiddy/spaceflex`, default branch `main`.
- Fettle work runs in **one Freebuff chat**. That chat coordinates the whole task and
  spawns specialist subagents inside itself; do not open a separate chat per task.
- The checkout stays on `main`; do not make ad-hoc copies or cloned folders, and never use
  the Downloads junction as a chat folder.
- Subagents share that checkout. Give each one a disjoint file scope, say what it must not
  touch, and leave commits and the final verification with the coordinator.
- The roster is `.agents/team/ROSTER.md`; read it before dispatching. Each role file there
  is the brief for one `freebuff-projects-subagent`.
- A rare second chat needs **Worktree** mode, because Local mode is this chat's shared
  checkout. One chat = one checkout is the normal shape now.
- Version lives in `APP_VERSION` in `spaceflex.py`; the latest published tag is on GitHub.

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

## Dispatching the team

`.agents/team/ROSTER.md` is the single source for the roster, the dispatch rules and the
brief template; read it before spawning. The project skill
`.agents/skills/spaceflex-team/SKILL.md` points there too. This chat spawns a fixed agent
set, not repository agent definitions, so a role is a brief handed to
`freebuff-projects-subagent`, not a `.ts` file.

Only the coordinator stages, commits, pushes or publishes. No subagent changes
`LICENSE_CONFIG`, ships a secret, or runs a release. Project skills load at session start,
so pass role file paths in this session.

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
- Fake-product licence-gate build: use `tools/licence_gate_test.py`; the blocked/allowed
  commands and PASS/FAIL checklist are in `.agents/team/security.md`. Never hand-edit
  `LICENSE_CONFIG` for a test.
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
