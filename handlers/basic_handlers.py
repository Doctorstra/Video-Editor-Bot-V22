"""Menu, preferences, command help and administrative tools."""
import asyncio
import logging
from telegram.error import RetryAfter, TelegramError
from config import Config
from database import db
from handlers.ui import category_keyboard, menu_keyboard, keyboard, controls, CHOICES, TOOLS
from handlers.workflows import (begin, preferences, set_option, cancel_handler, status_handler,
                               done_handler)
from utils.video_utils import VideoProcessor

logger = logging.getLogger(__name__)


async def menu_handler(update, context):
    await update.effective_message.reply_text(
        '🎬 Video Studio\n\nSend a video first, then choose a tool. '
        'Or choose a tool and follow the prompts.\n'
        'Use /status to track a job and /cancel to stop it.', reply_markup=menu_keyboard())


async def start_handler(update, context):
    user = update.effective_user
    await db.add_user(user.id, user.username, user.first_name)
    from handlers.library_handlers import start_payload
    payload = context.args[0] if context.args else context.user_data.pop('deferred_start', '')
    if payload:
        context.user_data.pop('deferred_start', None)
        if await start_payload(update, context, payload):
            return
    await update.effective_message.reply_text(
        f'👋 Welcome, {user.first_name}!\n\n'
        'Edit videos right here: compress, trim, resize, rotate, extract audio, and more.\n'
        f'📥 Input limit: {VideoProcessor.format_size(Config.INPUT_LIMIT)}\n'
        'Use /utilities for file sharing, search, groups and personal cloud accounts.\n'
        'Send your first video or pick a tool below.', reply_markup=menu_keyboard())


async def help_handler(update, context):
    lines = ['📖 Video Studio guide', '',
             '1. Send a video, then tap a tool, or start with a command.',
             '2. Follow the prompts. Times accept seconds, MM:SS or HH:MM:SS.',
             '3. Get the result in Telegram. Temporary files are removed automatically.', '',
             '/menu — video tools', '/utilities — file sharing, search, groups, cloud transfers',
             '/cancel — cancel a prompt or running job',
             '/status — current job stage', '/settings — saved delivery and compression defaults', '',
             '/compress [fast|hevc]', '/trim 10 30 — start at 10s, keep 30s',
             '/merge [normalize] — send clips, then /done', '/rename holiday.mp4',
             '/encode [mp4|mkv|mov|avi]', '/resize [480|720|1080]', '/rotate [90|180|270]',
             '/mute — remove audio', '/screenshot 5', '/metadata — inspect and reuse the video',
             '/extract_audio [track] [mp3|flac|wav]', '/extract_subs [track] — embedded text subtitles',
             '/add_audio — replace the audio track', '/add_subs — add switchable SRT/VTT subtitles',
             '/add_watermark [position] [size] — for example /add_watermark top-left 25', '',
             '/archive [zip|tar] — add files, then /done', '/archive_list — list ZIP/TAR entries',
             '/extract [path] — extract all files or one path from a ZIP/TAR archive',
             '/download <url> — direct public HTTP/HTTPS file URLs', '',
             '/set_thumbnail · /show_thumbnail · /delete_thumbnail', '/stats · /storage · /about', '',
             'Choose Normalize clips from the merge menu for mixed formats. '
             'Image-based subtitles cannot be converted to SRT. '
             'Use /utilities for file sharing and optional browser links.']
    if update.effective_user.id in Config.ADMIN_IDS:
        lines.extend(['', 'Admin: /broadcast <message> · /stats_all'])
    await update.effective_message.reply_text('\n'.join(lines), reply_markup=menu_keyboard())


async def stats_handler(update, context):
    user = await db.get_user(update.effective_user.id) or {}
    lines = ['📊 Your activity', f'Completed jobs: {user.get("jobs_completed", 0)}',
             'Bytes processed: ' + VideoProcessor.format_size(user.get('storage_used', 0))]
    recent = user.get('recent_jobs', [])
    if recent:
        lines += ['', 'Recent tools:'] + ['• ' + item['action'].replace('_', ' ').title() for item in reversed(recent[-5:])]
    await update.effective_message.reply_text('\n'.join(lines))


async def about_handler(update, context):
    from handlers.discovery_handlers import movie_enabled, TMDB_NOTICE
    if movie_enabled():
        from pathlib import Path
        await update.effective_message.reply_photo(photo=Path(Config.TMDB_LOGO_PATH), caption=TMDB_NOTICE)
    await update.effective_message.reply_text(
        '🧰 Telegram Utility Studio · v3.0\nPowered by Python, Telegram, FFmpeg & rclone.\n\n'
        'Video editing, file sharing, scoped search, group management and personal cloud transfers. '
        'Use /help for supported tools and limits.')


async def settings_handler(update, context):
    prefs = await preferences(update, context)
    await update.effective_message.reply_text(
        f'⚙️ Preferences\nCompression default: {prefs.get("compression", "fast").upper()}\n'
        f'Delivery: {prefs.get("delivery", "video")}\n'
        'Use /caption to customize output captions.\n\n'
        'Compression is preselected in the chooser. Non-MP4 conversions and renamed files are sent as documents.',
        reply_markup=keyboard([
            [('Fast', 'pref:compression:fast'), ('HEVC', 'pref:compression:hevc')],
            [('▶️ Video', 'pref:delivery:video'), ('📎 Document', 'pref:delivery:document')],
            [('🖼 Set thumbnail', 'thumbnail'), ('👁 View thumbnail', 'show_thumbnail')],
            [('🗑 Remove thumbnail', 'delete_thumbnail'), ('🏠 All tools', 'menu')]]))


async def broadcast_handler(update, context):
    if update.effective_user.id not in Config.ADMIN_IDS:
        await update.effective_message.reply_text('⛔ This command is only for admins.')
        return
    if not Config.ENABLE_BROADCAST:
        await update.effective_message.reply_text('Broadcasting is disabled.')
        return
    if not context.args:
        await update.effective_message.reply_text('Usage: /broadcast <message>')
        return
    task = context.application.bot_data.get('broadcast_task')
    if task is not None and not task.done():
        await update.effective_message.reply_text('A broadcast is already running. Wait for it to finish.')
        return
    message = update.effective_message.text.split(maxsplit=1)[1]
    if len(message) > 4096:
        await update.effective_message.reply_text('Broadcast messages must be at most 4096 characters.')
        return
    status = await update.effective_message.reply_text('📢 Broadcasting…')
    context.application.bot_data['broadcast_task'] = context.application.create_task(
        deliver_broadcast(context, status, message), update=update)


async def deliver_broadcast(context, status, message):
    success = failed = 0
    async for user in db.iter_users():
        for attempt in range(2):
            try:
                await context.bot.send_message(chat_id=user['user_id'], text=message)
                success += 1
                break
            except RetryAfter as error:
                if attempt:
                    failed += 1
                    break
                retry_after = error.retry_after
                seconds = retry_after.total_seconds() if hasattr(retry_after, 'total_seconds') else float(retry_after)
                await asyncio.sleep(seconds + 1)
            except TelegramError:
                failed += 1
                break
        await asyncio.sleep(.05)
    await status.edit_text(f'✅ Broadcast complete.\nDelivered: {success}\nFailed: {failed}')


async def stats_all_handler(update, context):
    if update.effective_user.id not in Config.ADMIN_IDS:
        await update.effective_message.reply_text('⛔ This command is only for admins.')
        return
    count = await db.get_users_count()
    await update.effective_message.reply_text(f'📊 Bot statistics\nUsers: {count}\nJob capacity: {Config.MAX_CONCURRENT_JOBS}')


async def button_handler(update, context):
    query = update.callback_query
    data = query.data or ''
    if data.startswith('flow:'):
        parts = data.split(':')
        state = context.user_data.get('session', {})
        if len(parts) != 3 or not state.get('id') or parts[2] != state['id'] or parts[1] not in ('cancel', 'done'):
            await query.answer('This button belongs to an earlier job. Use /status.', show_alert=True)
            return
        await query.answer()
        action = cancel_handler if parts[1] == 'cancel' else done_handler
        await action(update, context)
        return
    if data in ('cancel', 'done'):
        await query.answer('This button has expired. Use /status or type the command.', show_alert=True)
        return
    await query.answer()
    routes = {'menu': menu_handler, 'help': help_handler, 'about': about_handler,
              'stats': stats_handler, 'settings': settings_handler, 'status': status_handler}
    if data in routes:
        await routes[data](update, context)
    elif data in ('menu:edit', 'menu:files'):
        category = data.split(':')[1]
        text = 'Choose a video edit.' if category == 'edit' else 'Choose a file or archive tool.'
        await update.effective_message.reply_text(text, reply_markup=category_keyboard(category))
    elif data.startswith('tool:') and data[5:] in TOOLS:
        await begin(update, context, data[5:])
    elif data.startswith('option:'):
        parts = data.split(':')
        if len(parts) == 4 and parts[2] in CHOICES:
            await set_option(update, context, parts[2], parts[3], parts[1])
    elif data.startswith('pref:'):
        parts = data.split(':')
        allowed = {'compression': ('fast', 'hevc'), 'delivery': ('video', 'document')}
        if len(parts) == 3 and parts[2] in allowed.get(parts[1], ()):
            prefs = dict(await preferences(update, context))
            prefs[parts[1]] = parts[2]
            await db.save_preferences(update.effective_user.id, prefs)
            context.user_data['preferences'] = prefs
            await settings_handler(update, context)
    elif data in ('thumbnail', 'show_thumbnail', 'delete_thumbnail'):
        from handlers.thumbnail_handlers import (set_thumbnail_handler, show_thumbnail_handler,
                                                  delete_thumbnail_handler)
        await {'thumbnail': set_thumbnail_handler, 'show_thumbnail': show_thumbnail_handler,
               'delete_thumbnail': delete_thumbnail_handler}[data](update, context)
    else:
        await query.message.reply_text('This button has expired. Open /menu.')
