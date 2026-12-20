# Fettle (SpaceFlex repo) — next-version plan

Three features, ranked by value-to-risk, mapped to the functions they touch. Written for a
builder agent working in this checkout.

Baseline: `APP_VERSION` is **2.9.5** in `spaceflex.py`, and AGENTS.md agrees. All line
numbers drift; the function names are the contract.

## Build order

**1 → 2 → 3.** Idea 1 is self-contained (one page, registry only, no new thread). Idea 2 changes
what `restore()` reads, and idea 3 plugs into it. Idea 3 is the only one that changes the system
without a click, so it lands last, on a working journal.

Constraints that apply to all three: stdlib + `psutil` + `customtkinter` + `Pillow` only, no
backend, no telemetry, network stays limited to Gumroad + GitHub releases, reversible and
confirmed, honest numbers. Never run `psutil.process_iter`, `subprocess`, `powercfg` or
`winreg` work on the Tk thread — worker + `safe_after()`.

## Status

- **Idea 1 — per-app GPU preference: IMPLEMENTED on `main`**, not released.
  Helpers `gpu_pref_target()` / `gpu_pref_is_high()` / `gpu_pref_set()` / `_gpu_prefs()` next to
  `gpu_name()`; `set_profile_gpu()` / `_gpu_pref_worker()` / `_gpu_pref_done()` in `App`;
  profile key `"gpu"`; re-asserted in `_boost()` at launch. `gpu_pref_target()` refuses a
  known launcher (`LAUNCHER_EXES`, derived from `STOPPABLE`'s `LAUNCHER` group), so pointing
  the setting at `steam.exe` is refused instead of written as a value that never reaches the
  game.
- **Idea 2 — persisted undo journal: IMPLEMENTED on `main`**, not released. Module:
  `load_journal()` / `save_journal()` (atomic) / `journal_add()` / `journal_items_done()`;
  `App`: `check_pending_undo()` → `background_scan("undo")` → `_pending_undo_done()`,
  `undo_last_session()`, `undo_badge()`, bottom-bar `undo_lbl`. `start_boost()` writes the record
  before the worker starts; `_restore_worker()` settles it per restored kind.
- **Idea 3 — self-firing profiles: IMPLEMENTED on `main`**, not released. Per-profile
  `"auto"` plus a `WATCH FOR GAMES` master switch at `settings["profiles"]["watch"]`;
  `App.watch_games()` polls image names on one daemon thread, `_poll_names()` reads an exe only for
  names that matched, and `_watch_poll()` decides on the Tk thread: two consecutive sightings, one
  profile per poll, and whatever is already running at startup is the baseline, never a launch.
  `auto_activate()` hard-codes `close=[]` and `launch=None`; gated on `access != "expired"`.

---

## Idea 1 — Per-app GPU preference (PROFILES)

**What it is.** A per-profile toggle that points one game at the high-performance GPU using the
same Windows setting as Settings → Display → Graphics:
`HKCU\Software\Microsoft\DirectX\UserGpuPreferences`, `REG_SZ`, value **name = the full .exe
path**, data `GpuPreference=2;` (high) or `GpuPreference=1;` (power saving). No admin, applies on
the game's next launch, apps may override it.

**Design decision.** This is a *persistent Windows preference*, not a session tweak. It is
written when you toggle it, OFF deletes the value (= "let Windows decide"), and it is **never**
touched by RESTORE or the idea-2 journal. That is what keeps idea 1 independent.

**Where it lives.**

| Piece | Location |
|---|---|
| `GPUPREF_KEY`, `GPU_HIGH` | next to `GPU_BASIC` |
| `gpu_pref_exe(path)` | any existing `.exe` → absolute path, else `""`; the read/delete side |
| `gpu_pref_target(path)` | `gpu_pref_exe` plus a refused launcher; the write side |
| `gpu_pref_resolve(path, on)` | one owner for "refuse ON, still resolve OFF" |
| `gpu_pref_refusal(path)` | the message both the toggle and SAVE PROFILE show, or `""` |
| `_gpu_prefs()` | `{normcase(path): (stored name, data)}`, tolerant of a missing key |
| `gpu_pref_is_high(exe)` | True when Windows is set to high performance |
| `gpu_pref_set(exe, on)` | writes the high value, or deletes it when `on` is False; True only after read-back |
| `pg_profiles()` | `self.pf_gpu = self._toggle_row(p, "... (game .exe only)", on=False)` |
| `save_profile()` | profile key `"gpu": bool`, cleared (with the same message) when the path cannot take it |
| `render_profiles()` | `GPU HIGH` badge read from the registry on a worker (`background_scan("gpupref")`), `GPU NOT SET` when Windows no longer holds it, `GPU ?` when unreadable |
| `_boost()` | re-asserts the pref before the game starts, reports it in the status line |

**What could break**

- **Path identity is the whole feature.** The value name *is* the path Windows sees. A shortcut
  or a launcher keys the launcher, not the game, and silently does nothing — hence
  `gpu_pref_target()` rejects anything that is not an existing `.exe`, and the toggle refuses to
  turn on without one. "Is an existing .exe" was not enough on its own: `steam.exe` and
  `battle.net.exe` are real files, so `gpu_pref_target()` also refuses the launchers the app
  already knows (`LAUNCHER_EXES`, from `STOPPABLE`'s `LAUNCHER` group).
- **Duplicate rows** in Windows Settings → Graphics when the same path is stored with different
  case. `gpu_pref_set()` reuses the spelling Windows already has before creating a value.
- **Older profiles have no `"gpu"` key** — always read with `.get`.
- **Hybrid laptops:** `gpu_names()` can report only the iGPU while the dGPU is asleep; the UI
  must never name an adapter. "High performance" is a policy, not a device.
- **Delete, never write `GpuPreference=0;`.**
- **No effect on an already-running game**, and a game that re-execs a child process has its own
  entry. The toggle's help text says "applies next launch".
- `winreg` is `None` when the import fails — guard, don't raise (note `set_startup()` does not,
  and that is pre-existing).

**Smallest test.** Toggle HIGH for a portable `.exe`; `reg query "HKCU\Software\Microsoft\DirectX\UserGpuPreferences"`
shows the exact path with `GpuPreference=2;`; it appears in Settings → Graphics; toggle OFF →
value gone; toggle on/off twice → still exactly one value.

**Effort M · Risk low-med · Premium: inherits PROFILES.**

---

## Idea 2 — Persisted undo journal (GAME MODE + startup)

**The bug it fixes.** `__init__` sets `self.prev_plan`, `self.prev_game_mode`, `self._gm_saved`;
`start_boost()` fills them on the main thread and `restore()` consumes them. Kill the process
after ACTIVATE — or let the self-updater's relaunch do it — and the High Performance plan stays
on with no RESTORE anywhere in the app.

**Where it lives.**

| Piece | Location |
|---|---|
| `JOURNAL_FILE = os.path.join(CONFIG_DIR, "journal.json")` | beside `PROFILE_FILE` |
| `load_journal()` / `save_journal(entries)` | load swallows everything like `load_profiles`; save writes `journal.tmp` then `os.replace` (the existing savers truncate-then-write and would lose undo data on a crash) |
| Entry | `{"id", "ts", "app", "items": [{"kind", "was", "to"}]}` — an entry exists only while work is pending |
| `record_change(items)` | called from `start_boost()` **before** the thread starts — intent recorded on the main thread, exactly like today |
| `restore()` | built from the newest entry; keeps the `RESTORED X \| COULD NOT RESTORE Y` message contract |
| Startup affordance | in `__init__` after `show("OVERVIEW")`: a clickable bottom-bar line (same pattern as `upd_lbl`) when an unrestored entry exists **and** the live value still equals what we set **and** differs from `was` |

**What could break**

- **Two sources of truth** (`prev_plan` in memory vs the file) → drift. Make the fields a cache of
  the newest entry; every write goes through `record_change()`.
- **Restoring a value the user changed deliberately afterwards.** Compare against `was`: the
  offer only appears when the machine is not where it started. `set_high_performance()` can
  activate a *duplicated* scheme whose GUID differs from `HIGH_PERF`, so a recorded `to` guid for
  the power plan cannot be trusted; `game_mode` keeps its exact `to`. Never auto-restore on
  launch — a silent plan change at startup is indistinguishable from malware.
- **Journal write failure** (AV lock, full disk) must not block ACTIVATE; proceed and say "UNDO
  WILL NOT SURVIVE A RESTART".
- **Schema drift:** unknown `kind` values are ignored, never raised.
- **No single-instance guard exists** (the updater relaunches; `--minimized` can start a second
  copy). Keep the newest ~5 entries, merge on load, never blindly clear the file.
- **Gating:** undo must work for trial/expired users. `show()` redirects premium pages to LICENSE;
  the undo affordance must not go through that path. Restore is reversal, not a premium feature.
- Prune entries older than ~7 days and delete the file when everything in it is restored.

**Smallest test.** ACTIVATE with a plan change → kill `SpaceFlex.exe` → relaunch → bar offers
undo → click → `powercfg /getactivescheme` shows the original GUID and `journal.json` is gone.
Second run: change the plan yourself after activating, relaunch → **no** offer.

**Effort S–M · Risk low · Premium: free deliberately.**

---

## Idea 3 — Self-firing profiles (PROFILES)

**What it is.** A profile applies itself when its game starts, instead of waiting for LAUNCH.

**Where it lives.**

| Piece | Location |
|---|---|
| `"auto": bool` per profile | `save_profile()`; read with `pf.get("auto")` |
| `WATCH FOR GAMES` master toggle | persisted at `self.settings["profiles"]["watch"]` |
| `watch_games()` | one daemon thread from `__init__`: `sleep(4)`, then `{p.info["name"].lower() for p in psutil.process_iter(["name"])}` — one attribute, no `exe` on the hot path |
| Matching | exact image-name equality; **two consecutive polls** before firing so a spawn-and-exit launcher cannot trigger it |
| `auto_activate(pf)` | `start_boost(pf["plan"], pf["gamemode"], [], None, pf["process"] if pf["boost"] else None)` — empty close list, `launch=None` |
| One-shot | `self._auto_fired` per profile, reset when the process disappears |
| Gate | watcher checks `self.access != "expired"` and the master toggle |
| UI | `AUTO` badge in `render_profiles`; results through `self.notify()` (label, never a dialog) |

**What could break**

- **Auto-closing apps with no click is unacceptable.** `_boost()` calls `close_processes` and
  `os.startfile(launch)`. Reusing the normal path means a game that crashes on start is
  **relaunched forever**. `auto_activate` hard-codes `[]` and `None` — with a comment.
- **Generic process names:** `TEMPLATES` maps Minecraft to `javaw.exe`, which fires on every Java
  tool. When `pf["path"]` exists, compare `psutil.Process.exe()` too (`AccessDenied` → fall back
  to name and flag "GENERIC NAME — CONFIRM THE GAME PATH" in the UI).
- **Firing on top of a manual ACTIVATE:** `start_boost` only records `prev_plan` when it is empty
  (`if plan and not self.prev_plan`), so the pre-activation state is preserved — the journal must
  record the *first* `was`, not a second entry.
- **Tk thread safety:** the watcher never touches a widget; `safe_after()` returns `False` when
  the window is gone and there is no state to undo. No `messagebox` from the watcher — a dialog
  stealing focus out of a full-screen game is a bug report.
- **Fullscreen:** `_boost_worker`'s `finally` calls `refresh_apps()` and `refresh_game_state()`,
  rebuilding the GAME MODE list even when another page shows. Cheap today because it is rare; the
  watcher makes it routine. Acceptable, worth a note.
- **Battery:** never infer the plan change — only when the profile's plan toggle is on.
- **Elevated games:** `set_priority` returns 0 with `AccessDenied`; the existing anti-cheat branch
  handles it.
- **Watcher crash:** wrap the loop body in `try/except Exception` + `sleep`, or one `psutil.Error`
  kills auto mode for the session with no message.
- **Old profiles** default `auto` to **off** — auto-firing a profile the user never opted into is
  the worst possible first impression.

**Smallest test.** Profile for `notepad.exe`, auto on, plan/gm/boost off → launch it, status shows
one activation within ~10 s; close and relaunch → fires once again; leave it running and restart
Fettle → **no** fire for an already-running process; expired license → no fire.

**Effort M–L · Risk medium · Premium: inherits PROFILES.**

---

## Verification rules for this repo

- `python -m py_compile spaceflex.py` after every change.
- `python release.py --dry-run` for anything touching the build; then check the exe has 7
  `RT_ICON` entries and `spaceflex.ico` in the bundle.
- GUI smoke tests need a real `mainloop()`; driving with `update()` in a loop drops worker
  `after()` callbacks and makes async pages look stuck when they are fine.
- **Do not** exercise `boost()`, `activate()`, CLOSE SELECTED or a RESTORE of real prior state in
  automated tests — they change the user's power plan, registry and processes.
- The exe is windowed and silent on errors: run `python spaceflex.py` when you need tracebacks.
- Releases go through `release.py` from `main`; `gh` must be signed in; publish only when asked.

## Open questions — settled

- **Steam / launcher path.** The preference is keyed by the exact executable Windows starts,
  so a Steam game is expected to work when LAUNCH holds the game's own `.exe`
  (`steamapps\common\<game>\<game>.exe`) - mechanically, from how Windows keys the value;
  not tested against a Steam install here. A launcher `.exe` is refused rather than written:
  `gpu_pref_target()` rejects every image name in `STOPPABLE`'s `LAUNCHER` group
  (`steam.exe`, `epicgameslauncher.exe`, `battle.net.exe`, `eadesktop.exe`,
  `ubisoftconnect.exe`, `galaxyclient.exe`, `overwolf.exe`, ...), and the toggle says what to
  pick instead of leaving a value that lies. Two limits are deliberate: OFF still resolves a
  launcher (`gpu_pref_exe`), so a value an earlier version wrote can be cleared; and the
  guard covers only the image names in that table, so a launcher it does not list still
  passes and still writes a value that does nothing; a new store goes into `STOPPABLE`'s
  `LAUNCHER` group, which also lists it on BACKGROUND. Picking the running process's
  `.exe` stays deferred: BROWSE reaches the same file without a process scan, and the
  refusal names the folder to look in.
- **Journal growth.** Bounded twice, so there is nothing to prune by hand: `journal_add`
  keeps the newest `JOURNAL_MAX` (5) entries and drops anything older than `JOURNAL_DAYS`
  (7). A record exists only while work is pending, so most users hold zero or one; a user
  who activates every day and never restores reaches the five-entry cap, which is what the
  count limit is for. Only the newest record is ever offered (`_pending_undo_scan` reads
  `entries[-1]`), and it is dropped when the live plan and Game Mode value already match it,
  so a leftover record cannot produce a false offer. A `ts` that is not a number is skipped
  instead of raising out of ACTIVATE.
- **Watcher poll cost.** Measured on this machine (327 processes): one `_poll_names` pass
  costs a **1.0 ms median** (min 0.97, max 1.15 over 7 rounds) — 0.025% of the 4-second
  period. The walk is skipped entirely while no profile is armed (`self._watch` empty), and
  an exe is read only for image names that matched. Keep the dedicated 4 s thread: routing
  AUTO through `tick()`'s 2 s cadence would double the walks and make it wait behind
  `skip_if_busy` during GAME MODE scans, for no measurable saving. Reproduction: time
  `psutil.process_iter(["name"])` over all processes 7x — the same calls `_poll_names` makes.
