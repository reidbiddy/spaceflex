"""Headless tests for set_high_performance: nothing here touches real powercfg.

The fake stands in for a machine where the stock High Performance scheme cannot be
activated directly, and it mimics the two behaviours that make reuse hard:

  * `powercfg -list` only shows a scheme while it is in use, so a copy left behind after
    the plan was switched away is invisible there;
  * scheme names are localized, so the stock name is not a stable marker.

Names and the remembered-GUID store are parameters, so the same behaviour is checked on a
non-English Windows.
"""
import unittest

import spaceflex as sf

STOCK = sf.HIGH_PERF
BALANCED = sf.BALANCED


class Result:
    def __init__(self, returncode, stdout=""):
        self.returncode, self.stdout = returncode, stdout


class FakePowercfg:
    def __init__(self, stock_activates, copy_name="High performance"):
        self.stock_activates = stock_activates
        self.copy_name = copy_name          # what -duplicatescheme names the copy
        self.schemes = {BALANCED: "Balanced"}
        self.active = BALANCED
        self.duplicates = 0

    def listed(self):
        # what Windows shows: the built-in Balanced plan, plus whatever is in use
        return {BALANCED, self.active}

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
            self.schemes.setdefault(guid, self.copy_name)
            return Result(0)
        if verb == "-duplicatescheme":
            if args[1] != STOCK:
                return Result(1)
            self.duplicates += 1
            guid = f"00000000-0000-0000-0000-{self.duplicates:012d}"
            self.schemes[guid] = self.copy_name
            return Result(0, f"Power Scheme GUID: {guid}  ({self.copy_name})\n")
        if verb == "-changename":
            if args[1] not in self.schemes:
                return Result(1)
            self.schemes[args[1]] = args[2]
            return Result(0)
        if verb in ("-list", "-l"):
            lines = ["Existing Power Schemes (* Active)", ""]
            for guid in self.listed():
                mark = " *" if guid == self.active else ""
                lines.append(f"Power Scheme GUID: {guid}  ({self.schemes[guid]}){mark}")
            return Result(0, "\n".join(lines) + "\n")
        return Result(1)


class FakeCase(unittest.TestCase):
    stock_activates = False
    copy_name = "High performance"

    def setUp(self):
        self.cfg = FakePowercfg(self.stock_activates, self.copy_name)
        self.memory = {}
        self.saved = (sf.powercfg, sf.remembered_plan, sf.remember_plan)
        sf.powercfg = self.cfg
        sf.remembered_plan = lambda: self.memory.get("plan")
        sf.remember_plan = lambda guid: self.memory.__setitem__("plan", guid)

    def tearDown(self):
        sf.powercfg, sf.remembered_plan, sf.remember_plan = self.saved


class BrokenStockScheme(FakeCase):
    """The stock scheme exists but cannot be activated by GUID."""

    def test_first_click_copies_the_stock_scheme_once(self):
        self.assertTrue(sf.set_high_performance())
        self.assertEqual(self.cfg.duplicates, 1)
        self.assertEqual(len(self.cfg.schemes), 2)
        self.assertEqual(self.memory["plan"], self.cfg.active)

    def test_copy_is_hidden_from_the_list_once_the_plan_is_switched_away(self):
        self.assertTrue(sf.set_high_performance())
        copy = self.cfg.active
        self.cfg.active = BALANCED          # RESTORE, or the user picking Balanced again
        self.assertNotIn(copy, self.cfg.listed())
        self.assertIsNone(sf.find_plan(sf.PLAN_NAME), "the list is not a reliable lookup")

    def test_second_click_reuses_the_remembered_copy(self):
        self.assertTrue(sf.set_high_performance())
        copy = self.cfg.active
        self.cfg.active = BALANCED
        self.assertTrue(sf.set_high_performance())
        self.assertEqual(self.cfg.duplicates, 1, "a second copy of the scheme was created")
        self.assertEqual(self.cfg.active, copy)
        self.assertEqual(len(self.cfg.schemes), 2)

    def test_stale_remembered_guid_is_replaced(self):
        self.assertTrue(sf.set_high_performance())
        self.cfg.schemes.pop(self.cfg.active)       # user deleted the copy themselves
        self.cfg.active = BALANCED
        self.memory["plan"] = "11111111-1111-1111-1111-111111111111"
        self.assertTrue(sf.set_high_performance())
        self.assertEqual(self.cfg.duplicates, 2, "expected one fresh copy, not a failure")
        self.assertEqual(self.memory["plan"], self.cfg.active)

    def test_repeated_clicks_while_running_create_nothing(self):
        for _ in range(3):
            self.assertTrue(sf.set_high_performance())
        self.assertEqual(self.cfg.duplicates, 1)


class WorkingStockScheme(FakeCase):
    stock_activates = True

    def test_stock_scheme_is_used_without_copying(self):
        self.assertTrue(sf.set_high_performance())
        self.assertEqual(self.cfg.duplicates, 0)
        self.assertEqual(self.cfg.active, STOCK)

    def test_nothing_available_is_reported_not_claimed(self):
        sf.powercfg = lambda *a: Result(1)      # no stock scheme, no list, no copy
        sf.remembered_plan = lambda: None
        self.assertFalse(sf.set_high_performance())


class NonEnglishWindows(FakeCase):
    """Stock scheme and copy carry a localized name; only our marker stays ASCII."""

    copy_name = "Höchstleistung"

    def test_copy_is_renamed_to_the_locale_proof_marker(self):
        self.assertTrue(sf.set_high_performance())
        self.assertEqual(self.cfg.schemes[self.cfg.active], sf.PLAN_NAME)

    def test_second_click_reuses_it_without_matching_the_local_name(self):
        self.assertTrue(sf.set_high_performance())
        copy = self.cfg.active
        self.cfg.active = BALANCED
        self.assertTrue(sf.set_high_performance())
        self.assertEqual(self.cfg.duplicates, 1, "the localized name broke copy reuse")
        self.assertEqual(self.cfg.active, copy)
        self.assertEqual(len(self.cfg.schemes), 2)

    def test_localized_stock_scheme_still_counts_as_applied(self):
        self.cfg.schemes[STOCK] = "Höchstleistung"
        self.cfg.active = STOCK
        self.cfg.stock_activates = True
        self.assertTrue(sf.set_high_performance())
        self.assertEqual(self.cfg.duplicates, 0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
