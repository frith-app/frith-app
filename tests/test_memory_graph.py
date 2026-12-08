"""The memory graph's static wiring."""
import os
import unittest

STATIC = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "static")


class MemoryGraph(unittest.TestCase):
    def read(self, name):
        with open(os.path.join(STATIC, name), encoding="utf-8") as f:
            return f.read()

    def test_wired_into_sidebar(self):
        html = self.read("index.html")
        for part in ('id="memoryBtn"', 'id="view-memory"', 'src="memory-graph.js"'):
            self.assertIn(part, html)
        self.assertIn("window.MemoryGraph = ", self.read("memory-graph.js"))
        self.assertIn('h === "#memory"', self.read("app.js"))


if __name__ == "__main__":
    unittest.main()
