"""Opt-in public download, playback and short URL commands."""
import re
from urllib.parse import urlsplit
from telegram import LinkPreviewOptions
from telegram.error import TelegramError
from config import Config
from database import db
from handlers.library_handlers import file_record, share_hours
from services.web_links import enabled
from utils.download_utils import validate_public_url
from utils.security import digest, ticket

NO_PREVIEW = LinkPreviewOptions(is_disabled=True)


async def _publish(update, kind, hours, **data):
    user_id = update.effective_user.id
    token = await ticket(kind, user_id, minutes=hours * 60, **data)
    base = Config.PUBLIC_BASE_URL
    if kind == 'web_file':
        links = f'Download: {base}/download/{token}\nPlay supported media: {base}/watch/{token}'
    else:
        links = f'{base}/s/{token}'
    try:
        await update.effective_message.reply_text(
            f'{links}\n\nAnyone with this link can use it for {hours} hours. Revoke with /unlink {token}.',
            link_preview_options=NO_PREVIEW)
    except TelegramError:
        await db.revoke_link(digest(token), user_id)
        raise


async def file_link_handler(update, context):
    if not enabled() or Config.FORCE_SUB_CHANNELS:
        await update.effective_message.reply_text(
            'Public file links require the HTTPS link service and are unavailable when private delivery requires a channel subscription. '
            'Use /share for Telegram delivery.')
        return
    source = update.effective_message.reply_to_message
    if source is None:
        await update.effective_message.reply_text('Reply to a file with /filelink [hours]. Anyone with the link can download it.')
        return
    try:
        hours = share_hours(context.args)
        media = file_record(source)
        if media['size'] > Config.INPUT_LIMIT:
            raise ValueError('This file exceeds the server’s download limit. Use /share for Telegram delivery.')
    except ValueError as error:
        await update.effective_message.reply_text(str(error))
        return
    await _publish(update, 'web_file', hours, media=media)


async def shorten_handler(update, context):
    if not enabled() or update.effective_user.id not in Config.ADMIN_IDS:
        await update.effective_message.reply_text('URL shortening is available to bot admins when the HTTPS link service is enabled.')
        return
    if not context.args:
        await update.effective_message.reply_text('Usage: /shorten <https://destination> [hours]')
        return
    url = context.args[0]
    try:
        if len(url) > 2000 or urlsplit(url).scheme != 'https' or any(ord(char) < 33 or char == '\\' for char in url):
            raise ValueError('Use a complete HTTPS URL up to 2000 characters.')
        validate_public_url(url)
        hours = share_hours(context.args[1:])
    except ValueError as error:
        await update.effective_message.reply_text(str(error))
        return
    await _publish(update, 'short_url', hours, url=url)


async def unlink_handler(update, context):
    args = context.args
    if len(args) != 1 or not re.fullmatch(r'[A-Za-z0-9_-]{32}', args[0]):
        await update.effective_message.reply_text('Usage: /unlink <token from /filelink or /shorten>')
        return
    removed = await db.revoke_link(digest(args[0]), update.effective_user.id)
    await update.effective_message.reply_text('Web link revoked.' if removed else 'No web link found for your account.')
