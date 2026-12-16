"""Check packaged theme metadata and source color contrast, not rendered Plasma."""
import configparser
import json
import unittest
from pathlib import Path

STYLE = Path(__file__).resolve().parents[1] / "desktop/plasma/dusk-night"


def luminance(rgb):
    def linear(byte):
        value = byte / 255
        return value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4
    return sum(weight * linear(byte) for weight, byte in zip((0.2126, 0.7152, 0.0722), rgb))


class DuskStyleTests(unittest.TestCase):
    def test_native_style_is_static_and_uses_system_fallback(self):
        self.assertEqual({item.name for item in STYLE.iterdir()}, {"metadata.json", "colors", "plasmarc"})
        metadata = json.loads((STYLE / "metadata.json").read_text(encoding="utf-8"))
        self.assertEqual(metadata["KPlugin"]["Id"], STYLE.name)
        self.assertEqual(metadata["X-Plasma-API"], "5.0")
        config = configparser.ConfigParser()
        config.read(STYLE / "plasmarc", encoding="utf-8")
        self.assertEqual(config["Settings"]["FallbackTheme"], "default")
        self.assertFalse(config["BlurBehindEffect"].getboolean("enabled"))
        self.assertTrue(config["AdaptiveTransparency"].getboolean("enabled"))

    def test_source_colors_keep_text_legible(self):
        config = configparser.ConfigParser()
        config.read(STYLE / "colors", encoding="utf-8")
        for surface in ("Window", "View", "Button", "Selection", "Tooltip"):
            section = config[f"Colors:{surface}"]
            for bg in ("BackgroundNormal", "BackgroundAlternate"):
                for fg in ("ForegroundNormal", "ForegroundInactive"):
                    with self.subTest(surface=surface, bg=bg, fg=fg):
                        a, b = sorted(luminance(tuple(map(int, section[key].split(",")))) for key in (bg, fg))
                        self.assertGreaterEqual((b + 0.05) / (a + 0.05), 4.5)
