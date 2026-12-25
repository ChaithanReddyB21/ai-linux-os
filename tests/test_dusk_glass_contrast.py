"""Contrast guard for authored Plasma Glass center slices, not compositor QA."""
import configparser
from pathlib import Path
import unittest
import xml.etree.ElementTree as ET

STYLE = Path(__file__).resolve().parents[1] / 'desktop/plasma/dusk-glass'


def relative_luminance(rgb):
    def linear(channel):
        s = channel / 255
        return s / 12.92 if s <= 0.04045 else ((s + 0.055) / 1.055) ** 2.4
    return sum(linear(c) * weight for c, weight in zip(rgb, (0.2126, 0.7152, 0.0722)))


def contrast(a, b):
    low, high = sorted((relative_luminance(a), relative_luminance(b)))
    return (high + 0.05) / (low + 0.05)


class GlassContrastTests(unittest.TestCase):
    def test_panel_text_and_focus_over_black_and_white(self):
        colors = configparser.ConfigParser()
        colors.read(STYLE / 'colors', encoding='utf-8')
        palette = colors['Colors:Window']
        for variant in ('', 'opaque', 'solid', 'translucent'):
            image = ET.parse(STYLE / variant / 'widgets/panel-background.svg')
            for panel in ('center', 'north-center'):
                shape = image.find(f".//*[@id='{panel}']")
                self.assertIsNotNone(shape)
                rgb = bytes.fromhex(shape.attrib['fill'].removeprefix('#'))
                self.assertEqual(len(rgb), 3)
                alpha = float(shape.attrib.get('fill-opacity', '1'))
                for backdrop in (0, 255):
                    # sRGB blend bound for a solid center slice without any
                    # extra effects, edge highlights, or compositor overlays.
                    background = [round(alpha * c + (1 - alpha) * backdrop) for c in rgb]
                    for role, target in (('ForegroundNormal', 4.5), ('ForegroundInactive', 4.5),
                                         ('DecorationFocus', 3.0)):
                        with self.subTest(variant=variant, panel=panel, backdrop=backdrop, role=role):
                            foreground = [int(c) for c in palette[role].split(',')]
                            self.assertGreaterEqual(contrast(foreground, background), target)
