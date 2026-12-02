"""Explicit thumbnail setup; ordinary photos never change preferences."""
import time
import uuid
from database import db
from handlers.ui import controls
from handlers.workflows import can_start, media_handler


async def set_thumbnail_handler(update, context):
    if not await can_start(update, context):
        return
    context.user_data['session'] = {'action': 'thumbnail', 'id': uuid.uuid4().hex,
                                    'created': time.monotonic(), 'step': 'attachment', 'files': []}
    await update.effective_message.reply_text(
        '🖼 Send a photo or PNG/JPG document. I will resize it for use on future video and document outputs.',
        reply_markup=controls(context.user_data['session']))


async def show_thumbnail_handler(update, context):
    thumbnail = await db.get_thumbnail(update.effective_user.id)
    if thumbnail:
        await update.effective_message.reply_photo(photo=thumbnail, caption='🖼 Your permanent thumbnail')
    else:
        await update.effective_message.reply_text('No thumbnail saved. Use /set_thumbnail to add one.')


async def delete_thumbnail_handler(update, context):
    if context.user_data.get('session', {}).get('action') == 'thumbnail':
        await update.effective_message.reply_text('Finish or cancel thumbnail setup before removing the saved thumbnail.')
        return
    await db.delete_thumbnail(update.effective_user.id)
    await update.effective_message.reply_text('✅ Permanent thumbnail removed.')


photo_handler = media_handler
