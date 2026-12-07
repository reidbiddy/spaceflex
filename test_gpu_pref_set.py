"""Headless tests for gpu_pref_set: the write, the delete and a read-back that disagrees.

The registry is faked, so nothing reaches the real HKCU key. The fake can keep an existing
value untouched or raise a denial, which is how the read-back check gets something to
catch. The exe is a temp file because gpu_pref_target only accepts an existing .exe.
"""
import os
import shutil
import tempfile
import unittest
from contextlib import nullcontext
from unittest import mock

import spaceflex as sf


class FakeWinreg:
    """One HKCU key holding name -> string data, plus the calls that touched it."""

    HKEY_CURRENT_USER = 0x80000001
    REG_SZ = 1
    KEY_SET_VALUE = 0x0002

    def __init__(self, values=None, key_exists=True, ignore_set=False, ignore_delete=False,
                 deny_create=False, deny_set=False, deny_delete=False):
        self.values = dict(values or {})
        self.key_exists = key_exists
        self.opens = []
        self.created = []
        self.set_calls = []
        self.deletes = []
        self.ignore_set = ignore_set
        self.ignore_delete = ignore_delete
        self.deny_create = deny_create
        self.deny_set = deny_set
        self.deny_delete = deny_delete

    def CreateKeyEx(self, root, path, reserved=0, access=0):
        self.created.append((root, path, access))
        if self.deny_create:
            raise PermissionError(13, "Access is denied")
        self.key_exists = True
        return nullcontext()

    def OpenKey(self, root, path):
        self.opens.append((root, path))
        if not self.key_exists:
            raise FileNotFoundError(2, "The system cannot find the file specified")
        return nullcontext()

    def EnumValue(self, _key, index):
        names = list(self.values)
        if index >= len(names):
            raise OSError(259, "No more data is available")
        name = names[index]
        return name, self.values[name], self.REG_SZ

    def SetValueEx(self, _key, name, _reserved, kind, data):
        self.set_calls.append((name, data, kind))
        if self.deny_set:
            raise PermissionError(13, "Access is denied")
        if not self.ignore_set:
            self.values[name] = data

    def DeleteValue(self, _key, name):
        self.deletes.append(name)
        if self.deny_delete:
            raise PermissionError(13, "Access is denied")
        if name not in self.values:
            raise FileNotFoundError(2, "The system cannot find the file specified")
        if not self.ignore_delete:
            self.values.pop(name)


class GpuPrefSetTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="sf_gpu_")
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.exe = os.path.join(self.dir, "One.exe")
        with open(self.exe, "wb") as f:
            f.write(b"MZ")
        self.target = sf.gpu_pref_target(self.exe)
        self.assertTrue(self.target, "the temp .exe must pass gpu_pref_target")
        self.stored = self.target.upper()       # Windows' own spelling, differently cased
        self.other = os.path.join(self.dir, "Other.exe").upper()   # a second app's entry
        # _gpu_prefs and gpu_pref_set match paths on normcase. Windows lowercases; fake
        # that so the spelling reuse is proved on every platform, not only on NTFS.
        normcase = mock.patch.object(sf.os.path, "normcase", lambda p: str(p).lower())
        normcase.start()
        self.addCleanup(normcase.stop)

    def fake_registry(self, **kwargs):
        fake = FakeWinreg(**kwargs)
        patcher = mock.patch.object(sf, "winreg", fake)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.assertIs(sf.winreg, fake, "the real registry must never be reachable")
        return fake

    def test_on_writes_high_performance_under_the_spelling_windows_stores(self):
        fake = self.fake_registry(values={self.other: "GpuPreference=1;",
                                          self.stored: "GpuPreference=1;"})
        self.assertTrue(sf.gpu_pref_set(self.exe, True))
        self.assertEqual(fake.set_calls, [(self.stored, "GpuPreference=2;", fake.REG_SZ)])
        self.assertEqual(fake.values, {self.stored: "GpuPreference=2;",
                                       self.other: "GpuPreference=1;"},
                         "only the matching entry may change, under its existing spelling")
        self.assertEqual(fake.created,
                         [(fake.HKEY_CURRENT_USER, sf.GPUPREF_KEY, fake.KEY_SET_VALUE)])
        self.assertTrue(sf.gpu_pref_is_high(self.exe),
                        "the read-back must agree with the value just written")

    def test_the_first_ever_write_creates_the_key_and_stores_the_value(self):
        fake = self.fake_registry(key_exists=False)
        self.assertTrue(sf.gpu_pref_set(self.exe, True))
        self.assertEqual(fake.created,
                         [(fake.HKEY_CURRENT_USER, sf.GPUPREF_KEY, fake.KEY_SET_VALUE)])
        self.assertEqual(fake.set_calls, [(self.target, "GpuPreference=2;", fake.REG_SZ)])
        self.assertEqual(fake.values, {self.target: "GpuPreference=2;"})

    def test_on_with_no_stored_choice_writes_the_absolute_path(self):
        fake = self.fake_registry()
        self.assertTrue(sf.gpu_pref_set(self.exe, True))
        self.assertEqual(fake.set_calls, [(self.target, "GpuPreference=2;", fake.REG_SZ)])
        self.assertEqual(fake.values, {self.target: "GpuPreference=2;"})

    def test_off_deletes_the_spelling_windows_stores(self):
        fake = self.fake_registry(values={self.other: "GpuPreference=1;",
                                          self.stored: "GpuPreference=2;"})
        self.assertTrue(sf.gpu_pref_set(self.exe, False))
        self.assertEqual(fake.deletes, [self.stored])
        self.assertEqual(fake.set_calls, [])
        self.assertEqual(fake.values, {self.other: "GpuPreference=1;"},
                         "the stored spelling goes, the other app's entry stays")
        self.assertFalse(sf.gpu_pref_is_high(self.exe))

    def test_a_path_windows_cannot_key_is_rejected_before_the_registry_is_opened(self):
        fake = self.fake_registry()
        self.assertFalse(sf.gpu_pref_set(os.path.join(self.dir, "notes.txt"), True))
        self.assertEqual(fake.opens, [], "the key must not even be opened for a path it cannot use")
        self.assertEqual(fake.created, [])
        self.assertEqual(fake.set_calls, [])

    def test_a_missing_exe_is_rejected_before_the_registry_is_opened(self):
        fake = self.fake_registry()
        self.assertFalse(sf.gpu_pref_set(os.path.join(self.dir, "Gone.exe"), True))
        self.assertEqual(fake.opens, [])
        self.assertEqual(fake.created, [])

    def test_a_denied_key_creation_is_reported_as_failure(self):
        fake = self.fake_registry(key_exists=False, deny_create=True)
        self.assertFalse(sf.gpu_pref_set(self.exe, True))
        self.assertEqual(fake.set_calls, [])
        self.assertEqual(fake.values, {}, "a key that could not be created holds nothing")

    def test_no_registry_module_reports_failure(self):
        with mock.patch.object(sf, "winreg", None):
            self.assertFalse(sf.gpu_pref_set(self.exe, True))

    def test_off_with_nothing_stored_reports_success_without_deleting(self):
        fake = self.fake_registry()
        self.assertTrue(sf.gpu_pref_set(self.exe, False))
        self.assertEqual(fake.deletes, [], "nothing was there to delete")

    def test_a_write_windows_ignores_is_reported_as_failure(self):
        fake = self.fake_registry(values={self.stored: "GpuPreference=1;"},
                                  ignore_set=True)
        self.assertFalse(sf.gpu_pref_set(self.exe, True),
                         "an accepted call that left the old value must not report success")
        self.assertEqual(fake.values[self.stored], "GpuPreference=1;")

    def test_a_delete_windows_ignores_is_reported_as_failure(self):
        fake = self.fake_registry(values={self.stored: "GpuPreference=2;"},
                                  ignore_delete=True)
        self.assertFalse(sf.gpu_pref_set(self.exe, False))
        self.assertTrue(sf.gpu_pref_is_high(self.exe))

    def test_a_denied_write_is_reported_as_failure(self):
        fake = self.fake_registry(deny_set=True)
        self.assertFalse(sf.gpu_pref_set(self.exe, True))
        self.assertEqual(fake.values, {}, "a denied write must leave the key empty")

    def test_a_denied_delete_is_reported_as_failure(self):
        fake = self.fake_registry(values={self.stored: "GpuPreference=2;"},
                                  deny_delete=True)
        self.assertFalse(sf.gpu_pref_set(self.exe, False))
        self.assertTrue(sf.gpu_pref_is_high(self.exe),
                        "the denied delete must leave the high-performance value in place")


if __name__ == "__main__":
    unittest.main(verbosity=2)
