# SpaceFlex.py read-only audit — refreshed against actual code

No edits to `spaceflex.py`. Re-checked every finding against the current `spaceflex.py`, `python -m py_compile spaceflex.py` (COMPILE_OK), and targeted code searches.

## Status of the previously flagged Critical/High items

These items were the focus of the rewrite. Each is now addressed in code, so they are moved out of the active findings below and noted here instead.

- **close_processes used to count a terminate() call as closed without verifying exit.** Fixed. `close_processes` now signals the matched PIDs, waits with `psutil.wait_procs`, kills survivors, re-checks each pinned PID with `is_running()`, and returns `len(sent) - len(alive)` — i.e. only verified-exited processes. (The Background page's `_bg_close` was already the stronger pattern; this brings the boost-engine path to the same standard.)

- **set_priority and boost used to target whichever process matched the name at operation time, without closing the lookup-to-action window.** Fixed for the priority operations. Both now call `psutil.process_iter(["pid", "name"])`, pin each match to a `psutil.Process` handle from that same snapshot, skip anything that is no longer running, and call `nice()` / `terminate()` on that handle. The name-match window for closing is also closed by this approach, since `close_processes` likewise pins PIDs from the snapshot.

- **tick's top-5 memory walk was claimed to run on the main thread every 2s.** Not accurate against the current file. `tick` no longer rebuilds the table on the Tk thread; it delegates the scan to `self.background_scan("top", top_consumers, self._show_top, skip_if_busy=True)`, which runs the walk in a daemon thread and only calls `_show_top` back on the Tk thread. The remaining Tk-side work in `tick` is `psutil.cpu_percent()` / `psutil.virtual_memory()` plus UI updates, which is expected for a 2s telemetry refresh.

## Still-real findings

### High

- **gpu_name can stall on the wmic fallback or a slow CIM query inside a worker thread.**
  `gpu_name` runs `wmic ... get name` and, if that yields nothing, `powershell -Command (Get-CimInstance ...)`. Both paths are wrapped in one 4-second `subprocess.run(timeout=4)`, but the visible effect is still "DETECTING..." until either success or the watchdog at `self.after(6000, self._gpu_watchdog)` forces "UNKNOWN". The watchdog is a safety net, not a fix: on a slow first attempt the detection thread can be mid-call for several seconds, and a stale or hung wmic on a newer build can eat most of that window. Verifying the real GPU string still depends on that worker finishing or the watchdog firing.

### Medium

- **trim_ram's "freed" number is a before/after available-memory delta, not bytes actually trimmed.**
  `trim_ram` computes `freed = psutil.virtual_memory().available - before` after a `time.sleep(0.6)` following `EmptyWorkingSet` calls. That delta reflects the system's available-memory state after the sleep, not the memory released by the targeted processes, so on a busy or swapping system the reported "FREED ABOUT ..." can be misleading. Combined with unprivileged runs where `OpenProcess`/`EmptyWorkingSet` silently fail for many PIDs, the number is a weak proxy rather than a trustworthy trim meter.

- **gpu_name returns only one graphics adapter string from a multi-adapter system.**
  Both fallbacks take the first non-header line (`lines[0]`) from `wmic` or the first CIM instance. On a laptop or hybrid setup with an integrated and a discrete GPU, that can be the wrong adapter for what the user cares about, and there is no multi-adapter handling.

- **reveal uses `shell=True` with an f-string path into `explorer /select,...`.**
  `reveal` does `subprocess.run(f'explorer /select,\"{path}\"', shell=True)`. With a path constructed from `scan_largest` output this is low-risk in practice, but the form is still an injection surface: a file name from a scanned folder that contains quotes or shell metacharacters would be interpreted by `cmd.exe` before `explorer` sees it. The safe form is `subprocess.run(["explorer", "/select," + path])` with `shell=False`.

- **set_startup writes a 13-byte REG_BINARY blob with a magic/flag prefix.**
  `set_startup` writes `(b"\x02" if on else b"\x03") + b"\x00" * 11`. The 0x02/0x03 byte is the "approved" state toggle used by this app, and the remaining 11 zero bytes are a fixed-size filler for the 13-byte structure. That is fine as an app-owned flag, but it is not the documented Windows `StartupApproved\Run` layout a reader would infer from the key path alone; if the meaning of those bytes ever drifts from what Windows expects for that key, startup-item "on/off" behavior can diverge from the registry UI.

### Low

- **recycle_size does not distinguish "empty / N/A" from "a real zero-byte Recycle Bin".**
  `recycle_size` catches all exceptions and returns `0`, and `SHQueryRecycleBinW` can also report `0` for a genuinely empty bin. The cleaner page then shows `0 B` for the Recycle Bin entry either way, so a "no recycle bin info available" state and an "actually empty" state look identical.

- **update batch cleanup keeps a `.old` copy in the exe's directory until the updater .bat loop gives up.**
  `apply_update` writes a temp .bat that retries the rename and old-copy deletion for ~3 minutes. If the old copy cannot be unlocked for that long the batch gives up, leaving `<exe>.old` behind. The batch removes `.old` when it can, but the app itself never cleans a stuck leftover on a later run.

- **Update/License config constants are blank placeholders that silently make the shipped build "unrestricted".**
  `LICENSE_CONFIG` has empty `product_id`, `product_permalink`, and `store_url`; `UPDATE_CONFIG` points at a real GitHub repo but `feed_url` is blank. The code treats blank values as "not configured", so a build shipped with these unchanged runs as a developer build and cannot verify keys or buy a license, and self-update silently falls back to the GitHub path. That is the intended toggle, but a build is easy to ship in an unintentionally unrestricted state.

- **DEV TOOLS page uses Tk clipboard APIs for key copy/paste.**
  `dev_copy` calls `self.clipboard_clear()` / `self.clipboard_append(text)`, and key generation copies the generated key to the clipboard too. These are normal Tk clipboard operations, but the DEV TOOLS page is documented as "never ship a build with this page", so clipboard usage there is only relevant in dev mode.

## Build check

`python -m py_compile spaceflex.py` → COMPILE_OK.
