"""op212 QA: cheap programmatic checks on one rendered page. No model call.

checks (thresholds relative to the template's own pages, see template_baseline)
  colour_drift      share of saturated pixels far (CIE76 > 25) from every template colour
                    (template structure palette + allowed illustration colours)
  structure_mix     how many distinct saturated hues fill large flat areas (bands/headers/cards);
                    more than the template itself uses means structure picked up the rainbow habit
  whitespace        background share, compared with the template's own median

Returns {'passed': bool, 'checks': {...}, 'findings': [...]}; findings are short Chinese sentences
for the panel / logs. Thresholds are first guesses and are reported, not enforced, in this phase.
"""
import colorsys
import io
import math

from PIL import Image


def _lab(rgb):
    def f(c):
        c /= 255.0
        return ((c + 0.055) / 1.055) ** 2.4 if c > 0.04045 else c / 12.92
    r, g, b = (f(v) for v in rgb)
    x = (r * 0.4124 + g * 0.3576 + b * 0.1805) / 0.95047
    y = (r * 0.2126 + g * 0.7152 + b * 0.0722)
    z = (r * 0.0193 + g * 0.1192 + b * 0.9505) / 1.08883

    def g_(t):
        return t ** (1 / 3) if t > 0.008856 else 7.787 * t + 16 / 116
    fx, fy, fz = g_(x), g_(y), g_(z)
    return (116 * fy - 16, 500 * (fx - fy), 200 * (fy - fz))


def _hex(value):
    value = value.lstrip('#')
    return tuple(int(value[i:i + 2], 16) for i in (0, 2, 4))


def _open(source):
    if isinstance(source, (bytes, bytearray)):
        return Image.open(io.BytesIO(source)).convert('RGB')
    return Image.open(source).convert('RGB')


def check_page(image_source, palette, baseline=None):
    page = _open(image_source)
    page.thumbnail((320, 180))
    allowed = []
    for key in ('primary', 'canvas', 'text'):
        if palette.get(key):
            allowed.append(palette[key])
    for key in ('accent', 'neutral', 'illustration'):
        allowed.extend(palette.get(key) or [])
    anchors = [_lab(_hex(h)) for h in allowed if isinstance(h, str) and len(h) == 7]
    if not anchors:
        return {'passed': True, 'checks': {}, 'findings': ['没有可用的模板色板，未检查颜色。']}

    width, height = page.size
    pixels = page.load()
    saturated = off = background = 0
    corner = pixels[2, 2]
    cache = {}
    for y in range(height):
        for x in range(width):
            r, g, b = pixels[x, y]
            if sum(abs(a - c) for a, c in zip((r, g, b), corner)) < 24 or min(r, g, b) > 238:
                background += 1
            high, low = max(r, g, b), min(r, g, b)
            if high and (high - low) / high > 0.3 and high > 50:
                saturated += 1
                key = (r // 8, g // 8, b // 8)
                if key not in cache:
                    lab = _lab((r, g, b))
                    cache[key] = min(math.dist(lab, a) for a in anchors) > 25
                off += cache[key]
    drift = off / saturated if saturated else 0.0

    # Structure hues: large saturated flat runs, sampled on a grid of horizontal strips.
    hues = []
    for y in range(0, height, 6):
        run, last = 0, None
        for x in range(width):
            r, g, b = pixels[x, y]
            h, s, v = colorsys.rgb_to_hsv(r / 255, g / 255, b / 255)
            if s > 0.35 and v > 0.25:
                bucket = round(h * 12) % 12
                run = run + 1 if bucket == last else 1
                last = bucket
                if run == int(width * 0.12):
                    hues.append(bucket)
            else:
                run, last = 0, None
    distinct = sorted(set(hues))
    whitespace = background / (width * height)

    findings = []
    base = baseline or {}
    # Thresholds are relative to the template's own pages: a template with photos already has many
    # off-palette pixels, so an absolute 25% would fail the template itself.
    drift_limit = max(0.25, base.get('colour_drift', 0) + 0.15)
    hue_limit = max(2, base.get('structure_hues', 0))
    if drift > drift_limit:
        findings.append(f'有 {drift * 100:.0f}% 的彩色像素不属于模板色板（模板自身约 {base.get("colour_drift", 0) * 100:.0f}%），可能用了模板以外的颜色。')
    if len(distinct) > hue_limit:
        findings.append(f'大面积色块用了 {len(distinct)} 种色相（模板最多 {hue_limit} 种），标题条/色带/表头可能不统一。')
    if 'whitespace' in base and abs(whitespace - base['whitespace']) > 0.2:
        findings.append(f'留白 {whitespace * 100:.0f}%，与模板（{base["whitespace"] * 100:.0f}%）差距较大。')
    return {'passed': not findings,
            'checks': {'colour_drift': round(drift, 3), 'structure_hues': len(distinct),
                       'whitespace': round(whitespace, 3)},
            'limits': {'colour_drift': round(drift_limit, 3), 'structure_hues': hue_limit},
            'findings': findings}


def template_baseline(images, palette):
    """The template pages measured by the same checks: median drift / whitespace, max structure hues."""
    rows = [check_page(image, palette)['checks'] for image in images]
    rows = [row for row in rows if row]
    if not rows:
        return None

    def median(values):
        values = sorted(values)
        return values[len(values) // 2]
    return {'colour_drift': median([r['colour_drift'] for r in rows]),
            'whitespace': median([r['whitespace'] for r in rows]),
            'structure_hues': max(r['structure_hues'] for r in rows)}
