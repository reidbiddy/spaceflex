"""Headless regression checks for the Fettle design system.

Pins the canvas width, graph paint order, honest graph start state and in-bounds live
dots, page-number/header metadata, and the rail's footer access label. Two of these were
real shipped defects: Tk's default 378px canvas width squeezed the third overview card
out of the window, and each series' fill painted with its line so the memory fill covered
the CPU trace.
"""
import tkinter as tk
import unittest
from types import SimpleNamespace

import spaceflex as sf


class CanvasRootTest(unittest.TestCase):
    def setUp(self):
        try:
            root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(f"no Tk display: {exc}")
        self.addCleanup(root.destroy)
        root.attributes("-alpha", 0.0)
        root.geometry("320x200+2000+2000")
        self.root = root


class CanvasRequestWidthTest(CanvasRootTest):
    def test_gauges_do_not_demand_a_378px_width(self):
        # Tk::Canvas defaults to width=378. Three of those plus padding is wider than
        # the content area, so the last overview card collapsed to a sliver.
        for factory in (sf.SegBar, sf.Graph, sf.Meter):
            widget = factory(self.root)
            self.assertLess(widget.winfo_reqwidth(), 20,
                            f"{factory.__name__} still requests its default canvas width")


class GraphPaintOrderTest(CanvasRootTest):
    def setUp(self):
        super().setUp()
        self.graph = sf.Graph(self.root)
        self.graph.pack(fill="both", expand=True)
        self.root.update()
        for i in range(5):              # real samples only; memory is the higher series
            self.graph.push(10 + i, 80 + i)
        self.root.update()

    def test_both_fills_are_below_every_line(self):
        items = self.graph.find_all()
        polygons = [i for i in items if self.graph.type(i) == "polygon"]
        lines = [i for i in items if self.graph.type(i) == "line"]
        self.assertEqual(len(polygons), 2, "expected one area fill per series")
        self.assertTrue(polygons and lines)
        self.assertLess(max(polygons), min(lines),
                        "a series fill is painted over a line")

    def test_both_series_lines_are_drawn(self):
        lines = [i for i in self.graph.find_all() if self.graph.type(i) == "line"]
        bold = [i for i in lines if float(self.graph.itemcget(i, "width")) == 2.0]
        colors = {self.graph.itemcget(i, "fill").lower() for i in bold}
        self.assertEqual(len(bold), 2, "one of CPU / MEM has no history line")
        self.assertEqual(colors, {sf.ACCENT.lower(), sf.LINE2.lower()})


class GraphHonestyTest(CanvasRootTest):
    def test_no_samples_means_no_trace(self):
        graph = sf.Graph(self.root)
        graph.pack(fill="both", expand=True)
        self.root.update()
        self.assertEqual([i for i in graph.find_all() if graph.type(i) == "polygon"], [])
        self.assertTrue(any(graph.type(i) == "text" and "COLLECTING" in graph.itemcget(i, "text")
                            for i in graph.find_all()))
        graph.push(12, 34)
        self.root.update()
        self.assertEqual([i for i in graph.find_all() if graph.type(i) == "polygon"], [],
                         "one real sample must not be stretched into fabricated history")
        for _ in range(11):
            graph.push(30, 40)
        self.root.update()
        self.assertFalse(any(graph.type(i) == "text" and "COLLECTING" in graph.itemcget(i, "text")
                             for i in graph.find_all()))

    def test_live_dots_stay_inside_the_canvas_at_both_extremes(self):
        graph = sf.Graph(self.root)
        graph.configure(height=200)
        graph.pack(fill="both", expand=True)
        self.root.update()
        graph.push(0, 100)
        self.root.update()
        h = graph.winfo_height()
        ovals = [i for i in graph.find_all() if graph.type(i) == "oval"]
        self.assertEqual(len(ovals), 4)          # ring + core for each series
        for item in ovals:
            _x1, y1, _x2, y2 = graph.coords(item)
            self.assertGreaterEqual(y1, 0)
            self.assertLessEqual(y2, h)


class PageChromeTest(unittest.TestCase):
    def test_page_numbers_and_header_titles_are_unique(self):
        numbers = [meta["no"] for meta in sf.PAGE_META.values()]
        self.assertEqual(sorted(numbers), list(range(1, len(numbers) + 1)))
        titles = [meta["title"] for meta in sf.PAGE_META.values()]
        self.assertEqual(len(titles), len(set(titles)))
        for name, meta in sf.PAGE_META.items():
            self.assertTrue(meta["eyebrow"], f"{name} has no header eyebrow")

    def test_every_page_belongs_to_a_rail_section(self):
        for name in sf.PAGE_META:
            self.assertNotEqual(sf.nav_section(name), "MORE",
                                f"{name} would land in the fallback rail section")


class FooterAccessTest(unittest.TestCase):
    class Label:
        def __init__(self):
            self.text = None

        def configure(self, text=None):
            self.text = text

    def test_refresh_access_updates_the_rail_footer(self):
        app = SimpleNamespace(access="trial", access_lbl=self.Label())
        app.compute_access = lambda: "licensed"
        app.refresh_nav_locks = lambda: None
        app.access_label = lambda: "LICENSED" if app.access == "licensed" else "TRIAL"
        sf.App.refresh_access(app)
        self.assertEqual(app.access, "licensed")
        self.assertIn("LICENSED", app.access_lbl.text,
                      "the rail kept the stale trial badge after activation")


if __name__ == "__main__":
    unittest.main(verbosity=2)
