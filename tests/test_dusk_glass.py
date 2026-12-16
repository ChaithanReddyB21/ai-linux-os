"""Source contracts for the optional Plasma style (not a KWin render test)."""
import configparser
import json
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

STYLE = Path(__file__).resolve().parents[1] / "desktop/plasma/dusk-glass"
VARIANTS = ("", "translucent", "solid", "opaque")
SLICES = ("topleft", "top", "topright", "left", "center", "right",
          "bottomleft", "bottom", "bottomright")
SVG = "{http://www.w3.org/2000/svg}"


class DuskGlassTests(unittest.TestCase):
    def test_glass_is_a_separate_opt_in_package(self):
        metadata = json.loads((STYLE / "metadata.json").read_text(encoding="utf-8"))
        self.assertEqual(metadata["KPlugin"]["Id"], STYLE.name)
        self.assertEqual(metadata["X-Plasma-API"], "5.0")
        self.assertNotEqual(metadata["KPlugin"].get("EnabledByDefault"), True)
        cfg = configparser.ConfigParser()
        cfg.read(STYLE / "plasmarc", encoding="utf-8")
        self.assertEqual(cfg["Settings"]["FallbackTheme"], "default")
        self.assertTrue(cfg["BlurBehindEffect"].getboolean("enabled"))
        self.assertTrue(cfg["AdaptiveTransparency"].getboolean("enabled"))
        self.assertNotIn("Wallpaper", cfg)

    def test_only_translucent_art_uses_translucent_center_and_has_a_mask(self):
        for variant in VARIANTS:
            with self.subTest(variant=variant or "no blur"):
                doc = ET.parse(STYLE / variant / "widgets/panel-background.svg")
                elements = [x for x in doc.iter() if x.get("id")]
                ids = {x.get("id"): x for x in elements}
                self.assertEqual(len(ids), len(elements))
                for prefix in ("", "north-", "mask-", "mask-north-"):
                    self.assertTrue({prefix + name for name in SLICES} <= ids.keys())
                for center in ("center", "north-center"):
                    alpha = float(ids[center].get("fill-opacity", 1))
                    if variant == "translucent":
                        self.assertGreaterEqual(alpha, 0.72)
                        self.assertLess(alpha, 1)
                    else:
                        self.assertEqual(alpha, 1)
                for x in doc.iter():
                    self.assertIn(x.tag, {SVG + k for k in ("svg", "g", "path", "rect")})
                    self.assertFalse(any("href" in attr or attr.startswith("on") for attr in x.attrib))
