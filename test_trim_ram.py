"""Headless tests for trim_ram: the reported bytes are the working set it released.

ctypes, psutil and the working-set reader are faked, so no process is touched and the
result is deterministic. These pin the audit finding that the number used to be a change
in system-wide available memory: `released` must be the sum of the per-process drops that
EmptyWorkingSet actually produced, and nothing else.
"""
import types
import unittest

import spaceflex as sf

MB = 1024 * 1024


class FakeProc:
    def __init__(self, pid):
        self.info = {"pid": pid}


class FakeKernel32:
    def __init__(self, openable):
        self.openable = set(openable)
        self.closed = []

    def OpenProcess(self, access, inherit, pid):
        return 1000 + pid if pid in self.openable else 0     # 0 = cannot open

    def CloseHandle(self, handle):
        self.closed.append(handle)


class FakePsapi:
    def __init__(self, succeeds):
        self.succeeds = set(succeeds)

    def EmptyWorkingSet(self, handle):
        return 1 if handle in self.succeeds else 0           # 0 = the kernel refused


class TrimRamTest(unittest.TestCase):
    def run_trim(self, pids, openable, trimmed_ok, sizes, system_available=99 * 1024 * MB):
        k32 = FakeKernel32(openable)
        psapi = FakePsapi({1000 + pid for pid in trimmed_ok})
        queues = {1000 + pid: list(sizes.get(pid, [])) for pid in pids}
        saved = (sf.ctypes, sf.psutil, sf.working_set)
        sf.ctypes = types.SimpleNamespace(
            windll=types.SimpleNamespace(kernel32=k32, psapi=psapi))
        sf.psutil = types.SimpleNamespace(
            process_iter=lambda attrs=None: [FakeProc(p) for p in pids],
            virtual_memory=lambda: types.SimpleNamespace(available=system_available),
        )

        def fake_working_set(_psapi, handle):
            queue = queues.get(handle) or []
            return queue.pop(0) if queue else None           # None = unreadable

        sf.working_set = fake_working_set
        try:
            return sf.trim_ram(), k32
        finally:
            sf.ctypes, sf.psutil, sf.working_set = saved

    SCENARIO = dict(
        pids=[1, 2, 3, 4, 5],
        openable=[1, 2, 3, 5],        # 4 cannot be opened at all
        trimmed_ok=[1, 2, 3],         # 5 can be opened but the trim is refused
        sizes={1: (10 * MB, 4 * MB), 2: (8 * MB, 8 * MB), 3: [], 5: (5 * MB, 5 * MB)},
    )

    def test_only_processes_that_were_trimmed_are_counted(self):
        (trimmed, _released), _k32 = self.run_trim(**self.SCENARIO)
        self.assertEqual(trimmed, 3, "unopenable and refused processes must not be counted")

    def test_released_is_the_sum_of_the_measured_drops(self):
        (_trimmed, released), _k32 = self.run_trim(**self.SCENARIO)
        self.assertEqual(released, 6 * MB, "10->4 dropped 6 MB; 8->8 and unreadable add 0")

    def test_released_ignores_system_wide_available_memory(self):
        cheap, _ = self.run_trim(system_available=1 * MB, **self.SCENARIO)
        huge, _ = self.run_trim(system_available=999 * 1024 * MB, **self.SCENARIO)
        self.assertEqual(cheap, huge, "the number moved with system memory, not the trim")
        self.assertEqual(cheap[1], 6 * MB)

    def test_unreadable_sizes_do_not_invent_bytes(self):
        (trimmed, released), _k32 = self.run_trim(
            pids=[7], openable=[7], trimmed_ok=[7], sizes={7: []})
        self.assertEqual((trimmed, released), (1, 0))

    def test_every_opened_handle_is_closed(self):
        _result, k32 = self.run_trim(**self.SCENARIO)
        self.assertEqual(sorted(k32.closed), [1001, 1002, 1003, 1005])


if __name__ == "__main__":
    unittest.main(verbosity=2)
