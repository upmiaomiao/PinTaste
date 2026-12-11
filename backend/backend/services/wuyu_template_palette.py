"""Measured colour policy for a confirmed template.

Template mode strips the requested palette out of the slide spec and tells the image model to
"inherit the confirmed template". The generic six-colour default in visual_expression_policy stayed
in the prompt regardless, so every request carried two contradictory instructions and the model
resolved it toward the default — which is why decks built on different templates come out in the
same three colours.

This module measures the real palette from the template pages that are actually attached to the
request and hands the model a concrete, role-split palette instead. Pure measurement: no network,
no shared state, bounded input, and callers keep the previous behaviour whenever it returns None.
"""
import io

from PIL import Image

MAX_IMAGES = 6
MAX_SIDE = 320
MIN_SURFACE_SHARE = 0.004
MIN_ACCENT_SHARE = 0.0004


def enabled(config):
    """On by default; WUYU_TEMPLATE_MEASURED_PALETTE=0 restores the previous prompts exactly."""
    value = str((config or {}).get('WUYU_TEMPLATE_MEASURED_PALETTE', '1')).strip().lower()
    return value not in ('0', 'false', 'off', 'no')


def _groups(images):
    """Split template pixels into neutral surfaces, saturated accents and dark ink."""
    surface, accent, ink = {}, {}, {}

    def bump(bucket, colour, count):
        key = (colour[0] // 16 * 16, colour[1] // 16 * 16, colour[2] // 16 * 16)
        bucket[key] = bucket.get(key, 0) + count

    considered = 0
    for raw in list(images)[:MAX_IMAGES]:
        try:
            with Image.open(io.BytesIO(raw)) as supplied:
                page = supplied.convert('RGB')
        except Exception:  # noqa: BLE001 - a broken reference must not break generation
            continue
        page.thumbnail((MAX_SIDE, MAX_SIDE))
        for r, g, b in page.getdata():
            high, low = max(r, g, b), min(r, g, b)
            saturation = 0 if high == 0 else (high - low) / high
            considered += 1
            if high < 60:
                bump(ink, (r, g, b), 1)
            elif saturation > 0.22 and high > 40:
                bump(accent, (r, g, b), 1)
            elif saturation <= 0.14 and high <= 250:
                bump(surface, (r, g, b), 1)
    return surface, accent, ink, max(considered, 1)


def _ranked(bucket, total, minimum, limit, merge=32):
    ranked = []
    for colour, count in sorted(bucket.items(), key=lambda item: -item[1])[:64]:
        share = count / total
        if share < minimum:
            continue
        if any(sum(abs(a - b) for a, b in zip(colour, kept['rgb'])) < merge for kept in ranked):
            continue
        ranked.append({'rgb': colour, 'share': share})
        if len(ranked) == limit:
            break
    return ranked


def _hex(rgb):
    return '#%02X%02X%02X' % tuple(rgb)


def _brightness(rgb):
    return (rgb[0] * 299 + rgb[1] * 587 + rgb[2] * 114) / 1000


def _tints(rgb, steps=5):
    """A monotone ramp toward white — a real scale built on the template's own primary."""
    out = []
    for index in range(steps):
        factor = 0.82 - index * 0.19
        out.append(_hex(tuple(round(channel + (255 - channel) * factor) for channel in rgb)))
    return list(reversed(out))


def template_color_policy(images):
    """A colour block for visual_expression_policy, or None when nothing could be measured."""
    surface, accent, ink, total = _groups(images)
    surfaces = _ranked(surface, total, MIN_SURFACE_SHARE, 6)
    accents = _ranked(accent, total, MIN_ACCENT_SHARE, 5)
    inks = _ranked(ink, total, MIN_ACCENT_SHARE, 2)
    if not surfaces and not accents:
        return None

    canvas = max(surfaces, key=lambda item: _brightness(item['rgb'])) if surfaces else {'rgb': (255, 255, 255), 'share': 0}
    text = inks[0] if inks else max(surfaces, key=lambda item: -_brightness(item['rgb']))
    if not text or text['rgb'] == canvas['rgb']:
        text = {'rgb': (25, 25, 25), 'share': 0}
    primary = accents[0] if accents else {'rgb': text['rgb'], 'share': 0}
    neutrals = [item for item in surfaces if item['rgb'] != canvas['rgb']][:3]

    swatches = [canvas] + ([text] if text else []) + accents[:4] + neutrals
    written = '、'.join(f"{_hex(item['rgb'])} 占 {item['share'] * 100:.1f}%" for item in swatches[:6])
    illustration = _illustration_colours(primary['rgb'], [item['rgb'] for item in accents[1:3]])
    policy = {
        'source': 'measured_from_the_attached_template_pages',
        'canvas': _hex(canvas['rgb']),
        'text': _hex(text['rgb']),
        'primary': _hex(primary['rgb']),
        'accent': [_hex(item['rgb']) for item in accents[1:4]],
        'neutral': [_hex(item['rgb']) for item in neutrals] or [_hex(canvas['rgb'])],
        'categorical': [_hex(item['rgb']) for item in accents[:4]] or [_hex(primary['rgb'])],
        'sequential': _tints(primary['rgb']),
        'illustration': illustration,
        'rule': ('Two colour layers. STRUCTURE — page background, title bars, card fills and borders, '
                 'layer bands and layer-name labels, table headers, column headers, stage headers, '
                 'connectors and arrows, numbered chips, summary bars — uses only this template palette: '
                 + written + ', plus tints and shades of it. Every structural element of the same kind has '
                 'the SAME colour: all layer labels one colour, all column headers one colour, all stage '
                 'headers one colour. Never give each card, column, layer or stage its own hue, and add no '
                 'rainbow sets or decorative gradients. '
                 'ILLUSTRATION — only icons, pictograms, equipment and material drawings, and small status '
                 'marks drawn INSIDE a structural element — may use the illustration colours ('
                 + '、'.join(illustration) + ') together with the template primary, so icons read as lively '
                 'and distinct. Spread them by meaning, keep the same saturation, and never use an '
                 'illustration colour as the fill of any bar, band, header, label, card or chip.'),
    }
    return policy


def _illustration_colours(primary, template_accents=()):
    """3-4 icon colours that sit with the template: its own other accents first, then hues derived
    from the primary at the primary's own strength, so they harmonise instead of clashing."""
    import colorsys
    h, s, v = colorsys.rgb_to_hsv(*(channel / 255 for channel in primary))
    s = min(0.72, max(0.45, s * 0.85))
    v = min(0.86, max(0.62, v + 0.15))
    chosen = []
    for rgb in template_accents:
        th, ts, tv = colorsys.rgb_to_hsv(*(channel / 255 for channel in rgb))
        # Skip template accents that are just another shade of the primary.
        if min(abs(th - h), 1 - abs(th - h)) > 0.08 and ts > 0.3:
            chosen.append(_hex(rgb))
    for offset in (0.5, -0.14, 0.14, 0.3):
        if len(chosen) >= 4:
            break
        r, g, b = colorsys.hsv_to_rgb((h + offset) % 1, s, v)
        candidate = _hex((round(r * 255), round(g * 255), round(b * 255)))
        if candidate not in chosen:
            chosen.append(candidate)
    return chosen[:4]
