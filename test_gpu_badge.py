"""Headless tests for the PROFILES GPU badge: HIGH, NOT SET and unreadable.

The badge has to report what Windows holds, not what the profile asked for, because
clearing the preference in Windows Settings leaves the saved flag behind. A failed read
has to claim nothing rather than fall back to that flag. Both methods are called on a fake
app, so no Tk window is opened and no registry value is read or written.
"""
import types
import unittest

import spaceflex as sf


class FakeLabel:
    def __init__(self):
        self.text = None
        self.color = None

    def configure(self, text=None, text_color=None):
        self.text, self.color = text, text_color


class FakeApp:
    """The two attributes the badge methods touch, plus the scan they request."""

    def __init__(self, profiles, labels):
        self.profiles = profiles
        self.pf_gpu_badge = labels
        self.scan = None
        self._gpu_badges_done = types.MethodType(sf.App._gpu_badges_done, self)

    def background_scan(self, kind, work, done, **_kw):
        self.scan = (kind, work, done)


def make_app(badge_rows):
    profiles = [
        {"name": "ONE", "process": "one.exe", "path": r"C:\Games\One\one.exe", "gpu": True},
        {"name": "TWO", "process": "two.exe", "path": r"C:\Games\Two\two.exe", "gpu": False},
        {"name": "THREE", "process": "three.exe", "path": r"C:\Games\Three\three.exe", "gpu": True},
    ]
    labels = {i: FakeLabel() for i in badge_rows}
    return FakeApp(profiles, labels), labels


class GpuBadgeTest(unittest.TestCase):
    def read_badges(self, app, reads):
        """Run the real refresh with the registry reader faked; return (kind, values, seen)."""
        seen = []

        def fake_is_high(path):
            seen.append(path)
            return reads[path]        # KeyError = the badge read a row it should not have

        saved = sf.gpu_pref_is_high
        sf.gpu_pref_is_high = fake_is_high
        try:
            sf.App.refresh_gpu_badges(app)
            self.assertIsNotNone(
                app.scan, "the badge was shown but nothing was read from the registry")
            kind, work, _done = app.scan
            return kind, work(), seen
        finally:
            sf.gpu_pref_is_high = saved

    def test_badge_paints_high_when_windows_holds_high(self):
        app, labels = make_app([0])
        kind, values, seen = self.read_badges(app, {r"C:\Games\One\one.exe": True})
        self.assertEqual(kind, "gpupref")
        self.assertEqual(values, [(0, True)])
        sf.App._gpu_badges_done(app, values)
        self.assertEqual(labels[0].text, "   GPU HIGH")
        self.assertEqual(labels[0].color, sf.ACCENT)

    def test_badge_paints_not_set_when_windows_holds_nothing(self):
        app, labels = make_app([0])
        _kind, values, _seen = self.read_badges(app, {r"C:\Games\One\one.exe": False})
        self.assertEqual(values, [(0, False)])
        sf.App._gpu_badges_done(app, values)
        self.assertEqual(labels[0].text, "   GPU NOT SET")
        self.assertEqual(labels[0].color, sf.MUTED)

    def test_badge_paints_unknown_when_the_read_fails(self):
        app, labels = make_app([0])
        _kind, values, _seen = self.read_badges(app, {r"C:\Games\One\one.exe": None})
        self.assertEqual(values, [(0, None)])
        sf.App._gpu_badges_done(app, values)
        self.assertEqual(labels[0].text, "   GPU ?")
        self.assertEqual(labels[0].color, sf.MUTED)

    def test_states_stay_distinguishable(self):
        app, labels = make_app([0, 1, 2])
        sf.App._gpu_badges_done(app, [(0, True), (1, False), (2, None)])
        self.assertEqual([labels[i].text for i in (0, 1, 2)],
                         ["   GPU HIGH", "   GPU NOT SET", "   GPU ?"])
        self.assertNotEqual(labels[0].color, labels[1].color,
                            "HIGH and NOT SET must not look the same")

    def test_a_scan_that_never_reported_claims_nothing(self):
        # The worker died, or the scan was dropped: no label may keep claiming HIGH.
        app, labels = make_app([0, 1, 2])
        sf.App._gpu_badges_done(app, None)
        sf.App._gpu_badges_done(app, [(0, True)])      # a partial result leaves the rest unknown
        self.assertEqual([labels[i].text for i in (0, 1, 2)],
                         ["   GPU HIGH", "   GPU ?", "   GPU ?"])

    def test_only_rows_that_carry_a_badge_are_read(self):
        app, labels = make_app([0, 2])
        _kind, values, seen = self.read_badges(
            app, {r"C:\Games\One\one.exe": True, r"C:\Games\Three\three.exe": False})
        self.assertEqual(values, [(0, True), (2, False)])
        self.assertEqual(seen, [r"C:\Games\One\one.exe", r"C:\Games\Three\three.exe"],
                         "the profile without a GPU setting must not be read")
        self.assertNotIn(1, labels)

    def test_no_profiles_with_gpu_means_no_read(self):
        app, _labels = make_app([])
        sf.App.refresh_gpu_badges(app)
        self.assertIsNone(app.scan, "an empty page still asked the registry")


if __name__ == "__main__":
    unittest.main(verbosity=2)
