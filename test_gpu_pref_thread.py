"""_gpu_pref_worker must do the registry write itself, not inside the callback.

`safe_after()` only queues UI work for the Tk thread, and it returns False without running
anything when the window is closing. When `gpu_pref_set()` was called from inside the queued
lambda, the write ran on the Tk thread - a registry call on the thread the app's rules keep
it off - and was skipped entirely if the window closed first, while the switch stayed where
the user had put it.
"""
import threading
import unittest
from unittest import mock

import spaceflex as sf


class FakeApp:
    """The two things _gpu_pref_worker touches: a queue, and the done handler."""

    def __init__(self):
        self.queued = []
        self.done = []

    def safe_after(self, func):
        self.queued.append(func)
        return True

    def _gpu_pref_done(self, ok, on):
        self.done.append((ok, on, threading.current_thread().name))


class GpuPrefWorkerTest(unittest.TestCase):
    def run_worker(self, result, on=True):
        app = FakeApp()
        calls = []

        def fake_set(path, state):
            calls.append((path, state, threading.current_thread().name))
            return result

        with mock.patch.object(sf, "gpu_pref_set", fake_set):
            worker = threading.Thread(target=sf.App._gpu_pref_worker,
                                      args=(app, r"C:\Games\game.exe", on), name="gpu-worker")
            worker.start()
            worker.join()
        return app, calls

    def test_the_write_runs_in_the_worker_before_any_callback_is_queued(self):
        app, calls = self.run_worker(True)
        self.assertEqual(calls, [(r"C:\Games\game.exe", True, "gpu-worker")],
                         "the write must happen in the worker thread, not in the UI callback")
        self.assertEqual(len(app.queued), 1, "only the UI update is queued")
        self.assertEqual(app.done, [], "nothing is reported before the Tk thread runs it")

    def test_the_queued_callback_only_reports_the_result(self):
        app, _calls = self.run_worker(True)
        app.queued[0]()
        self.assertEqual(app.done, [(True, True, "MainThread")])

    def test_a_refused_write_is_reported_from_the_worker_too(self):
        app, calls = self.run_worker(False, on=False)
        self.assertEqual(calls, [(r"C:\Games\game.exe", False, "gpu-worker")])
        app.queued[0]()
        self.assertEqual(app.done, [(False, False, "MainThread")])


if __name__ == "__main__":
    unittest.main(verbosity=2)
