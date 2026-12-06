"""Headless test for set_high_performance: nothing here touches real powercfg.

The fake stands in for a machine where the stock High Performance scheme cannot be
activated directly (Windows hides it until it is in use), which is the case that used to
pile up a fresh copy of the scheme on every ACTIVATE click.
"""
import unittest

import spaceflex as sf

STOCK = sf.HIGH_PERF
BALANCED = sf.BALANCED


class Result:
    def __init__(self, returncode, stdout=""):
        self.returncode, self.stdout = returncode, stdout


class FakePowercfg:
    def __init__(self, stock_activates):
        self.stock_activates = stock_activates
        self.schemes = {BALANCED: "Balanced"}
        self.active = BALANCED
        self.duplicates = 0

    def __call__(self, *args):
        verb = args[0]
        if verb == "/getactivescheme":
            return Result(0, f"Power Scheme GUID: {self.active}  ({self.schemes[self.active]})\n")
        if verb == "/setactive":
            guid = args[1]
            if guid == STOCK and not self.stock_activates:
                return Result(1)            # hidden stock scheme: direct activation fails
            if guid != STOCK and guid not in self.schemes:
                return Result(1)
            self.active = guid
            self.schemes.setdefault(guid, "High performance")   # visible once it is in use
            return Result(0)
        if verb == "-duplicatescheme":
            if args[1] != STOCK:
                return Result(1)
            self.duplicates += 1
            guid = f"00000000-0000-0000-0000-{self.duplicates:012d}"
            self.schemes[guid] = "High performance"
            return Result(0, f"Power Scheme GUID: {guid}  (High performance)\n")
        if verb in ("-list", "-l"):
            lines = ["Existing Power Schemes (* Active)", ""]
            for guid, name in self.schemes.items():
                mark = " *" if guid == self.active else ""
                lines.append(f"Power Scheme GUID: {guid}  ({name}){mark}")
            return Result(0, "\n".join(lines) + "\n")
        return Result(1)


class BrokenStockScheme(unittest.TestCase):
    """The stock scheme exists but cannot be activated by GUID."""

    def setUp(self):
        self.cfg = FakePowercfg(stock_activates=False)
        self.real = sf.powercfg
        sf.powercfg = self.cfg

    def tearDown(self):
        sf.powercfg = self.real

    def test_first_click_copies_the_stock_scheme_once(self):
        self.assertTrue(sf.set_high_performance())
        self.assertEqual(self.cfg.duplicates, 1)
        self.assertEqual(len(self.cfg.schemes), 2)

    def test_second_click_reuses_the_copy(self):
        self.assertTrue(sf.set_high_performance())
        copy = self.cfg.active
        self.assertNotEqual(copy, STOCK)
        self.cfg.active = BALANCED          # user switched away (or RESTORE put it back)
        self.assertTrue(sf.set_high_performance())
        self.assertEqual(self.cfg.duplicates, 1, "a second copy of the scheme was created")
        self.assertEqual(self.cfg.active, copy)
        self.assertEqual(len(self.cfg.schemes), 2)

    def test_repeated_clicks_while_running_create_nothing(self):
        for _ in range(3):
            self.assertTrue(sf.set_high_performance())
        self.assertEqual(self.cfg.duplicates, 1)


class WorkingStockScheme(unittest.TestCase):
    def setUp(self):
        self.cfg = FakePowercfg(stock_activates=True)
        self.real = sf.powercfg
        sf.powercfg = self.cfg

    def tearDown(self):
        sf.powercfg = self.real

    def test_stock_scheme_is_used_without_copying(self):
        self.assertTrue(sf.set_high_performance())
        self.assertEqual(self.cfg.duplicates, 0)
        self.assertEqual(self.cfg.active, STOCK)

    def test_nothing_available_is_reported_not_claimed(self):
        sf.powercfg = lambda *a: Result(1)      # no stock scheme, no list, no copy
        self.assertFalse(sf.set_high_performance())


if __name__ == "__main__":
    unittest.main(verbosity=2)
