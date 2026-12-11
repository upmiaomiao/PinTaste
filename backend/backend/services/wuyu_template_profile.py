"""Template design profile -> image prompt block.

The offline profile pass (deepseek or gemini, 12-08/12-10) describes HOW a template is designed: which
colour goes where, card frames and shadow, arrow style, header/footer chrome, density, and the component
vocabulary of its body pages. Until now none of that reached generation. This turns one stored profile
into a bounded prompt block. Pure formatting — no model call, no I/O beyond the caller's dict.

Deliberately omitted: typography sizes (not reliably measurable, and the user does not want them
enforced) and any page text. Colour values come from the measured palette elsewhere; here colours are
only used to say WHERE each role appears.
"""

MAX_COMPONENTS = 5
MAX_TEXT = 160


def _clip(value, limit=MAX_TEXT):
    text = str(value or '').strip()
    return text[:limit]


def design_rules(profile):
    """A compact, model-facing dict, or None when the profile has nothing usable."""
    if not isinstance(profile, dict):
        return None
    rules = {}
    if profile.get('tone'):
        rules['tone'] = _clip(profile['tone'])
    placements = []
    for entry in profile.get('palette') or []:
        if isinstance(entry, dict) and entry.get('role') and entry.get('where'):
            placements.append(f"{entry['role']} {entry.get('hex', '')}: {_clip(entry['where'], 80)}".strip())
    if placements:
        rules['colour_placement'] = placements[:8]
    for key in ('frame', 'arrows', 'icons', 'chrome'):
        block = profile.get(key)
        if isinstance(block, dict):
            kept = {k: _clip(v, 120) for k, v in block.items() if v not in (None, '', [])}
            if kept:
                rules[key] = kept
    rhythm = profile.get('rhythm')
    if isinstance(rhythm, dict):
        rules['density'] = {k: _clip(rhythm.get(k), 120) for k in ('density', 'whitespace', 'note') if rhythm.get(k)}
    components = []
    for page in profile.get('pages') or []:
        if isinstance(page, dict) and page.get('role') == 'body' and page.get('dominant_component'):
            components.append(_clip(page['dominant_component'], 120))
    if components:
        rules['component_vocabulary'] = components[:MAX_COMPONENTS]
    return rules or None


def instruction(rules):
    if not rules:
        return ''
    return (' template_design_rules describes how the confirmed template is designed. Reuse its design '
            'language on this page: put each colour role where colour_placement says, draw cards, borders, '
            'shadows and corners as frame says, draw connectors as arrows says, follow icons for pictograms, '
            'repeat the header/footer treatment in chrome, and keep the stated density. component_vocabulary '
            'lists the kinds of blocks this template is built from — prefer those building blocks, but the '
            "page's own figure grammar and content still decide the composition; never copy a template page "
            'or its text.')
