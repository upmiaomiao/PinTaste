"""Measured layout/style system for a confirmed template.

Colour was the easy half. This measures the half that can be counted from the attached pages —
margins, content box, whitespace, column grid, the standfirst rule under the title, and the title's
relative ink height — so the image model receives the template's actual geometry instead of inferring
it from a picture.

What it deliberately does NOT claim: corner radius, shadow strength, icon style and arrow head shape
cannot be measured reliably from a compressed preview. Those stay qualitative descriptors supplied by
the profile pass. Callers keep the previous behaviour whenever this returns None.
"""
import io
from PIL import Image

MAX_IMAGES = 6
MAX_SIDE = 320


def enabled(config):
    value = str((config or {}).get('WUYU_TEMPLATE_MEASURED_STYLE', '1')).strip().lower()
    return value not in ('0', 'false', 'off', 'no')


def _load(raw):
    try:
        with Image.open(io.BytesIO(raw)) as supplied:
            page = supplied.convert('RGB').copy()
    except Exception:  # noqa: BLE001 - one bad reference must not break generation
        return None
    page.thumbnail((MAX_SIDE, MAX_SIDE))
    return page


def _background(page):
    counts = {}
    for r, g, b in page.getdata():
        key = (r // 8 * 8, g // 8 * 8, b // 8 * 8)
        counts[key] = counts.get(key, 0) + 1
    return max(counts, key=counts.get)


def _mask(page, background, tolerance=28):
    width, height = page.size
    rows = []
    for y in range(height):
        row = []
        for x in range(width):
            pixel = page.getpixel((x, y))
            row.append(sum(abs(a - b) for a, b in zip(pixel, background)) > tolerance)
        rows.append(row)
    return rows, width, height


def _bounds(values, relative=0.06):
    """Ink bounds on one axis, thresholded against the axis maximum.

    A relative threshold matters: one full-width header band makes every column look inked, so an
    absolute floor reports zero margins on almost every real template.
    """
    peak = max(values) if values else 0
    if not peak:
        return None
    threshold = max(2, int(peak * relative))
    hits = [index for index, value in enumerate(values) if value >= threshold]
    return (hits[0], hits[-1]) if hits else None


def _standfirst_rule(page, rows, width, height):
    """Longest single-colour horizontal run in the upper half — the template's title rule, if any."""
    best = None
    for y in range(max(1, int(height * 0.06)), max(2, int(height * 0.5))):
        run_length, start = 0, None
        for x in range(width):
            if rows[y][x]:
                if run_length == 0:
                    start = x
                run_length += 1
                if run_length >= width * 0.3 and (best is None or run_length > best['run']):
                    colour = page.getpixel((min(start + run_length // 2, width - 1), y))
                    high, low = max(colour), min(colour)
                    if high and (high - low) / high > 0.2:
                        best = {'run': run_length, 'y': y, 'colour': colour}
            else:
                run_length = 0
    if not best:
        return None
    thickness = 1
    y = best['y']
    while y - thickness >= 0 and rows[y - thickness][min(best['run'] // 2, width - 1)]:
        thickness += 1
    # Deliberately no colour here: the same rule differs by a few levels per page and an averaged hex
    # matches nothing. The measured palette block already carries the template's real colours.
    return {'width_ratio': round(best['run'] / width, 3),
            'y_ratio': round(best['y'] / height, 3),
            'thickness_px': thickness, 'page_width_px': width}


def measure_page(raw):
    """Geometry of one page, or None when the page has no measurable ink."""
    page = _load(raw)
    if page is None:
        return None
    background = _background(page)
    rows, width, height = _mask(page, background)
    ink = sum(sum(1 for cell in row if cell) for row in rows)
    if ink < width * height * 0.01:
        return None
    column_sums = [sum(1 for y in range(height) if rows[y][x]) for x in range(width)]
    row_sums = [sum(row) for row in rows]
    horizontal = _bounds(column_sums)
    vertical = _bounds(row_sums)
    if not horizontal or not vertical:
        return None
    left, right = horizontal
    top, bottom = vertical
    title_height, current = 0, 0
    for y in range(top, min(height, top + int(height * 0.22))):
        if row_sums[y] >= (right - left + 1) * 0.08:
            current += 1
            title_height = max(title_height, current)
        else:
            current = 0
    return {
        'margin_left': round(left / width, 3),
        'margin_right': round(1 - (right + 1) / width, 3),
        'margin_top': round(top / height, 3),
        'margin_bottom': round(1 - (bottom + 1) / height, 3),
        'content_area': round((right - left + 1) * (bottom - top + 1) / (width * height), 3),
        'whitespace': round(1 - ink / (width * height), 3),
        'title_height': round(title_height / height, 3),
        'rule': _standfirst_rule(page, rows, width, height),
    }


def measure_style(images, skip_first=True):
    """Median geometry across the attached body pages; the cover is atypical and skews margins."""
    raws = list(images)[:MAX_IMAGES]
    # The first attached page is the cover for deck templates; measuring it with body pages would
    # report the cover's full-bleed layout as the deck's margins.
    candidates = raws[1:] if skip_first and len(raws) > 2 else raws
    samples = [measure_page(raw) for raw in candidates]
    samples = [sample for sample in samples if sample]
    if not samples:
        return None

    def median(key):
        values = sorted(sample[key] for sample in samples)
        return values[len(values) // 2]

    rules = [sample['rule'] for sample in samples if sample.get('rule')]
    rule = None
    if rules:
        rule = {'width_ratio': round(sum(r['width_ratio'] for r in rules) / len(rules), 3),
                'y_ratio': round(sum(r['y_ratio'] for r in rules) / len(rules), 3),
                'thickness_px': round(sum(r['thickness_px'] for r in rules) / len(rules), 1),
                'page_width_px': rules[0]['page_width_px']}
    return {
        'source': 'measured_from_the_attached_template_pages',
        'pages_measured': len(samples),
        'page': {'margin_left': median('margin_left'), 'margin_right': median('margin_right'),
                 'margin_top': median('margin_top'), 'margin_bottom': median('margin_bottom'),
                 'content_area': median('content_area'), 'whitespace': median('whitespace')},
        'title': {'ink_height_ratio': median('title_height')},
        'standfirst_rule': rule,
    }


def style_instruction(style):
    """Short, concrete direction; numbers only where they were measured.

    Column count is deliberately absent: a card gutter is a few pixels wide in the preview and the
    page also carries full-width bands, so every probe tried here either collapsed a three-column page
    into one column or split a page by its sub-figures. A wrong number is worse than no number, so the
    model is asked to take the grid from the reference pages instead.
    """
    if not style:
        return ''
    page = style['page']
    whitespace = page['whitespace']
    density = 'airy' if whitespace > 0.66 else 'medium density' if whitespace > 0.45 else 'dense'
    parts = [
        f"Keep the template's page geometry: margins about {page['margin_left'] * 100:.0f}% left, "
        f"{page['margin_right'] * 100:.0f}% right, {page['margin_top'] * 100:.0f}% top and "
        f"{page['margin_bottom'] * 100:.0f}% bottom, with the content block filling about "
        f"{page['content_area'] * 100:.0f}% of the page.",
        f"Keep roughly {whitespace * 100:.0f}% of the page as background; the template reads as {density}.",
    ]
    rule = style.get('standfirst_rule')
    if rule:
        parts.append(f"Repeat the template's title rule: a line in the template's primary colour about "
                     f"{rule['width_ratio'] * 100:.0f}% of the page width at "
                     f"{rule['y_ratio'] * 100:.0f}% down from the top.")
    else:
        parts.append('The template has no full-width rule under the title; do not add one.')
    parts.append('Take the column grid from the attached template pages, and do not substitute your own '
                 'default slide margins for these proportions.')
    return ' '.join(parts)
