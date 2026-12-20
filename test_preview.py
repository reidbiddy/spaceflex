"""Headless tests for the DISPLAY preview: bundled game photo, source labels, overrides."""
import os
import tempfile
import unittest
from unittest import mock

from PIL import Image

import spaceflex as sf


class PreviewAssetTest(unittest.TestCase):
    def test_repo_bundled_asset_is_a_wide_jpeg(self):
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets", "preview.jpg")
        self.assertTrue(os.path.isfile(path), "the DISPLAY preview asset must ship in assets/")
        with Image.open(path) as im:
            self.assertEqual(im.format, "JPEG")
            self.assertGreater(im.width, im.height)
            self.assertGreaterEqual(im.width / im.height, 1.6)


class LoadBaseSceneTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="fettle_preview_")
        self.addCleanup(self.tmp.cleanup)
        self.app = os.path.join(self.tmp.name, "app")
        self.bundle = os.path.join(self.tmp.name, "bundle")
        os.makedirs(os.path.join(self.app, "assets"))
        os.makedirs(os.path.join(self.bundle, "assets"))
        self.bundled = os.path.join(self.bundle, "assets", "preview.jpg")
        self.write_image(self.bundled, (240, 120), (20, 60, 220), "JPEG")

    @staticmethod
    def write_image(path, size, color, fmt):
        Image.new("RGB", size, color).save(path, fmt)

    def load(self):
        def resource(name):
            return os.path.join(self.bundle, name)
        with mock.patch.object(sf, "app_dir", lambda: self.app), \
                mock.patch.object(sf, "resource_path", resource):
            return sf.load_base_scene(640, 300)

    def test_bundled_photo_is_the_default(self):
        im, source = self.load()
        self.assertEqual((im.size, source), ((640, 300), "bundled"))
        r, g, b = im.getpixel((320, 150))
        self.assertGreater(b, r, "the bundled photo must be what the preview shows by default")

    def test_user_preview_beside_the_app_wins(self):
        self.write_image(os.path.join(self.app, "preview.png"), (240, 120), (20, 220, 40), "PNG")
        im, source = self.load()
        self.assertEqual(source, "user")
        r, g, b = im.getpixel((320, 150))
        self.assertGreater(g, b, "a user-supplied preview must override the bundled photo")

    def test_user_preview_in_assets_beside_the_app_wins(self):
        self.write_image(os.path.join(self.app, "assets", "preview.jpg"), (240, 120),
                         (220, 40, 20), "JPEG")
        im, source = self.load()
        self.assertEqual(source, "user")
        r, g, b = im.getpixel((320, 150))
        self.assertGreater(r, b)

    def test_jpeg_user_preview_in_assets_also_wins(self):
        self.write_image(os.path.join(self.app, "assets", "preview.jpeg"), (240, 120),
                         (220, 40, 20), "JPEG")
        im, source = self.load()
        self.assertEqual(source, "user")
        r, g, b = im.getpixel((320, 150))
        self.assertGreater(r, b)

    def test_shipped_asset_in_a_source_checkout_is_still_bundled(self):
        dest = os.path.join(self.app, "assets", "preview.jpg")
        self.write_image(dest, (240, 120), (20, 60, 220), "JPEG")

        def resource(name):
            return os.path.join(self.app, name)
        with mock.patch.object(sf, "app_dir", lambda: self.app), \
                mock.patch.object(sf, "resource_path", resource):
            im, source = sf.load_base_scene(640, 300)
        self.assertEqual((im.size, source), ((640, 300), "bundled"))

    def test_missing_preview_falls_back_to_the_drawn_scene(self):
        os.remove(self.bundled)
        im, source = self.load()
        self.assertEqual((im.size, source), ((640, 300), "generated"))

    def test_corrupt_user_preview_falls_back_to_the_bundled_photo(self):
        with open(os.path.join(self.app, "preview.jpg"), "wb") as f:
            f.write(b"not an image")
        im, source = self.load()
        self.assertEqual(source, "bundled")


class PreviewCreditTest(unittest.TestCase):
    def test_full_cc_by_credit_is_available_to_the_app(self):
        text = sf.preview_credit_text()
        for part in ("SuperTuxKart", sf.PREVIEW_AUTHOR, sf.PREVIEW_SOURCE_URL,
                     sf.PREVIEW_LICENSE_URL, "CC BY 3.0", "Changes:", "preview.jpg"):
            self.assertIn(part, text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
