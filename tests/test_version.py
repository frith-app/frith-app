import importlib.util
import os
import unittest

import hermetic  # noqa: F401
import version

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_spec = importlib.util.spec_from_file_location("set_version", os.path.join(ROOT, "scripts", "set_version.py"))
set_version = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(set_version)


class Version(unittest.TestCase):
    def test_version_file_is_semver(self):
        self.assertRegex(version.__version__, set_version.SEMVER)

    def test_every_copy_matches_version_file(self):
        """The desktop app's package.json/tauri.conf.json/Cargo.toml must carry VERSION;
        run scripts/set_version.py <version> after changing it."""
        self.assertEqual(set_version.copies(), set_version.expected(version.__version__))

    def test_wix_version_orders_prereleases(self):
        w = set_version.wix_version
        self.assertEqual(w("0.1.0-alpha.3"), "0.1.0.3")
        self.assertEqual(w("0.1.0-beta.1"), "0.1.0.101")
        self.assertEqual(w("0.1.0-rc.2"), "0.1.0.202")
        self.assertEqual(w("0.1.0"), "0.1.0.300")
        with self.assertRaises(ValueError):
            w("0.1")


if __name__ == "__main__":
    unittest.main()
