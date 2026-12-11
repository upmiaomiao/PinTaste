"""One effective visual source shared by workflow UI and image requests."""
from copy import deepcopy
import json

FOLLOW_TEMPLATE_STYLE = '跟随已确认模板'
TEMPLATE_SAFE_CATEGORIES = {'integration', 'expression'}


def follows_template(body):
    return ((body.get('template_choice') or {}).get('style_mode') == 'template'
            and body.get('brief', {}).get('style') == FOLLOW_TEMPLATE_STYLE)


def template_safe_design_memory(context):
    """Design memory allowed under a confirmed template.

    Only typed habits about content integration and expression survive. Layout
    habits and legacy rules without a category would fight the template's look.
    """
    if not isinstance(context, dict) or not isinstance(context.get('rules'), list):
        return {}
    rules = [rule for rule in context['rules'] if isinstance(rule, dict) and rule.get('category') in TEMPLATE_SAFE_CATEGORIES]
    if not rules:
        return {}
    return {key: rules if key == 'rules' else deepcopy(value) for key, value in context.items() if key in {'version', 'rules', 'priority'}}


def effective_visual_settings(body, confirmed):
    brief, choice = body.get('brief', {}), body.get('template_choice') or {}
    template = bool(confirmed and follows_template(body))
    return {'style_mode': 'template' if template else 'brief',
            'effective_style': FOLLOW_TEMPLATE_STYLE if template else brief.get('style', ''),
            'additional_style_requirements': brief.get('design_notes', '')}


def apply_template_visual_settings(prompt, settings, palette=None, style_system=None, design_profile=None):
    """Keep source/copy policies; replace defaults that conflict with consented style.

    Only fresh template confirmations opt in. Existing completed projects and
    legacy brief styles retain their request semantics until the user confirms.

    `palette` is the colour system measured from the attached template pages. When it is
    supplied it replaces the generic default palette, which otherwise stayed in the prompt
    while the task text claimed the template decides the colours. `style_system` is the
    measured page geometry (margins, grid, whitespace, standfirst rule) added alongside it.
    """
    if settings.get('style_mode') != 'template':
        return prompt
    value = json.loads(prompt)
    value['effective_visual_settings'] = deepcopy(settings)
    # Old RAG defaults cannot restore the replaced style; content and expression habits still apply.
    value['design_preferences'] = template_safe_design_memory(value.get('design_preferences'))
    task = value.get('task', '')
    task = task.replace(
        'Current feedback and explicit design_requirements override conflicting palettes, typography and decoration in every style reference, including the edit original and approved samples. ',
        'Only current explicit feedback and additional design_notes may override the confirmed template style. Old style presets and historical design defaults are superseded. ')
    for sentence in (
        'Visual language: a white or near-white canvas dominates; ',
        'Prefer whitespace and thin dividers over decorative panels, gradients or photo backgrounds. ',
    ):
        task = task.replace(sentence, '')
    task = task.replace('on a white canvas', 'on a canvas matching the confirmed template')
    task = task.replace('on the white 16:9 canvas', 'on the confirmed template background at 16:9')
    value['task'] = task + (' The confirmed template images are the active visual source. '
        'Inherit their actual background, primary palette, typography hierarchy, frames and header/footer treatment. '
        'Earlier preset colours, fonts and decoration embedded in slide_spec or general defaults are superseded. '
        'Preserve confirmed project content and semantic structure. Only current explicit feedback and additional '
        'design_notes may modify this template style; never infer such permission from an old preset.')
    value.setdefault('visual_style', {})['canvas'] = 'Inherit the confirmed template background; no forced white or dark default.'
    spec = value.get('slide_spec')
    if isinstance(spec, dict):
        for key in ['style', 'visual_style', 'style_description', 'palette', 'typography', 'background', 'theme']:
            spec.pop(key, None)
        if isinstance(spec.get('layout'), dict):
            for key in ['style', 'palette', 'colors', 'background', 'typography', 'theme']:
                spec['layout'].pop(key, None)
    value['visual_priority'] = ['current_explicit_feedback_and_additional_design_notes',
        'confirmed_template_typography_palette_background_and_frame',
        'page_specific_template_composition', 'defaults_only_when_template_has_no_guidance']
    contract = value.setdefault('template_fidelity_contract', {})
    contract['keep_consistent'] = ['background', 'font_hierarchy', 'main_palette', 'header_footer', 'frame_treatment', 'spacing']
    contract['exceptions'] = 'Only current explicit feedback/additional design_notes and truthful source semantics; old style presets are replaced.'
    if palette:
        # op208: the measured palette outranks any earlier default, so drop it rather than
        # leaving two colour instructions for the model to resolve on its own.
        expression = value.get('visual_expression_policy')
        if isinstance(expression, dict):
            expression['color'] = dict(palette)
        else:
            value['visual_expression_policy'] = {'color': dict(palette)}
        contract['palette_source'] = 'measured_from_the_attached_template_pages'
        task = value.get('task', '')
        if isinstance(task, str) and 'template_colour_system' not in task:
            value['task'] = (task + ' The color block under visual_expression_policy was measured from these '
                             'template pages; treat it as template_colour_system and override any earlier '
                             'default palette with it.')
    if style_system:
        value['template_style_system'] = dict(style_system)
        instruction = style_system.get('instruction') if isinstance(style_system.get('instruction'), str) else ''
        if instruction:
            task = value.get('task', '')
            if isinstance(task, str):
                value['task'] = task + ' ' + instruction
    if design_profile:
        # op211: the offline template profile (frames, arrows, chrome, colour placement, component
        # vocabulary). Absent profile = previous prompt exactly.
        from services.wuyu_template_profile import design_rules, instruction as profile_instruction
        rules = design_rules(design_profile)
        if rules:
            value['template_design_rules'] = rules
            task = value.get('task', '')
            if isinstance(task, str):
                value['task'] = task + profile_instruction(rules)
    if 'body_regions' in contract:
        contract['body_regions'] = 'Follow the confirmed template frames, fills, borders and spacing.'
    academic = value.get('academic_presentation_skill')
    if isinstance(academic, dict) and isinstance(academic.get('design_policy'), dict):
        design = academic['design_policy']
        design['priority'] = ['current_explicit_feedback_and_additional_design_notes', 'confirmed_template_body_pages', 'academic_skill_defaults']
        for key in ['default_canvas', 'main_color_count', 'emphasis', 'important_regions', 'default_typography']:
            design.pop(key, None)
    return json.dumps(value, ensure_ascii=False)
