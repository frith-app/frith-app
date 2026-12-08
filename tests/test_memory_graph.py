"""The memory graph's static wiring: the vendored shiel-graph component under static/graph,
its integration entry, and the pages that mount or feed it.
Run:  venv/bin/python -m unittest discover tests"""
import os
import re
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATIC = os.path.join(ROOT, "static")


class MemoryGraph(unittest.TestCase):
    def read(self, *parts):
        with open(os.path.join(STATIC, *parts), encoding="utf-8") as f:
            return f.read()

    def test_component_vendored(self):
        for name in ("palette.js", "simulation.js", "renderer.js", "graph-view.js", "graph-view.css"):
            with self.subTest(name):
                self.assertGreater(len(self.read("graph", name)), 500)
        self.assertIn("export function createGraphView", self.read("graph", "graph-view.js"))
        self.assertIn("export function createSimulation", self.read("graph", "simulation.js"))
        self.assertIn("export function createFolderPalette", self.read("graph", "palette.js"))

    def test_integration_entry(self):
        text = self.read("graph", "shiel-graph.js")
        self.assertIn('from "./graph-view.js"', text)
        self.assertIn("window.ShielGraph", text)
        self.assertIn("window.ShielMemoryGraph", text)
        self.assertIn("shiel.graph.slots.v1", text)          # persisted palette key
        for helper in ("nodeFor", "linkAll", "linksFor", "loadAll", "loadProfile", "paletteFor", "applyChrome"):
            with self.subTest(helper):
                self.assertRegex(text, re.compile(rf"\b{helper}\b"))

    def test_index_html_wires_graph(self):
        html = self.read("index.html")
        self.assertIn('href="graph/graph-view.css"', html)
        self.assertIn('href="graph/host.css"', html)
        self.assertRegex(html, re.compile(r'<script type="module" src="graph/shiel-graph\.js">'))

    def test_settings_mounts_and_feeds(self):
        js = self.read("settings.js")
        self.assertIn("memoryGraphSection", js)
        self.assertIn('"Memory graph"', js)                  # the nav entry
        self.assertIn("ShielMemoryGraph", js)
        for event in ("shiel:memory-written", "shiel:memory-forgotten", "shiel:memory-cleared"):
            with self.subTest(event):
                self.assertIn(event, js)

    def test_learning_announces_writes(self):
        js = self.read("learning.js")
        self.assertIn("shiel:memory-written", js)
        self.assertIn("shiel:memory-forgotten", js)

    def test_panel_mounts_inline_graph(self):
        js = self.read("panel-chat.js")
        self.assertIn("ShielMemoryGraph", js)
        self.assertIn("shiel:memory-written", js)
        self.assertIn("graphCard", js)


if __name__ == "__main__":
    unittest.main()