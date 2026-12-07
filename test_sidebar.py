"""Headless widget checks for the real sidebar at the app's minimum window size.

No user input and no visible window: the root is transparent and placed off-screen, but
it is a real Tk window, so layout and hit-testing match production. Skips cleanly where
Tk cannot open a display.
"""
import tkinter as tk
import unittest

import spaceflex as sf

try:
    import customtkinter as ctk
except Exception:                        # pragma: no cover - only where ctk is missing
    ctk = None


class SidebarLayoutTest(unittest.TestCase):
    def setUp(self):
        if ctk is None:
            self.skipTest("customtkinter is unavailable")
        try:
            app = ctk.CTk()
        except tk.TclError as exc:
            self.skipTest(f"no Tk display: {exc}")
        self.app = app
        self.calls = []
        app.attributes("-alpha", 0.0)            # invisible, but still mapped
        app.geometry("1000x620+2000+2000")       # off-screen: nothing flashes on screen
        app.minsize(1000, 620)
        app.grid_columnconfigure(1, weight=1)
        app.grid_rowconfigure(0, weight=1)
        app.show = self.calls.append
        app.copy_diagnostics = lambda: self.calls.append("copy")
        # the production bottom bar takes 26 px off the rail's row, so build it too
        bar = ctk.CTkFrame(app, height=26, corner_radius=0)
        bar.grid(row=1, column=0, columnspan=2, sticky="ew")
        builders = {name: (lambda page: None) for name in sf.PAGE_BUILDERS}
        self.rail, self.link = sf.build_sidebar(app, builders)
        app.update()

    def tearDown(self):
        # customtkinter leaves DPI-scaling and titlebar timers pending; firing them after
        # destroy only prints Tcl "invalid command name" noise, so cancel them first
        for job in self.app.tk.eval("after info").split():
            try:
                self.app.after_cancel(job)
            except tk.TclError:
                pass
        try:
            self.app.destroy()
        except tk.TclError:
            pass                                  # already gone after a failed assertion

    def test_copy_diagnostics_is_mapped_at_1000x620(self):
        self.assertEqual((self.app.winfo_width(), self.app.winfo_height()), (1000, 620))
        self.assertIs(self.link.master, self.rail)
        self.assertEqual(self.link.cget("text"), "COPY DIAGNOSTICS")
        self.assertEqual(self.link.winfo_ismapped(), 1)
        self.assertEqual(self.link.winfo_viewable(), 1)
        # the old bottom-bar placement collapsed to 1 px when an update was offered
        self.assertGreater(self.link.winfo_width(), 1)
        self.assertGreater(self.link.winfo_height(), 1)

    def test_click_calls_copy_diagnostics(self):
        # CTkLabel.bind forwards to its internal canvas, which is what receives the click
        self.link._canvas.event_generate("<Button-1>", x=3, y=3)
        self.app.update()
        self.assertEqual(self.calls, ["copy"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
