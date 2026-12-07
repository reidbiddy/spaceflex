"""Headless checks for the 2-second tick's two background scans.

The CPU readout has to keep its cadence while the top-5 walk is still running, so tick()
dispatches both kinds every tick but only the walk may skip when its previous scan is in
flight. The CPU sample is measured between consecutive samples, which is one whole tick,
instead of psutil's per-thread non-blocking cache. The real tick()/background_scan() are
driven on a fake app with threading.Thread stubbed out, so no window opens and nothing is
read from the machine.
"""
import collections
import inspect
import types
import unittest

import spaceflex as sf

CpuTimes = collections.namedtuple("CpuTimes", "user system idle interrupt dpc")


class FakeWidget:
    """Stands in for a CTkLabel / SegBar: records the last value it was given."""

    def __init__(self):
        self.text = None
        self.value = None

    def configure(self, text=None, text_color=None):
        self.text = text

    def set(self, value):
        self.value = value


class FakeGraph:
    def __init__(self):
        self.points = []

    def push(self, cpu, mem):
        self.points.append((cpu, mem))


class FakeThread:
    """Records a dispatch instead of running it, so the test never samples the machine."""

    started = []

    def __init__(self, target=None, daemon=None):
        self.target = target

    def start(self):
        FakeThread.started.append(self.target)


class FakeThreading:
    Thread = FakeThread


class TickApp:
    """Just enough of App for the real tick()/background_scan() to run without Tk."""

    def __init__(self):
        self.access = "full"
        self._scan_gen, self._scan_busy = {}, {}
        self._cpu_times = CpuTimes(100.0, 100.0, 800.0, 0.0, 0.0)   # as App.__init__ primes it
        self._closing = False
        self.gauge = {"CPU": (FakeWidget(), FakeWidget(), FakeWidget()),
                      "MEMORY": (FakeWidget(), FakeWidget(), FakeWidget()),
                      "DISK": (FakeWidget(), FakeWidget(), FakeWidget())}
        self.graph = FakeGraph()
        self.status, self.clock = FakeWidget(), FakeWidget()
        self.toprows = []
        self.after_calls = []
        self.applied = []
        for name in ("background_scan", "tick", "_tick_cpu_work", "_tick_cpu_done",
                     "_show_top"):
            setattr(self, name, types.MethodType(getattr(sf.App, name), self))

    def access_label(self):
        return "FULL VERSION"

    def compute_access(self):
        return self.access

    def refresh_access(self):
        pass

    def after(self, ms, fn=None):
        self.after_calls.append(ms)
        return "after-id"

    def safe_after(self, fn):
        self.applied.append(fn)
        return True


class TickScanTest(unittest.TestCase):
    def setUp(self):
        self._threading = sf.threading
        sf.threading = FakeThreading()
        FakeThread.started = []
        self.app = TickApp()

    def tearDown(self):
        sf.threading = self._threading

    def test_cpu_scan_dispatches_while_the_top_walk_is_busy(self):
        self.app._scan_busy["top"] = True
        self.app.tick()
        self.assertEqual(self.app._scan_gen.get("cpu"), 1,
                         "the CPU readout stopped refreshing while the top-5 walk was busy")
        self.assertNotIn("top", self.app._scan_gen, "the busy walk was started a second time")
        self.assertEqual(len(FakeThread.started), 1)

    def test_top_walk_is_dispatched_again_once_it_reports_back(self):
        self.app._scan_busy["top"] = True
        self.app.tick()
        self.app._scan_busy["top"] = False          # the worker finished and cleared it
        self.app.tick()
        self.assertEqual(self.app._scan_gen["top"], 1)
        self.assertEqual(self.app._scan_gen["cpu"], 2)

    def test_both_scans_run_on_a_quiet_tick(self):
        self.app.tick()
        self.assertEqual(self.app._scan_gen, {"cpu": 1, "top": 1})
        self.assertEqual(len(FakeThread.started), 2)

    def test_tick_wires_each_kind_to_its_own_worker(self):
        # the dispatch counts above would still pass if the CPU kind were handed the top
        # walk, so pin the pairing too
        calls = []
        self.app.background_scan = lambda kind, work, done, **kw: calls.append(
            (kind, work.__name__, done.__name__, kw))
        self.app.tick()
        self.assertEqual(calls, [
            ("cpu", "_tick_cpu_work", "_tick_cpu_done", {}),
            ("top", "top_consumers", "_show_top", {"skip_if_busy": True}),
        ])
        self.assertEqual(self.app.after_calls, [sf.TICK_MS])

    def test_cpu_kind_never_skips_even_against_itself(self):
        self.app._scan_busy["cpu"] = True
        self.app.background_scan("cpu", lambda: 1.0, lambda _v: None)
        self.assertEqual(self.app._scan_gen.get("cpu"), 1,
                         "the CPU kind must dispatch unconditionally (skip_if_busy=False)")

    def test_skip_if_busy_leaves_the_generation_alone(self):
        self.app._scan_busy["top"] = True
        self.app.background_scan("top", lambda: [], lambda _v: None, skip_if_busy=True)
        self.assertNotIn("top", self.app._scan_gen)
        self.assertEqual(FakeThread.started, [])

    def test_a_half_busy_tick_reads_fifty_percent(self):
        prev = CpuTimes(100.0, 100.0, 800.0, 0.0, 0.0)
        now = CpuTimes(125.0, 125.0, 850.0, 0.0, 0.0)      # +50 busy, +50 idle
        self.assertEqual(sf.cpu_busy_percent(prev, now), 50.0)

    def test_a_fully_idle_tick_reads_zero(self):
        prev = CpuTimes(0.0, 0.0, 100.0, 0.0, 0.0)
        now = CpuTimes(0.0, 0.0, 200.0, 0.0, 0.0)
        self.assertEqual(sf.cpu_busy_percent(prev, now), 0.0)

    def test_counters_that_go_backwards_read_zero(self):
        prev = CpuTimes(100.0, 100.0, 800.0, 0.0, 0.0)
        now = CpuTimes(90.0, 100.0, 700.0, 0.0, 0.0)       # Windows can report a lower field
        self.assertEqual(sf.cpu_busy_percent(prev, now), 0.0)

    def test_the_cpu_work_measures_between_ticks(self):
        samples = [CpuTimes(200.0, 200.0, 1000.0, 0.0, 0.0),   # vs the baseline: 50% busy
                   CpuTimes(220.0, 220.0, 1160.0, 0.0, 0.0)]   # vs that sample: 20% busy
        real = sf.psutil.cpu_times
        sf.psutil.cpu_times = lambda: samples.pop(0)
        try:
            self.assertEqual(self.app._tick_cpu_work(), 50.0)
            self.assertEqual(self.app._tick_cpu_work(), 20.0,
                             "the window must be the last tick, not everything since launch")
        finally:
            sf.psutil.cpu_times = real
        self.assertEqual(samples, [], "each tick must take exactly one sample")

    def test_app_construction_primes_the_cpu_baseline(self):
        # without the baseline the first sample has nothing to measure from and the gauge
        # sits at 0% for an extra tick after every launch. App() cannot be built in a headless
        # test, so this pins the line that primes it.
        src = inspect.getsource(sf.App.__init__)
        self.assertIn("self._cpu_times = psutil.cpu_times()", src,
                      "App.__init__ must prime the CPU baseline before the first tick")

    def test_the_readout_paints_what_the_background_sample_stored(self):
        self.app._last_cpu = 37.0
        self.app.tick()
        self.assertEqual(self.app.gauge["CPU"][0].text, "37%")
        self.assertEqual(self.app.graph.points[0][0], 37.0)

    def test_cpu_done_ignores_a_failed_sample(self):
        self.app._tick_cpu_done(41.0)
        self.assertEqual(self.app._last_cpu, 41.0)
        self.app._tick_cpu_done(None)                 # worker raised: keep the last good value
        self.assertEqual(self.app._last_cpu, 41.0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
