"""Tests for tools/licence_gate_test.py's copy-only patching."""
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from tools import licence_gate_test as gate


class GateHelperTest(unittest.TestCase):
    def setUp(self):
        self.source = (ROOT / "spaceflex.py").read_text(encoding="utf-8")
        self.spec = (ROOT / "SpaceFlex.spec").read_text(encoding="utf-8")

    def test_patch_source_sets_fake_product_and_keeps_dev_tools_off(self):
        out = gate.patch_source(self.source)
        self.assertEqual(out.count('"product_id": "test-product",'), 1)
        self.assertNotIn('"product_id": "",', out)
        self.assertEqual(out.count('"dev_tools": False,'), 1)
        self.assertIn('APP_KEY = r"Software\\SpaceFlexGateTest"', out)
        self.assertNotIn('APP_KEY = r"Software\\SpaceFlex"', out)
        self.assertIn('name="Local\\\\SpaceFlexGateTest_instance"', out)
        self.assertNotIn('name="Local\\\\SpaceFlex_instance"', out)
        self.assertNotIn('"dev_tools": True,', out)
        self.assertEqual(len(out.splitlines()), len(self.source.splitlines()))

    def test_patch_source_can_enable_dev_tools_in_the_temp_copy(self):
        out = gate.patch_source(self.source, dev_tools=True)
        self.assertEqual(out.count('"dev_tools": True,'), 1)
        self.assertNotIn('"dev_tools": False,', out)

    def test_patch_source_replaces_a_real_product_id(self):
        real = self.source.replace('"product_id": "",', '"product_id": "real-product",', 1)
        out = gate.patch_source(real)
        self.assertIn('"product_id": "test-product",', out)
        self.assertNotIn("real-product", out)

    def test_patch_source_refuses_source_without_a_product_id(self):
        missing = self.source.replace('"product_id": "",', '', 1)
        with self.assertRaises(SystemExit):
            gate.patch_source(missing)

    def test_patch_source_refuses_a_blank_or_unsafe_product_id(self):
        with self.assertRaises(SystemExit):
            gate.patch_source(self.source, "")
        with self.assertRaises(SystemExit):
            gate.patch_source(self.source, 'x"\nimport os')

    def test_blocked_build_refuses_a_source_already_dev_tools_true(self):
        changed = self.source.replace('"dev_tools": False,', '"dev_tools": True,', 1)
        with self.assertRaises(SystemExit):
            gate.patch_source(changed, dev_tools=False)

    def test_patch_spec_renames_only_the_exe(self):
        out = gate.patch_spec(self.spec)
        self.assertIn("name='SpaceFlexGateTest'", out)
        self.assertNotIn("name='Fettle'", out)

    def test_copy_assets_includes_the_bundled_preview_and_credits(self):
        with tempfile.TemporaryDirectory() as tmp:
            gate.copy_assets(tmp)
            for name in gate.BUNDLED_ASSETS:
                copied = Path(tmp) / "assets" / name
                self.assertTrue(copied.is_file(), f"{name} must be copied for the temp spec")
                self.assertEqual(copied.read_bytes(),
                                 (ROOT / "assets" / name).read_bytes())


if __name__ == "__main__":
    unittest.main()
