# SpaceFlex.py read-only audit — refreshed against actual code

No edits to `spaceflex.py`. Re-checked every finding against the current `spaceflex.py`, `python -m py_compile spaceflex.py` (COMPILE_OK), and targeted code searches.

## Status of the previously flagged Critical/High items

These items were the focus of the rewrite. Each is now addressed in code, so they are moved out of the active findings below and noted here instead.

- **close_processes used to count a terminate() call as closed without verifying exit.** Fixed. `close_processes` now snapshots `["pid","name"]`, resolves a `psutil.Process` handle per match, re-verifies the image name on that handle before signalling (so a PID reused by a different app since the snapshot is left alone), waits with `psutil.wait_procs`, kills survivors, waits again, and returns `len(sent) - len(alive)` - the number of signalled PIDs that did not survive the second wait. The return value is the count of PIDs confirmed gone, not the count of terminate() calls that did not raise, and if the first `wait_procs` fails the call claims nothing (returns 0) instead of re-signalling the batch.

- **set_priority and boost used to target whichever process matched the name at operation time, without closing the lookup-to-action window.** Fixed. Both now call `psutil.process_iter(["pid","name"])`, pin each match to a `psutil.Process` handle from that same snapshot, skip anything that is no longer running, and call `nice()` on that handle. Closing (`close_processes`) is now consistent with them: it also pins PIDs from the snapshot and re-verifies the name before acting, closing the name-match window in all three operations.

- **tick's top-5 memory walk was claimed to run on the main thread every 2s.** Not accurate against the current file. `tick` no longer rebuilds the table on the Tk thread; it delegates the scan to `self.background_scan("top", top_consumers, self._show_top, skip_if_busy=True)`, which runs the walk in a daemon thread and only calls `_show_top` back on the Tk thread. The remaining Tk-side work in `tick` is `psutil.cpu_percent()` / `psutil.virtual_memory()` plus UI updates, which is expected for a 2s telemetry refresh.

## Fixed since this pass

- **Clicking the crash-recovery offer is covered by tests.** `test_crash_recovery.py` now
  drives the real `_pending_undo_scan` -> `_pending_undo_done` -> `undo_last_session` path
  with the live plan and Game Mode value faked, so the click is exercised without touching
  the machine. It pins that the undo is rebuilt from the offered record's own `was` values
  (the plan GUID and the Game Mode value, including `None` for "was never set", which must
  delete the value), that the plan and Game Mode restore calls are the only ones made, and
  that `RESTORING...` is set when the click starts, that afterwards the clicked record
  and the offer are gone while an older pending record stays on the books. A click whose
  Game Mode restore fails is pinned too: the status names both halves, only the restored
  item leaves the record, and the offer returns as `UNDO INCOMPLETE - CLICK TO RETRY`.
  A plan-only record is clicked with Game Mode fenced off: it must make exactly one
  `powercfg /setactive` call, and that call happens with `RESTORING...` already set and the
  click counted in flight (`_boost_active` 1, back to 0 afterwards). Clicking that failed
  click's leftover record a second time is pinned too: it retries only the Game Mode item,
  makes no second plan write, and clears the record and the offer.
  Clicking with nothing offered is a no-op. The shared harness now lives in
  `test_support.py` - one owner for both test modules - and points `CONFIG_DIR`,
  `journal.json`, `profiles.json`, `spaceflex.log` and `settings.json` at its temp dir,
  fakes `time.sleep` by delegating every other `time` call (so the local log actually runs
  during the tests instead of being swallowed), and gives each journal entry a distinct
  fake id.
- **Crash recovery and the journal's limits are covered by tests.** `test_crash_recovery.py`
  drives the real `_pending_undo_scan`, `_pending_undo_done` and `check_pending_undo` with
  the live plan and Game Mode value faked and `JOURNAL_FILE` pointed at a temp file, so the
  startup offer is exercised without reading or writing the machine. It pins: an offer
  (`LAST SESSION LEFT TWEAKS ON - CLICK TO UNDO`) when either the plan or the Game Mode
  value still differs from the record, including a Game Mode-only difference while the plan
  already matches; the record dropped and the offer cleared when both already match; no
  offer for an empty journal; the scan reading the newest entry plus the live state; and
  `check_pending_undo` handing that scan and `_pending_undo_done` to `background_scan("undo",
  ...)`. `journal_add` is tested to prune entries older than `JOURNAL_DAYS` and to keep only
  the newest `JOURNAL_MAX`, oldest first, and `load_journal` returns [] or skips non-dict
  entries instead of raising on a corrupt file.
- **The journal and the ACTIVATE/RESTORE ordering are covered by tests.**
  `test_undo_journal.py` runs `start_boost`, `_boost`, `_restore_worker` and `restore()`
  against a stand-in object with `powercfg`, the Game Mode write, the process scan and the
  3 s measure faked and `JOURNAL_FILE` pointed at a temp file; `threading.Thread` is
  replaced with one that runs its worker inline, so the ordering is exact. It pins: the
  record is on disk with both items before the first change is applied (checked from inside
  the faked writes), no record and no change when nothing is selected; a partial restore
  keeps only the failed item in the record and on the undo offer, and a retry drops it; a
  boost superseded before it starts applies nothing, and a RESTORE during the measure stops
  the report, the benchmark and the launch while leaving the applied tweaks for RESTORE;
  and `restore()` bumps the generation, clears `prev_*`/`journal_id`, and a boost holding the
  old generation cannot re-apply afterwards. This covers steps 1-5 of the manual plan's
  ordering checks without touching the real power plan or registry; the manual plan is still
  what proves the real `powercfg`/registry writes.
- **One copy runs at a time, and `profiles.json` survives a crash mid-save.** A named mutex
  (`claim_single_instance`, `Local\SpaceFlex_instance`) is taken in `__main__` before the
  window is built; a second launch - the autostart copy plus a manual double-click - exits
  immediately, and a manual launch gets a message pointing at the taskbar. `journal.json`
  and `profiles.json` are whole-file rewrites built from a read, so two copies could drop
  each other's undo record or profile list. The first window is deliberately not raised:
  `FindWindowW`/`ShowWindow` on a window found by title hung for 90 s in testing, so the
  message replaces it. `save_profiles` now writes `profiles.json.tmp` and `os.replace`s it,
  the way `save_journal` already did, and `load_profiles` moves a file that will not parse
  (or is not a list) to `profiles.json.bak` instead of reporting "no profiles" and letting
  the next save overwrite the only copy. `test_single_instance.py` holds the mutex, has a
  real second Python process report BUSY, then FREE once the handle is closed, and checks
  the guard runs before `App()`; `test_profiles_atomic.py` makes `json.dump` die mid-write
  and confirms the previous file still loads, and checks the `.bak` bytes for a truncated
  file and a wrong-shaped one. The messagebox itself is not exercised headlessly.
- **reveal no longer goes through a shell.** It now runs
  `subprocess.run(["explorer", f"/select,{path}"], shell=False)`, so a scanned file name
  containing quotes or cmd metacharacters reaches explorer as data. Verified by capturing
  the call: `['explorer', '/select,C:\\Temp\\a"b & c.txt']`, `shell=False`.
- **recycle_size distinguishes "cannot report" from "empty".** It returns `None` when
  `SHQueryRecycleBinW` returns a non-zero HRESULT or raises, instead of `0`. The CLEANER
  row shows `N/A` rather than `0.0 B` in that case, and emptying an unreadable bin reports
  `RECYCLE BIN SIZE UNKNOWN - NOT COUNTED` instead of claiming bytes it never measured.
  Both branches checked on the real page (unknown -> `Recycle Bin  N/A`, empty -> `0.0 B`).
- **set_startup's registry value is documented for what it actually is.** `set_startup`
  still writes `(b"\x02" if on else b"\x03") + b"\x00" * 11`, which is a **12-byte**
  REG_BINARY value, not the 13 bytes the earlier pass reported. A comment above the
  function now states that byte 0 is the on/off state the registry and Task Manager read
  (even = enabled, odd = disabled), that the remaining 11 zero bytes are padding, and that
  this is an app-owned flag stored in a documented key rather than a copy of Windows' own
  timestamp bytes for a disabled item. The read side already interprets it the same way
  (`QueryValueEx(...)[0][0] % 2 == 0`), so the app and the registry UI agree. No behaviour
  change, and none intended.
- **A stuck `<exe>.old` is cleaned up on the next run.** New `clean_stale_update()` is
  called from `__main__` before the window is built: in a frozen build it removes
  `sys.executable + ".old"`, and swallows `OSError` so a copy the live process still holds
  open is left to the updater's own retry loop. Running `spaceflex.py` unfrozen does
  nothing. This covers the case where `apply_update`'s ~3-minute retry loop gave up and
  left the old copy in place.
- **The GPU probe is hard-bounded, and its answer reaches the OVERVIEW label again.**
  Each probe now runs through `_probe(cmd, seconds)`, which sends the child's stdout to a
  temp file instead of a pipe and kills the child when the wait expires. `subprocess.run`'s
  timeout only kills the direct child, so a grandchild still holding the pipe blocked the
  read far past the timeout; the file keeps the read local and the child is killed when the
  wait expires, so every probe returns by its cap. wmic is capped at 1.0 s, CIM at 1.5 s,
  both clamped to `budget` (3.2 s), so `gpu_names` returns by the budget plus at most a 0.5 s
  kill wait even when every probe hangs.
  Detection also starts from the loop now (`self.after(60, self._start_gpu_detect)`) rather
  than during construction: a probe that answered before `mainloop()` was running had its
  `after(0, ...)` dropped, and the 6 s watchdog then painted UNKNOWN over a good answer.

- **The OVERVIEW GPU label shows every real adapter when they fit.** `gpu_name` no longer
  stops at one name: adapters are compacted (`_gpu_short`: "NVIDIA GeForce RTX 4060 Laptop
  GPU" -> "RTX 4060 Laptop", "Intel(R) UHD Graphics" -> "Intel UHD") and joined with
  " + " when the result fits `GPU_LABEL_MAX` (34), so a hybrid laptop reads
  `RTX 4060 Laptop + Intel UHD` instead of `RTX 4060 Laptop +1`. Too long and it falls back
  to the main adapter plus ` +N`, as before. Ordering stays with Windows' reported order
  (basic/remote adapters last): no name pattern decides which card is "main", because a
  model number is not evidence of one - `Intel UHD 630` is integrated, `TITAN Xp` is not,
  and an earlier digit-based rule ranked the former first. Two names that compact to the
  same text collapse to one and fall back to ` +N`, so a pair never reads as one adapter
  listed twice.
  Verified against fixed name sets (both fit, too long, single, basic-only, none,
  `TITAN Xp` + `Intel UHD 630` in both orders, and two names that compact alike) and on
  this machine: the row shows `RTX 4060 Laptop + Intel UHD`, 189 px of the ~320 px the row
  has for the value.

- **trim_ram's reported bytes are the working set it released, not a system delta.** The
  earlier finding described a `psutil.virtual_memory().available` delta taken after a
  `time.sleep(0.6)`; that code is gone. `trim_ram` reads `WorkingSetSize` through
  `GetProcessMemoryInfo` immediately before and after `EmptyWorkingSet` on each process,
  counts a process only when the kernel accepted the trim, and sums the per-process drops.
  A process that cannot be opened, whose trim is refused, or whose sizes cannot be read
  contributes nothing. `test_trim_ram.py` pins it with a faked process table and a
  deliberately wild `psutil.virtual_memory()` value that must not change the result;
  restoring the system-delta behaviour makes two of its five tests fail.

- **The GPU preference registry write is covered by tests.** `test_gpu_pref_set.py` puts a
  fake `winreg` with one HKCU key behind `gpu_pref_set` and uses a temp `.exe`, so no real
  registry value is read or written. It pins that turning the preference on writes
  `GpuPreference=2;` as a `REG_SZ` under the spelling Windows already stores for that path
  (a differently-cased request must not add a second entry), that another app's stored
  entry is left untouched by both, that turning it off deletes that same spelling, and
  that a write or delete Windows accepts but does not apply is
  reported as failure by the read-back, as is a denied write or delete. Turning it on for
  a path with no stored choice writes the absolute path, and turning it off when nothing
  is stored reports success without deleting anything. A first-ever write creates the key
  and stores the value once. A path Windows cannot key is refused before the key is opened,
  a denied key creation reports failure, and a missing `winreg` module reports failure.

## Open findings

None. Everything the earlier passes reported is either fixed in code (see above) or listed
under **Accepted risks** with the reason it stays as it is. The two notes that used to sit
here were re-read against the code and are not defects; they are recorded below so they are
not reported or "fixed" again.

See **Accepted risks** below for the blank licensing/update constants, the DEV TOOLS
clipboard use, explorer's `/select,` argument form and the `recycle_size` sentinel; all
four are deliberate and are not open findings.

## Accepted risks (no change intended)

These are known and deliberate. Do not "fix" them without asking first; the current
behaviour is the intended one for the shipped configuration.

### Licensing / update constants blank by design

`LICENSE_CONFIG` has empty `product_id`, `product_permalink`, and `store_url`;
`UPDATE_CONFIG` points at a real GitHub repo but `feed_url` is blank. The code treats
blank values as "not configured", so a build shipped with these unchanged runs as a
developer build and cannot verify keys or buy a license, and self-update silently falls
back to the GitHub path. That is the intended toggle, but a build is easy to ship in an
unintentionally unrestricted state. **Accepted:** the blanks are the release decision to
make per build (`AGENTS.md` says to ask before changing them); no code change.

### DEV TOOLS clipboard use

`dev_copy` calls `self.clipboard_clear()` / `self.clipboard_append(text)`, and key
generation copies the generated key to the clipboard too. These are normal Tk clipboard
operations, but the DEV TOOLS page is documented as "never ship a build with this page",
so clipboard usage there is only relevant in dev mode. **Accepted:** dev-only page, no
code change.

### explorer's /select, path has to share the switch argument

`reveal` runs `subprocess.run(["explorer", f"/select,{path}"], shell=False)`. Handing the
path to explorer as its own argv entry is not a fix: explorer only honours
`/select,<path>` as one token, and splitting it opens the containing folder instead of
selecting the file. With `shell=False` the path reaches explorer as data and never as
cmd.exe syntax, so the concatenation is the tool's required form rather than a shortcut
around quoting. **Accepted:** no change; splitting the argument would break selecting a
file.

### recycle_size uses None for "cannot report" and 0 for "empty"

Two sentinels from one function, and both call sites handle them on purpose: the CLEANER
row prints `N/A` for `None` and `0.0 B` for `0`, and emptying a bin whose size cannot be
read reports `RECYCLE BIN SIZE UNKNOWN - NOT COUNTED` rather than claiming bytes. A tuple
or an exception would be a wider change with no behaviour gain. **Accepted:** no change;
the two states stay distinct at the call sites, as they already are.

## Build check

`python -m py_compile spaceflex.py` → COMPILE_OK.
