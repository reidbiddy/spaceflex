"""Headless checks for the single-instance guard: no window is created and nothing is changed.

The mutex is a real Windows mutex; the second "copy" is a real second Python process, so the
test exercises the same CreateMutexW/ERROR_ALREADY_EXISTS path a second launch takes.
"""
import ctypes
import os
import subprocess
import sys
import unittest
import uuid

import spaceflex as sf


def child_source(name):
    return ("import spaceflex as sf; "
            f"print('BUSY' if not sf.claim_single_instance({name!r}) else 'FREE')")


class SingleInstanceTest(unittest.TestCase):
    def setUp(self):
        # a name of its own: the real app's mutex may be held by a copy the user has open,
        # and a test must not fail (or block) because of that
        self.name = "Local\\SpaceFlex_test_" + uuid.uuid4().hex

    def child(self):
        out = subprocess.run([sys.executable, "-c", child_source(self.name)],
                             capture_output=True, text=True,
                             cwd=os.path.dirname(os.path.abspath(sf.__file__)), timeout=60)
        self.assertEqual(out.returncode, 0, out.stderr)
        return out.stdout.strip()

    def release(self):
        k32 = ctypes.windll.kernel32
        k32.CloseHandle.argtypes = [ctypes.c_void_p]
        k32.CloseHandle(sf.INSTANCE_MUTEX)
        sf.INSTANCE_MUTEX = None

    def test_holder_refuses_a_second_copy_and_frees_the_name(self):
        self.assertTrue(sf.claim_single_instance(self.name))
        # the same process asking twice is refused, exactly as a second copy would be
        self.assertFalse(sf.claim_single_instance(self.name))
        # ...and a genuinely separate process sees the name held
        self.assertEqual(self.child(), "BUSY")
        self.release()
        self.assertTrue(sf.claim_single_instance(self.name))   # free once the handle is closed
        self.release()
        self.assertEqual(self.child(), "FREE")

    def main_block(self):
        with open(os.path.abspath(sf.__file__), encoding="utf-8") as f:
            src = f.read()
        return src[src.index('if __name__ == "__main__":'):]

    def test_guard_runs_before_the_window_is_built(self):
        main = self.main_block()
        self.assertIn("claim_single_instance()", main)
        self.assertLess(main.index("claim_single_instance()"), main.index("App().mainloop()"))

    def test_second_launch_of_the_autostart_copy_stays_silent(self):
        # a --minimized launch must not put a dialog over whatever the user is doing
        main = self.main_block()
        self.assertIn('"--minimized" not in sys.argv', main)
        self.assertLess(main.index('"--minimized" not in sys.argv'),
                        main.index("messagebox.showinfo"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
