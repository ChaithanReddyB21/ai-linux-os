"""Uncalibrated Dusk dock graphic classifier. Private and memory-only.

Only the pinned 36x36 Dusk mark variant and scale-1 disposable viewport.
Not proof of a real Plasma render, active dock, or click path on its own.
"""
from hashlib import sha256
import re

SVG_SHA256 = "25c959f86ff1a910390dce0fd70809906ad8f10cc28fb5893ca9fcfbc3ce7990"
_HEADER = re.compile(rb"P6\n([1-9][0-9]{2,3}) ([1-9][0-9]{2,3})\n255\n")
_MIN_ICON = 24
_MAX_ICON = 64
_MAX_FRAME = 32 * 1024 * 1024
_JITTER = 2
# Distinct interior landmarks in the exact SVG's two white parallelograms,
# amber stroke and blue backing. All coordinates are on a 36x36 canvas.
_WHITE_A = ((7.8, 15.5), (9.8, 21.0), (11.7, 25.0))
_WHITE_B = ((15.5, 11.5), (17.7, 17.5), (20.0, 24.0))
_AMBER = ((26.8, 11.0), (25.7, 15.0), (24.9, 18.0))
_BLUE = ((18.0, 4.0), (4.0, 18.0), (31.0, 18.0), (18.0, 32.0),
         (30.0, 26.0), (7.0, 29.0), (11.8, 17.8))


def validate_svg(body: bytes) -> bool:
    """Accept exact immutable installed bytes, not a source path/CRLF variant."""
    return type(body) is bytes and len(body) <= 1024 and sha256(body).hexdigest() == SVG_SHA256


def _frame(src):
    if type(src) is not bytes or len(src) >= _MAX_FRAME:
        return None
    h = _HEADER.match(src)
    if not h:
        return None
    width, height = map(int, h.groups())
    if not (800 <= width <= 4096 and 540 <= height <= 2560
            and len(src) == h.end() + 3 * width * height):
        return None
    return width, height, memoryview(src)[h.end():]


def _blue(r, g, b):
    return 52 <= r <= 82 and 71 <= g <= 101 and 171 <= b <= 201


def _white(r, g, b):
    return min(r, g, b) >= 223 and max(r, g, b) - min(r, g, b) <= 26


def _amber(r, g, b):
    return 231 <= r <= 255 and 186 <= g <= 234 and 123 <= b <= 171


def _glyph(bits, stride, box):
    x0, y0, x1, y1 = box
    w, h = x1 - x0 + 1, y1 - y0 + 1

    def pixel(x, y):
        i = 3 * (y * stride + x)
        return bits[i], bits[i+1], bits[i+2]

    # At least one pixel close to each normalized stroke interior. Up to one
    # adjacent pixel allows SVG rasterization and rounding differences.
    def landmarks(points, test):
        for u, v in points:
            x, y = x0 + int(u * w / 36), y0 + int(v * h / 36)
            if not any(test(*pixel(xx, yy))
                       for xx in range(max(x0, x-1), min(x1, x+1)+1)
                       for yy in range(max(y0, y-1), min(y1, y+1)+1)):
                return False
        return True

    if not (landmarks(_WHITE_A, _white) and landmarks(_WHITE_B, _white)
            and landmarks(_AMBER, _amber) and landmarks(_BLUE, _blue)):
        return False
    # Reject tiny color chips and broad flat blobs. The extrema intentionally
    # tolerate antialiasing, but are fixed before genuine Plasma calibration.
    chalk = gold = 0
    for y in range(y0, y1+1):
        for x in range(x0, x1+1):
            rgb = pixel(x, y)
            chalk += _white(*rgb)
            gold += _amber(*rgb)
    area = w*h
    return 47*area <= 1000*chalk <= 210*area and 17*area <= 1000*gold <= 92*area


def _roi(w, h):
    # Preset scale-1 centered dock. The bounded crop is a logical search
    # region only: no cropped framebuffer is created or returned.
    width = min(w - 2*(w//5), 1536)
    height = min(h - h*82//100, 192)
    left = (w-width)//2
    return left, h-height, width, height


def _locate(frame):
    """One private candidate or None. Never send these coordinates outward."""
    w, h, bits = frame
    left, top, width, height = _roi(w, h)
    mask = bytearray(width*height)
    for y in range(top, h):
        p = 3*(y*w+left)
        base = (y-top)*width
        for x in range(width):
            r, g, b = bits[p], bits[p+1], bits[p+2]
            if 52 <= r <= 82 and 71 <= g <= 101 and 171 <= b <= 201:
                mask[base+x] = 1
            p += 3

    # Each blue ROI pixel is visited at most once. Bounding the bytearray
    # avoids large Python object sets for a valid-size all-blue framebuffer.
    seen = None
    for seed, mark in enumerate(mask):
        if not mark:
            continue
        mask[seed] = 0
        queue = [seed]
        lo_x = hi_x = seed % width
        lo_y = hi_y = seed // width
        count = 0
        while queue:
            idx = queue.pop()
            y, x = divmod(idx, width)
            if x < lo_x: lo_x = x
            if x > hi_x: hi_x = x
            if y < lo_y: lo_y = y
            if y > hi_y: hi_y = y
            count += 1
            # A blue block much larger than a permitted icon is an ambiguous
            # frame; fail closed early rather than consuming the full graph.
            if count > _MAX_ICON * _MAX_ICON * 8:
                return None
            if x and mask[idx-1]: mask[idx-1] = 0; queue.append(idx-1)
            if x+1 < width and mask[idx+1]: mask[idx+1] = 0; queue.append(idx+1)
            if y and mask[idx-width]: mask[idx-width] = 0; queue.append(idx-width)
            if y+1 < height and mask[idx+width]: mask[idx+width] = 0; queue.append(idx+width)
        bw, bh = hi_x-lo_x+1, hi_y-lo_y+1
        # Require the whole uniquely matching badge to be inside the ROI.
        if (not (_MIN_ICON <= bw <= _MAX_ICON and _MIN_ICON <= bh <= _MAX_ICON
                 and abs(bw-bh) <= 2)
                or lo_x == 0 or hi_x == width-1 or lo_y == 0 or hi_y == height-1
                or not 55*bw*bh <= 100*count <= 92*bw*bh):
            continue
        box = (left+lo_x, top+lo_y, left+hi_x, top+hi_y)
        if _glyph(bits, w, box):
            if seen is not None:
                return None
            seen = box
    return seen


def summarize(installed_svg: bytes, p6: bytes) -> tuple[int, int, int, int, int, int] | None:
    """Private six integers only; this does not prove live dock pin identity.

    Pass the exact installed SVG and one previously authenticated QMP frame.
    The caller can drop that frame immediately after this call. Never log
    this summary; its only intended use is agreement with a later capture.
    """
    if not validate_svg(installed_svg):
        return None
    data = _frame(p6)
    if data is None:
        return None
    box = _locate(data)
    return (*data[:2], *box) if box is not None else None


def _valid_summary(value):
    if type(value) is not tuple or len(value) != 6 or any(type(v) is not int for v in value):
        return False
    w,h,x0,y0,x1,y1=value
    if not (800 <= w <= 4096 and 540 <= h <= 2560 and 3*w*h < _MAX_FRAME):
        return False
    left, top, rw, rh = _roi(w,h)
    bw,bh=x1-x0+1,y1-y0+1
    return (_MIN_ICON <= bw <= _MAX_ICON and _MIN_ICON <= bh <= _MAX_ICON
            and abs(bw-bh) <= 2 and left < x0 <= x1 < left+rw-1
            and top < y0 <= y1 < top+rh-1)


def agree(earlier, later) -> bool:
    """Check private scalar stability, not capture independence or provenance."""
    return (_valid_summary(earlier) and _valid_summary(later)
            and earlier[:2] == later[:2]
            and all(abs(x-y) <= _JITTER for x,y in zip(earlier[2:],later[2:])))


def validate_pair(installed_svg: bytes, earlier_p6: bytes, later_p6: bytes) -> bool:
    """Convenience API; streaming callers should summarize separately.

    Require two caller-authenticated independent QMP scanouts. Identical
    framebuffer contents are allowed; independence must come from distinct
    acknowledged captures. This detects a graphic, never launcher identity.
    """
    first = summarize(installed_svg, earlier_p6)
    return first is not None and agree(first, summarize(installed_svg, later_p6))

