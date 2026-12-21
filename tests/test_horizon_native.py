"""Structural checks always run; Qt tests rasterize the actual selected slices, not a GUI."""
import configparser
import json
import sys
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tools'))
import render_horizon_task_asset as design
from test_dusk_glass_contrast import contrast

STYLE = ROOT / 'desktop/plasma/dusk-horizon'
BASE = STYLE.parent / 'dusk-glass'
try:
    from check_plasma_glass_pixels import QSvgRenderer, render
except ImportError:
    QSvgRenderer = None


class HorizonTests(unittest.TestCase):
    def test_theme_is_opt_in_and_opaque_asset_falls_back_to_unchanged_base(self):
        meta = json.loads((STYLE / 'metadata.json').read_bytes())
        self.assertEqual(meta['KPlugin']['Id'], STYLE.name)
        self.assertFalse(meta['KPlugin'].get('EnabledByDefault', False))
        cfg = configparser.ConfigParser()
        cfg.read(STYLE / 'plasmarc')
        self.assertEqual(cfg['Settings']['FallbackTheme'], BASE.name)
        self.assertTrue(cfg['AdaptiveTransparency'].getboolean('enabled'))
        for variant in ('', 'solid', 'opaque'):
            panel = Path(variant) / 'widgets/panel-background.svg'
            self.assertFalse((STYLE / panel).exists())
            center = ET.parse(BASE / panel).find(".//*[@id='center']")
            self.assertEqual(float(center.get('fill-opacity', '1')), 1)

    def test_task_asset_matches_generator_and_rejects_active_content(self):
        data = (STYLE/'widgets/tasks.svg').read_text()
        self.assertEqual(data, design.generate())
        svg = ET.fromstring(data)
        tags = {el.tag.split('}')[-1] for el in svg.iter()}
        self.assertEqual(tags, {'svg','g','rect','path'})
        ids = [el.attrib['id'] for el in svg.iter() if 'id' in el.attrib]
        self.assertEqual(len(set(ids)), len(ids))
        self.assertTrue({f'{s}-{e}' for s in design.STATES for e in design.EDGES} <= set(ids))
        self.assertNotIn('center', ids)  # unopened launcher background is empty
        self.assertTrue({f'group-expander-{d}' for d in ('left','right','top','bottom')} <= set(ids))

    def test_strong_text_and_indicator_contrast_on_both_panel_centers(self):
        config = configparser.ConfigParser()
        config.read(STYLE/'colors')
        palette = config['Colors:Window']
        panel = ET.parse(STYLE/'translucent/widgets/panel-background.svg')
        for el_id in ('center','north-center'):
            node = panel.find(f".//*[@id='{el_id}']")
            a = float(node.attrib['fill-opacity'])
            self.assertLess(a, 1)
            for backdrop in (0,255):
                bg = tuple(round(a*c + (1-a)*backdrop) for c in bytes.fromhex(node.attrib['fill'][1:]))
                for role in ('ForegroundNormal','ForegroundInactive'):
                    self.assertGreaterEqual(contrast(tuple(map(int,palette[role].split(','))), bg), 4.5)
                # Indicators need contrast against the raised tile too, not just raw glass.
                for state, ink in (('focus','b5d1ff'),('attention','f2d19b'),('minimized','cbd6ec')):
                    tint, opacity = design.FILLS[state]
                    tile = tuple(round(opacity*c + (1-opacity)*b) for c,b in zip(bytes.fromhex(tint[1:]),bg))
                    self.assertGreaterEqual(contrast(bytes.fromhex(ink),tile),3)

    @unittest.skipUnless(QSvgRenderer, 'QtSvg unavailable')
    def test_rasterized_states_are_distinct_even_without_color(self):
        svg = QSvgRenderer(str(STYLE/'widgets/tasks.svg'))
        self.assertTrue(svg.isValid())
        for scale in (1,1.25,1.5,2,3):
            masks = []
            for state in design.STATES:
                art = render(svg,state+'-',scale)
                # The bottom third records the physical outlines, discarding the tint.
                bits = tuple(art.pixelColor(x,y).alpha() > 160
                             for y in range(2*art.height()//3, art.height()) for x in range(art.width()))
                masks.append(bits)
            self.assertEqual(len(set(masks)),5)
            self.assertGreater(sum(masks[1]),sum(masks[0]))

    @unittest.skipUnless(QSvgRenderer, 'QtSvg unavailable')
    def test_translucent_panel_and_mask_remain_aligned_across_scale(self):
        svg = QSvgRenderer(str(STYLE/'translucent/widgets/panel-background.svg'))
        self.assertTrue(svg.isValid())
        for prefix in ('','north-'):
            for scale in (1,1.25,1.5,2,3):
                art, mask = render(svg,prefix,scale), render(svg,'mask-'+prefix,scale)
                for y in range(art.height()):
                    for x in range(art.width()):
                        a,m = art.pixelColor(x,y).alpha(), mask.pixelColor(x,y).alpha()
                        if m == 0: self.assertLessEqual(a, 2)
                        if m == 255: self.assertGreaterEqual(a, 195)
                self.assertLess(art.pixelColor(art.width()//2,art.height()//2).alpha(), 254)
