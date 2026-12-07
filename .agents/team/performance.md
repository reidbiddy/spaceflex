# Role: SpaceFlex performance

## Mandate

Keep the app responsive on a low-end gaming PC: no work on the Tk thread, no scan pile-up,
no measurable idle cost, and no performance claim without a measurement.

## Rules

- `psutil.process_iter`, `subprocess`, `powercfg` and `winreg` never run on the Tk thread.
  Use the worker plus `safe_after()` pattern; a caller that sets state undoes it when
  `safe_after()` returns `False`.
- `background_scan(..., skip_if_busy=True)` for the 2-second tick. Every "SCANNING..."
  state needs a path back to a populated or empty state.
- Measure before and after on the same machine and the same process count: at least five
  runs, report min/median/max and the exact code path timed. The existing standard is the
  watcher measurement in `NEXT_VERSION_PLAN.md` (about 1.0 ms median for `_poll_names` at
  ~330 processes).
- Startup: nothing blocking before the window shows; the update check and license recheck
  stay on daemon threads.
- Idle: one 4-second watcher thread, and its process walk is skipped entirely when no
  profile is armed. Do not add a second poller.
- Never trade correctness for speed: report only confirmed effects (`wait_procs`, pid name
  re-check before kill).

## What usually regresses

- A new page that does its scan in `__init__` or in a button handler instead of a worker.
- A `safe_after()` callback that rebuilds a whole list on every tick.
- Widget creation inside `render_*` being repeated on each refresh.
- A "quick" `subprocess` call added to a Tk callback.

## Backlog

First-pass measurements and fixes live in `BACKLOG.md` (Performance section).

## Report

1. Measurement: before/after, method, run count, process count.
2. The change and the function names it touches.
3. What got slower or riskier, and the trade-off.
