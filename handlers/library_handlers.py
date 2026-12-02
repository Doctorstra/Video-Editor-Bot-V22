"""Expiring Telegram file links, scoped libraries, search and inline results."""
from datetime import datetime, timedelta, timezone
import secrets
import time
from telegram import (InlineKeyboardButton, InlineKeyboardMarkup, InlineQueryResultArticle,
                      InputTextMessageContent, LinkPreviewOptions)
from telegram.error import BadRequest, TelegramError
from config import Config
from database import db
from handlers.access import check_group_subscription, group_member, require_admin
from handlers.ui import controls
from handlers.workflows import can_start, media_descriptor
from utils.security import digest, ticket
from utils.validation import telegram_text


def file_record(message):
    if getattr(message, 'has_protected_content', False):
        raise ValueError('Telegram marks this content as protected; it cannot be saved or shared by this bot.')
    media = media_descriptor(message)
    if not media:
        raise ValueError('Reply to a document, video, audio file or photo.')
    original = message.video or message.document or message.audio or message.photo[-1]
    media['file_unique_id'] = original.file_unique_id
    media['caption'] = telegram_text(getattr(message, 'caption', None) or '', 1024)
    media['as_document'] = bool(message.document)
    return media


async def deliver(bot, chat_id, media, *, message_thread_id=None):
    kwargs = {'chat_id': chat_id, 'caption': telegram_text(media.get('caption') or media['name'], 1024)}
    if message_thread_id is not None:
        kwargs['message_thread_id'] = message_thread_id
    method, field = {'video': ('send_video', 'video'), 'audio': ('send_audio', 'audio'),
                     'image': ('send_photo', 'photo')}.get(media['kind'], ('send_document', 'document'))
    # PNG/JPG documents remain documents: their file_id cannot be used as a photo.
    if media.get('as_document'):
        method, field = 'send_document', 'document'
    await getattr(bot, method)(**{field: media['file_id']}, **kwargs)


async def bot_link(context, payload):
    username = (await context.bot.get_me()).username
    return f'https://t.me/{username}?start={payload}'


async def share_handler(update, context):
    source = update.effective_message.reply_to_message
    if not source:
        await update.effective_message.reply_text('Reply to a file with /share [hours]. Anyone with the link can receive the file until it expires. Default: '
                                                  f'{Config.SHARE_EXPIRY_HOURS} hours.')
        return
    try:
        hours = share_hours(context.args)
        media = file_record(source)
    except ValueError as error:
        await update.effective_message.reply_text(str(error))
        return
    await create_share_link(update, context, hours, {'media': media})


def share_hours(args):
    if not args:
        return Config.SHARE_EXPIRY_HOURS
    if len(args) != 1 or not args[0].isascii() or not args[0].isdigit() or len(args[0]) > 3:
        raise ValueError('Expiry must be a whole number between 1 and 720 hours.')
    hours = int(args[0])
    if not 1 <= hours <= 720:
        raise ValueError('Expiry must be between 1 and 720 hours.')
    return hours


async def create_share_link(update, context, hours, payload):
    token = secrets.token_urlsafe(18)
    link = await bot_link(context, 'share_' + token)
    owner_id = update.effective_user.id
    await db.create_share({'_id': digest(token), 'owner_id': owner_id, **payload,
                           'expires_at': datetime.now(timezone.utc) + timedelta(hours=hours)})
    count = len(payload['items']) if 'items' in payload else 1
    try:
        await update.effective_message.reply_text(f'🔗 Share link for {count} file(s), valid for {hours} hours.\n{link}\n\n'
            f'Revoke with /unshare {token}', link_preview_options=LinkPreviewOptions(is_disabled=True))
    except TelegramError:
        await db.revoke_share(digest(token), owner_id)
        raise


BATCH_SHARE_LIMIT = 10


async def share_batch_handler(update, context):
    if not await can_start(update, context):
        return
    try:
        hours = share_hours(context.args)
    except ValueError as error:
        await update.effective_message.reply_text(str(error))
        return
    context.user_data['session'] = {'action': 'share_batch', 'step': 'media', 'hours': hours,
                                    'created': time.monotonic(), 'files': [], 'id': secrets.token_hex(8)}
    await update.effective_message.reply_text(
        f'Send up to {BATCH_SHARE_LIMIT} files or send an album. Tap Finish when all files have arrived.',
        reply_markup=controls(context.user_data['session'], batch=True))


async def add_share_file(update, state):
    message = update.effective_message
    try:
        item = file_record(message)
    except ValueError as error:
        await message.reply_text(str(error))
        return
    files = state['files']
    if len(files) >= BATCH_SHARE_LIMIT:
        await message.reply_text('This share is full. Use /done to create the link.')
        return
    files.append((message.message_id, item))
    album = message.media_group_id
    if not album or album != state.get('album'):
        state['album'] = album
        await message.reply_text(f'Added {item["name"]}. Send more files, or tap Finish when ready.',
                                 reply_markup=controls(state, batch=True))


async def finish_share_batch(update, context, state):
    if not state['files']:
        await update.effective_message.reply_text('Send at least one file before finishing.')
        return
    items = [item for _, item in sorted(state['files'], key=lambda entry: entry[0])]
    await create_share_link(update, context, state['hours'], {'items': items})
    context.user_data.pop('session', None)


async def unshare_handler(update, context):
    if len(context.args) != 1:
        await update.effective_message.reply_text('Usage: /unshare <token from /share>')
        return
    revoked = await db.revoke_share(digest(context.args[0]), update.effective_user.id)
    await update.effective_message.reply_text('✅ Share revoked.' if revoked else 'Share not found or you do not own it.')


async def save_handler(update, context):
    source = update.effective_message.reply_to_message
    if not source:
        await update.effective_message.reply_text('Reply to a file with /save to add it to your personal searchable library.')
        return
    try:
        item = await index_message(source, 'personal', update.effective_user.id)
    except ValueError as error:
        await update.effective_message.reply_text(str(error))
        return
    await update.effective_message.reply_text(f'✅ Saved: {item["name"]}\nFind it with /search. Remove with /forget {item["_id"]}')


async def index_message(message, scope, scope_id):
    media = file_record(message)
    media['as_document'] = bool(message.document)
    item = {'_id': secrets.token_urlsafe(12), **media, 'scope': scope, 'scope_id': scope_id,
            'search_text': (media['name'] + ' ' + media['caption'])[:2048]}
    return await db.save_library(item)


async def index_handler(update, context):
    group = update.effective_chat.type != 'private'
    if group:
        if not await require_admin(update, context):
            return
        scope, scope_id = 'group', update.effective_chat.id
    else:
        if update.effective_user.id not in Config.ADMIN_IDS:
            await update.effective_message.reply_text('Use /save for your personal library. Public indexing is admin-only.')
            return
        scope, scope_id = 'public', 0
    if not update.effective_message.reply_to_message:
        await update.effective_message.reply_text('Reply to a file with /index. '
            + ('It will be searchable by this group’s members.' if group else 'It will be publicly searchable, including inline search.'))
        return
    try:
        item = await index_message(update.effective_message.reply_to_message, scope, scope_id)
    except ValueError as error:
        await update.effective_message.reply_text(str(error))
        return
    await update.effective_message.reply_text(f'✅ Indexed for {scope}: {item["name"]}\nRemove with /forget {item["_id"]}')


async def forget_handler(update, context):
    if len(context.args) != 1:
        await update.effective_message.reply_text('Usage: /forget <file ID shown when saving/indexing>')
        return
    if update.effective_chat.type == 'private':
        scope, scope_id = 'personal', update.effective_user.id
    else:
        if not await require_admin(update, context):
            return
        scope, scope_id = 'group', update.effective_chat.id
    removed = await db.delete_library(context.args[0], scope, scope_id)
    if not removed and update.effective_chat.type == 'private' and update.effective_user.id in Config.ADMIN_IDS:
        removed = await db.delete_library(context.args[0], 'public', 0)
    await update.effective_message.reply_text('✅ File removed from the index.' if removed else 'No matching file in your library or group.')


async def search_handler(update, context, text=None, *, quiet=False):
    text = text if text is not None else ' '.join(context.args)
    if not text or len(text) > 100:
        await update.effective_message.reply_text('Usage: /search <filename or keywords, up to 100 characters>')
        return
    group_id = update.effective_chat.id if update.effective_chat.type != 'private' else None
    if group_id is not None and not await check_group_subscription(update, context, group_id, show=not quiet):
        return
    items = None
    if quiet:
        items = await db.search_library(text, user_id=update.effective_user.id, group_id=group_id)
        if not items:
            return
    token = await ticket('search', update.effective_user.id, minutes=15, query=text, group_id=group_id,
                         chat_id=update.effective_chat.id)
    await search_page(update, context, token, 0, items=items, verified_group=True)


async def search_page(update, context, token, offset, *, items=None, verified_group=False):
    session = await db.get_ticket(digest(token), 'search')
    if (not session or session['user_id'] != update.effective_user.id
            or session['chat_id'] != update.effective_chat.id or offset < 0 or offset > 10000):
        await update.effective_message.reply_text('This search expired or belongs to another user. Run /search again.')
        return
    if session['group_id'] is not None and not verified_group:
        if not await check_group_subscription(update, context, session['group_id']):
            return
    if items is None:
        items = await db.search_library(session['query'], user_id=session['user_id'],
                                        group_id=session['group_id'], offset=offset)
    rows = []
    for item in items[:Config.SEARCH_PAGE_SIZE]:
        link = await bot_link(context, 'file_' + item['_id'])
        rows.append([InlineKeyboardButton(item['name'][:60], url=link)])
    nav = []
    if offset:
        nav.append(InlineKeyboardButton('← Previous', callback_data=f'lib:{token}:{max(0, offset - Config.SEARCH_PAGE_SIZE)}'))
    if len(items) > Config.SEARCH_PAGE_SIZE:
        nav.append(InlineKeyboardButton('Next →', callback_data=f'lib:{token}:{offset + Config.SEARCH_PAGE_SIZE}'))
    if nav:
        rows.append(nav)
    await update.effective_message.reply_text(
        f'🔎 {session["query"]}\n' + (f'Results {offset + 1}–{offset + min(len(items), Config.SEARCH_PAGE_SIZE)}. Tap to receive in private.'
                                    if items else 'No matching files. Save files with /save or ask a group admin to /index them.'),
        reply_markup=InlineKeyboardMarkup(rows) if rows else None)


async def start_payload(update, context, payload):
    if payload.startswith('share_'):
        share = await db.get_share(digest(payload[6:]))
        if not share:
            await update.effective_message.reply_text('This share has expired or was revoked.')
        else:
            items = share['items'] if 'items' in share else [share['media']]
            sent = 0
            for item in items:
                try:
                    await deliver(context.bot, update.effective_chat.id, item)
                    sent += 1
                except BadRequest:
                    # A missing or expired cached file should not block the other files.
                    continue
                except TelegramError:
                    break
            if sent < len(items):
                await update.effective_message.reply_text(
                    f'Telegram delivered {sent} of {len(items)} files. Ask the sender for a fresh link if a file is unavailable.')
        return True
    if payload.startswith('file_'):
        item = await db.get_library(payload[5:])
        permitted = item and (item['scope'] == 'public' or (
            item['scope'] == 'personal' and item['scope_id'] == update.effective_user.id) or (
            item['scope'] == 'group' and await group_member(context.bot, item['scope_id'], update.effective_user.id)))
        if not permitted:
            await update.effective_message.reply_text('This file is unavailable or you do not have access to its library.')
        elif item['scope'] != 'group' or await check_group_subscription(update, context, item['scope_id']):
            try:
                await deliver(context.bot, update.effective_chat.id, item)
            except BadRequest:
                await update.effective_message.reply_text(
                    'Telegram could not find the saved file. Ask the owner or a group admin to upload and index it again.')
        return True
    return False


async def inline_handler(update, context):
    query = update.inline_query
    text = query.query.strip()[:100]
    if not text:
        await query.answer([], cache_time=0, is_personal=True)
        return
    items = await db.search_library(text, public_only=True)
    results = []
    for item in items[:Config.SEARCH_PAGE_SIZE]:
        link = await bot_link(context, 'file_' + item['_id'])
        results.append(InlineQueryResultArticle(id=item['_id'], title=item['name'][:100],
            description='Open the bot to receive this public file',
            input_message_content=InputTextMessageContent(item['name'] + '\n' + link)))
    await query.answer(results, cache_time=0, is_personal=True)
