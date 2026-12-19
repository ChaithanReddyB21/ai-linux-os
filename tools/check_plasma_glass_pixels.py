"""Offline panel/mask geometry and opacity contract. Requires PyQt6 or PyQt5 QtSvg.

Draws named native FrameSvg slices directly into memory; no display is used.
Not a compositor capture, panel placement test, or proof of run-time style selection.
"""
import argparse
from pathlib import Path

try:
    from PyQt6.QtCore import QRectF, qVersion
    from PyQt6.QtGui import QImage, QPainter
    from PyQt6.QtSvg import QSvgRenderer
except ModuleNotFoundError:
    from PyQt5.QtCore import QRectF, qVersion
    from PyQt5.QtGui import QImage, QPainter
    from PyQt5.QtSvg import QSvgRenderer

STYLE = Path(__file__).resolve().parents[1] / "desktop/plasma/dusk-glass"
SLICES = (("topleft", "top", "topright"), ("left", "center", "right"),
          ("bottomleft", "bottom", "bottomright"))


def render(svg, prefix, scale):
    # A real stretch (wider than the source tile), at integer and fractional
    # scale. Borders and the center deliberately share the same device edges.
    xs = tuple(round(x * scale) for x in (0, 10, 78, 88))
    ys = tuple(round(y * scale) for y in (0, 10, 26, 36))
    image = QImage(xs[-1], ys[-1], QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(0)
    painter = QPainter(image)
    try:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        for row, names in enumerate(SLICES):
            for col, name in enumerate(names):
                element = prefix + name
                if not svg.elementExists(element):
                    raise ValueError("Missing native slice: " + element)
                svg.render(painter, element, QRectF(xs[col], ys[row],
                           xs[col+1]-xs[col], ys[row+1]-ys[row]))
    finally:
        painter.end()
    return image


def check(style):
    cases = pixels = 0
    for variant in ("", "opaque", "solid", "translucent"):
        svg = QSvgRenderer(str(style / variant / "widgets/panel-background.svg"))
        if not svg.isValid():
            raise ValueError(f"Invalid SVG: {variant or 'default'}")
        for panel in ("", "north-"):
            for scale in (1, 1.25, 1.5, 2):
                label = f"{variant or 'default'}:{panel or 'floating'}@{scale}"
                art = render(svg, panel, scale)
                mask = render(svg, "mask-" + panel, scale)
                for y in range(art.height()):
                    for x in range(art.width()):
                        alpha = art.pixelColor(x, y).alpha()
                        coverage = mask.pixelColor(x, y).alpha()
                        # Ignore partially covered antialiased boundary pixels.
                        # Entirely unmasked pixels must have no paint. On opaque
                        # interiors, no wallpaper may bleed through at a seam.
                        if coverage == 0 and alpha > 2:
                            raise ValueError(f"{label} paint outside mask at {(x,y)}: {alpha}")
                        minimum = 180 if variant == "translucent" else 254
                        if coverage == 255 and alpha < minimum:
                            raise ValueError(f"{label} interior opacity at {(x,y)}: {alpha} < {minimum}")
                # An empty mask or a completely solid replacement is not a pass.
                for px, py in ((0, 0), (art.width()-1, 0), (0, art.height()-1),
                               (art.width()-1, art.height()-1)):
                    expected = 255 if panel or variant == "opaque" else 0
                    if mask.pixelColor(px, py).alpha() != expected:
                        raise ValueError(f"{label} wrong corner mask at {(px,py)}")
                ax, ay = art.width()//2, art.height()//2
                if mask.pixelColor(ax, ay).alpha() != 255:
                    raise ValueError(f"{label} non-solid center mask")
                if variant == "translucent" and art.pixelColor(ax, ay).alpha() >= 254:
                    raise ValueError(f"{label} not transparent at center")
                cases += 1
                pixels += art.width() * art.height()
    return cases, pixels


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--style", type=Path, default=STYLE)
    n, pixels = check(parser.parse_args().style)
    print(f"PASS: native QtSvg {qVersion()}, {n} frame/mask cases, {pixels} pixel pairs")
