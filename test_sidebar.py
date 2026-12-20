"""Headless widget checks for the real sidebar at the app's minimum window size.

No user input and no visible window: the root is transparent and placed off-screen, but
it is a real Tk window, so layout and hit-testing match production. Skips cleanly where
Tk cannot open a display.
"""
import tkinter as tk
import unittest

import customtkinter as ctk

import spaceflex as sf


class PageBuilderMapTest(unittest.TestCase):
    def test_every_nav_page_points_at_a_real_builder_method(self):
        # the rail resolves these by name at startup; a rename would crash the app while
        # the layout test (which only iterates the keys) stayed green
        methods = []
        for name, method in sf.PAGE_BUILDERS.items():
            build = getattr(sf.App, method, None)
            self.assertTrue(callable(build), f"{name} points at missing App.{method}")
            methods.append(method)
        self.assertEqual(len(set(methods)), len(methods))


class SidebarLayoutTest(unittest.TestCase):
    WITH_DEV = False

    def setUp(self):
        try:
            app = ctk.CTk()
        except tk.TclError as exc:
            self.skipTest(f"no Tk display: {exc}")
        self.app = app
        # registered before build_sidebar runs: a raise there skips tearDown, and the root
        # must not leak with customtkinter's DPI timers still pending
        self.addCleanup(self._close_root, app)
        self.calls = []
        app.attributes("-alpha", 0.0)            # invisible, but still mapped
        app.geometry(f"{sf.MIN_WIDTH}x{sf.MIN_HEIGHT}+2000+2000")   # off-screen
        app.minsize(sf.MIN_WIDTH, sf.MIN_HEIGHT)
        app.grid_columnconfigure(1, weight=1)
        app.grid_rowconfigure(0, weight=1)
        app.show = lambda name: None             # nav rows exist but are never clicked here
        app.copy_diagnostics = lambda: self.calls.append("copy")
        # the production bottom bar takes its row off the rail, so build it too
        bar = ctk.CTkFrame(app, height=sf.STATUS_BAR_HEIGHT, corner_radius=0)
        bar.grid(row=1, column=0, columnspan=2, sticky="ew")
        builders = {name: (lambda page: None) for name in sf.PAGE_BUILDERS}
        if self.WITH_DEV:
            builders["DEV TOOLS"] = lambda page: None
        self.rail, self.link = sf.build_sidebar(app, builders)
        # one update() is enough here: this is static layout, not the async GUI smoke the
        # AGENTS mainloop rule covers (no workers or after-dependent pages are involved)
        app.update()

    @staticmethod
    def _close_root(app):
        # customtkinter leaves DPI-scaling and titlebar timers pending; firing them after
        # destroy only prints Tcl "invalid command name" noise, so cancel them first
        for job in app.tk.eval("after info").split():
            try:
                app.after_cancel(job)
            except tk.TclError:
                pass
        try:
            app.destroy()
        except tk.TclError:
            pass                                  # already gone after a failed assertion

    def test_copy_diagnostics_is_readable_at_1000x620(self):
        # named for the literal 1000x620 the link must survive: pin the shared constants
        # so a future minimum-size change cannot quietly retarget this test
        self.assertEqual((sf.MIN_WIDTH, sf.MIN_HEIGHT), (1000, 620))
        self.assertEqual((self.app.winfo_width(), self.app.winfo_height()),
                         (sf.MIN_WIDTH, sf.MIN_HEIGHT))
        self.assertIs(self.link.master, self.rail)
        self.assertEqual(self.link.cget("text"), "COPY DIAGNOSTICS")
        self.assertEqual(self.link.winfo_ismapped(), 1)
        # rendered at least as large as requested: a squeezed link (the old bottom-bar
        # spot collapsed to a couple of pixels under an update label) fails here
        self.assertGreaterEqual(self.link.winfo_width(), self.link.winfo_reqwidth())
        self.assertGreaterEqual(self.link.winfo_height(), self.link.winfo_reqheight())
        # ...and all four rendered edges are inside the rail, so neither a narrower
        # rail nor negative/insufficient padding can clip it
        rail_left, rail_top = self.rail.winfo_rootx(), self.rail.winfo_rooty()
        link_left, link_top = self.link.winfo_rootx(), self.link.winfo_rooty()
        self.assertGreaterEqual(link_left, rail_left)
        self.assertGreaterEqual(link_top, rail_top)
        self.assertLessEqual(link_left + self.link.winfo_width(),
                             rail_left + self.rail.winfo_width())
        self.assertLessEqual(link_top + self.link.winfo_height(),
                             rail_top + self.rail.winfo_height())
        # and it sits below the last nav row rather than on top of it
        last = self.app.nav[list(self.app.nav)[-1]][0]
        self.assertGreaterEqual(self.link.winfo_rooty(),
                                last.winfo_rooty() + last.winfo_height())

    def test_click_calls_copy_diagnostics(self):
        # CTkLabel.bind forwards to its internal canvas, which is what receives the click
        self.link._canvas.event_generate("<Button-1>", x=3, y=3)
        self.app.update()
        self.assertEqual(self.calls, ["copy"])


class DevToolsSidebarTest(SidebarLayoutTest):
    """The dev build adds an eleventh row; the link must still clear it."""
    WITH_DEV = True


if __name__ == "__main__":
    unittest.main(verbosity=2)
