"""op212 runtime: the component library of a confirmed library template.

Loads <instance>/component-library/<source_id>/library.json (built offline by
operations/op212-component-library/build_component_library.py) and serves three things:

  catalogue(library)            a compact list the planner can choose from (no crops, no colours)
  resolve(library, refs, spec)  validated component records for one page, with deterministic fallback
  crop_bytes(library, record)   the PNG crop to attach as a reference image

Everything here is optional: a missing or broken library returns None / [] and generation proceeds
exactly as before. Paths are confined to the library directory.
"""
import json
import re
from pathlib import Path

MAX_LIBRARY_BYTES = 2_000_000
MAX_CROP_BYTES = 6_000_000
MAX_REFS_PER_PAGE = 3
SOURCE_ID = re.compile(r'[A-Za-z0-9_.-]{1,120}')

# Which component types carry a page's main expression for each figure grammar / relation.
# Used both to rank the planner's choices and to pick a fallback when it chose nothing.
PRIMARY_TYPES = {
    'flow': ('process_chain', 'numbered_step', 'card_row', 'timeline'),
    'roadmap': ('timeline', 'numbered_step', 'process_chain', 'card_row'),
    'architecture': ('layer_stack', 'hub_diagram', 'card_row'),
    'comparison': ('comparison_table', 'data_table', 'card_row'),
    'concept': ('hub_diagram', 'figure_panel', 'card_row'),
    'temporal_sequence': ('timeline', 'process_chain', 'numbered_step'),
    'category_comparison': ('comparison_table', 'card_row', 'data_table'),
    'hierarchy': ('layer_stack', 'hub_diagram', 'card_row'),
    'parallel_set': ('card_row', 'info_card', 'icon_list'),
    'causal_mechanism': ('hub_diagram', 'process_chain', 'figure_panel'),
    'part_to_whole': ('chart', 'card_row', 'layer_stack'),
    'conclusion': ('summary_bar', 'callout_strip', 'card_row'),
}
FRAME_TYPES = ('title_bar', 'section_badge', 'lead_banner', 'summary_bar', 'logo_area')


def library_root(instance_path):
    # Resolve the joined name too: an instance may reach its library through a symlink, and the
    # confinement check in load() compares fully resolved paths.
    return (Path(instance_path).resolve() / 'component-library').resolve()


def load(instance_path, source_id):
    """The library for a library-template id, or None. Never raises."""
    if isinstance(source_id, str) and ':p' in source_id and not source_id.startswith('material:'):
        source_id = source_id.split(':p', 1)[0]
    if not isinstance(source_id, str) or not SOURCE_ID.fullmatch(source_id):
        return None
    try:
        root = library_root(instance_path)
        folder = (root / source_id).resolve()
        path = folder / 'library.json'
        if folder.parent != root or not path.is_file() or path.stat().st_size > MAX_LIBRARY_BYTES:
            return None
        library = json.loads(path.read_text(encoding='utf-8'))
    except Exception:  # noqa: BLE001 - optional enhancement
        return None
    if not isinstance(library, dict) or not isinstance(library.get('components'), list):
        return None
    library['_folder'] = str(folder)
    library['_by_id'] = {item['id']: item for item in library['components']
                         if isinstance(item, dict) and isinstance(item.get('id'), str)}
    return library


def catalogue(library, limit=60):
    """What the planner sees: id, type, what it suits, its shape. Body and closing components only."""
    if not library:
        return []
    rows = []
    for item in library['components']:
        if item.get('page_role') == 'cover' or item.get('type') in ('logo_area', 'other'):
            continue
        rows.append({'id': item['id'], 'type': item['type'], 'topology': item.get('topology'),
                     'count': item.get('count'), 'slots': item.get('slots', [])[:5],
                     'use_when': item.get('use_when', ''), 'from_page_relation': item.get('relation')})
    # Main-expression components first, frame pieces last, largest first within a group.
    rows.sort(key=lambda r: (r['type'] in FRAME_TYPES, -library['_by_id'][r['id']].get('area', 0)))
    return rows[:limit]


def frame_kit(library):
    """The recurring frame pieces (title bar, lead banner, summary bar) from body pages."""
    if not library:
        return []
    kit, seen = [], set()
    for item in sorted(library['components'], key=lambda i: i.get('page_number', 0)):
        if item.get('page_role') == 'body' and item.get('type') in FRAME_TYPES and item['type'] not in seen:
            seen.add(item['type'])
            kit.append(item)
    return kit


def resolve(library, refs, spec, used=None):
    """Validated component records for this page.

    Keeps the planner's choices that exist and are not frame pieces; when it chose nothing usable, picks
    the best main-expression component for the page's grammar/relation, preferring one not already used
    on an earlier page (deterministic, so repeats are avoided by code rather than by prompt).
    """
    if not library:
        return []
    by_id = library['_by_id']
    chosen = []
    for ref in refs if isinstance(refs, list) else []:
        item = by_id.get(ref)
        if item and item['type'] not in FRAME_TYPES and item not in chosen:
            chosen.append(item)
    if not chosen and spec.get('kind') != 'cover' and spec.get('role') != 'cover':
        key = spec.get('diagram_preset') or (spec.get('layout') or {}).get('relation') or ''
        wanted = PRIMARY_TYPES.get(key, PRIMARY_TYPES['parallel_set'])
        pool = [i for i in library['components'] if i['type'] in wanted and i.get('page_role') == 'body'
                and i['id'] not in (used or set())]
        if not pool:
            # This template has nothing of the preferred kind for that grammar: use its best remaining
            # main-expression block rather than leaving the page without a component.
            rank = []
            for types in PRIMARY_TYPES.values():
                rank.extend(t for t in types if t not in rank)
            pool = [i for i in library['components'] if i.get('page_role') == 'body'
                    and i['type'] not in FRAME_TYPES and i['type'] != 'other' and i['id'] not in (used or set())]
            if pool:
                best = min(rank.index(i['type']) if i['type'] in rank else len(rank) for i in pool)
                group = sorted((i for i in pool if (rank.index(i['type']) if i['type'] in rank else len(rank)) == best),
                               key=lambda i: (-i.get('area', 0), i['id']))
                number = spec.get('number') if isinstance(spec.get('number'), int) else 1
                return [group[(number - 1) % len(group)]]
        if pool:
            best = min(wanted.index(i['type']) for i in pool)
            group = sorted((i for i in pool if wanted.index(i['type']) == best), key=lambda i: (-i.get('area', 0), i['id']))
            # Rotate by page number so neighbouring pages with the same grammar get different blocks,
            # deterministically and without shared state between parallel page renders.
            number = spec.get('number') if isinstance(spec.get('number'), int) else 1
            chosen = [group[(number - 1) % len(group)]]
    return chosen[:MAX_REFS_PER_PAGE]


def crop_bytes(library, record, abstract=True):
    folder = Path(library['_folder'])
    try:
        path = (folder / record['crop']).resolve()
        if folder not in path.parents or not path.is_file() or path.stat().st_size > MAX_CROP_BYTES:
            return None
        raw = path.read_bytes()
        if not abstract:
            return raw
        boxes = picture_boxes_in_crop(library, record)
        if boxes is None:      # masks were never built for this page: do not attach an unmasked crop
            return None
        return masked_view(raw, boxes)
    except Exception:  # noqa: BLE001
        return None


PLACEHOLDER = (214, 218, 226)


def picture_boxes_in_crop(library, record):
    """The page's picture boxes, converted into the crop's own normalised coordinates."""
    page = next((p for p in library.get('pages', []) if p.get('page_number') == record.get('page_number')), None)
    if not page or page.get('picture_boxes') is None:
        return None
    cx, cy, cw, ch = record['bbox']
    boxes = []
    for item in page['picture_boxes']:
        x, y, w, h = item['bbox']
        pad = 0.006  # model boxes sit a little inside the picture edge
        x, y, w, h = x - pad, y - pad, w + 2 * pad, h + 2 * pad
        left, top = max(x, cx), max(y, cy)
        right, bottom = min(x + w, cx + cw), min(y + h, cy + ch)
        if right - left > 0.005 and bottom - top > 0.005:
            boxes.append(((left - cx) / cw, (top - cy) / ch, (right - left) / cw, (bottom - top) / ch))
    return boxes


def masked_view(raw, boxes, max_side=900):
    """The component with every picture replaced by a flat grey placeholder block.

    The image model copies whatever a reference shows — a template's microscope figure and English labels
    ended up on a fly-ash slide although the prompt forbade it. Pictures are therefore removed before the
    crop is attached: containers, header bars, numbering, connectors and text layout remain; the prompt says
    grey blocks are slots for this page's own visuals.
    """
    import io

    from PIL import Image, ImageDraw
    with Image.open(io.BytesIO(raw)) as opened:
        image = opened.convert('RGB')
    image.thumbnail((max_side, max_side))
    draw = ImageDraw.Draw(image)
    for x, y, w, h in boxes:
        draw.rectangle((round(x * image.width), round(y * image.height),
                        round((x + w) * image.width) - 1, round((y + h) * image.height) - 1), fill=PLACEHOLDER)
    buffer = io.BytesIO()
    image.save(buffer, format='PNG')
    return buffer.getvalue()


def component_spec(records, frame):
    """The prompt block: what to rebuild, from which reference image, with which slots."""
    if not records and not frame:
        return None
    return {
        'main_components': [{'id': r['id'], 'type': r['type'], 'topology': r.get('topology'),
                             'repeat_count_in_template': r.get('count'), 'slots': r.get('slots'),
                             'style': r.get('style'), 'use_when': r.get('use_when')} for r in records],
        'frame_kit': [{'type': f['type'], 'style': f.get('style'), 'position': f.get('bbox')} for f in frame],
        'rule': ('The main_components are attached as reference images (role component_reference). They are '
                 'STRUCTURE DIAGRAMS of the confirmed template\'s building blocks: grey blocks mark where text, '
                 'photos or figures sit and are not part of the design. Rebuild this page\'s main visual with the '
                 'SAME construction: the same kind of container, header treatment, numbering, connectors, slot '
                 'order and decoration. Fill every grey slot with THIS page\'s own content; change the repeat '
                 'count to match the content. frame_kit lists the template\'s '
                 'recurring page frame (title bar, lead banner, summary bar) with its usual position — reproduce '
                 'those pieces in the same places.'),
    }
