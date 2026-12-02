"""Personal output captions with a fixed set of plain-text placeholders."""
from string import Formatter
from database import db
from handlers.workflows import preferences

CAPTION_FIELDS = ('filename', 'size', 'tool')


def validate_template(template):
    if len(template) > 700:
        raise ValueError('Use a caption template of up to 700 characters.')
    for _, field, spec, conversion in Formatter().parse(template):
        if field is not None and (field not in CAPTION_FIELDS or spec or conversion):
            raise ValueError('Supported placeholders are {filename}, {size}, and {tool}.')
    return template


async def caption_handler(update, context):
    message = update.effective_message
    args = context.args
    prefs = await preferences(update, context)
    if not args:
        current = prefs.get('output_caption')
        await message.reply_text(
            ('Current output caption:\n' + current if current else 'No custom output caption is set.') +
            '\n\nUse /caption <text>. Placeholders: {filename}, {size}, {tool}. Use /caption off to reset.')
        return
    # Keep line breaks in user templates.
    template = message.text.split(maxsplit=1)[1]
    try:
        template = '' if template.strip().lower() == 'off' else validate_template(template)
    except ValueError:
        await message.reply_text('Use up to 700 characters and the placeholders {filename}, {size}, {tool}. '
                                 'Use double braces for a literal brace.')
        return
    await db.save_output_caption(update.effective_user.id, template)
    prefs['output_caption'] = template
    await message.reply_text('Output caption saved.' if template else 'Output caption reset.')
