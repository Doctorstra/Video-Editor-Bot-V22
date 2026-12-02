"""Private-chat workflows with isolated state and background jobs."""
import asyncio
from contextlib import ExitStack
import logging
from pathlib import Path
import shutil
import tempfile
import time
import uuid

from PIL import Image, ImageOps
from telegram.error import BadRequest, NetworkError, RetryAfter, TelegramError
from config import Config
from database import db
from handlers.ui import TOOLS, CHOICES, controls, keyboard, menu_keyboard
from utils.archive_utils import ArchiveProcessor, in_thread
from utils.download_utils import DownloadProcessor, validate_url
from utils.validation import timestamp, safe_filename, telegram_text
from utils.video_utils import VideoProcessor as VP

logger = logging.getLogger(__name__)
ARCHIVE_SUFFIXES = ('.zip', '.tar', '.tar.gz', '.tgz')


def busy(context):
    task = context.user_data.get('task')
    return task is not None and not task.done()


async def can_start(update, context):
    if busy(context):
        await update.effective_message.reply_text('A job is running. Use /status or /cancel first.')
        return False
    state = context.user_data.get('session')
    if state and state.get('files'):
        await update.effective_message.reply_text(
            'Your batch already has files. Finish it or cancel before starting another tool.',
            reply_markup=controls(state, batch=True))
        return False
    return True


async def preferences(update, context):
    if 'preferences' not in context.user_data:
        user = await db.get_user(update.effective_user.id) or {}
        context.user_data['preferences'] = user.get('preferences', {'compression': 'fast', 'delivery': 'video'})
    return context.user_data['preferences']


async def begin(update, context, action, args=None):
    message = update.effective_message
    if not await can_start(update, context):
        return
    if action not in TOOLS:
        return
    if (action == 'download' and not Config.ENABLE_URL_UPLOAD) or (
            action == 'add_watermark' and not Config.ENABLE_WATERMARK):
        await message.reply_text('This feature is disabled by the bot administrator.')
        return
    if action == 'add_watermark' and args == []:
        args = ['bottom-right']
    if action == 'merge' and args == []:
        args = ['fast']
    args = args or []
    track = None
    audio_format = 'mp3'
    if action == 'merge' and args and args not in (['normalize'], ['fast']):
        await message.reply_text('Use /merge for matching clips or /merge normalize for mixed formats and sizes.')
        return
    watermark_size = None
    if action == 'add_watermark' and len(args) > 1:
        if len(args) != 2 or not args[1].isascii() or not args[1].isdigit() or len(args[1]) > 2 or not 5 <= int(args[1]) <= 80:
            await message.reply_text('Use /add_watermark <position> [size from 5 to 80], for example /add_watermark top-left 25.')
            return
        watermark_size = int(args[1])
    if action == 'extract_audio' and args and args[-1].lower() in ('mp3', 'flac', 'wav'):
        audio_format = args[-1].lower()
        args = args[:-1]
    if action in ('extract_audio', 'extract_subs') and args:
        if len(args) != 1 or not args[0].isascii() or not args[0].isdigit() or len(args[0]) > 3 or int(args[0]) < 1:
            syntax = '[track number] [mp3|flac|wav]' if action == 'extract_audio' else '[track number]'
            await message.reply_text(f'Use /{action} {syntax}. Find track numbers with /metadata.')
            return
        track = int(args[0])
    state = {'action': action, 'id': uuid.uuid4().hex[:16], 'files': [], 'created': time.monotonic()}
    if track is not None:
        state['track'] = track
    if action == 'extract_audio':
        state['audio_format'] = audio_format
    if action == 'merge':
        state['normalize'] = False
    if watermark_size is not None:
        state['watermark_size'] = watermark_size
    if action == 'extract' and args:
        message_text = (message.text or '').split(maxsplit=1)
        state['member_path'] = message_text[1] if len(message_text) == 2 else ' '.join(args)
    if action in ('extract', 'archive_list') and context.user_data.get('pending_archive'):
        state['attachment'] = context.user_data['pending_archive']
    pending = context.user_data.get('pending_video')
    if pending and action not in ('merge', 'archive', 'extract', 'archive_list', 'download'):
        state['video'] = pending
    context.user_data['session'] = state
    if action in CHOICES:
        if args:
            await set_option(update, context, action, args[0], state['id'])
            return
        # Default compression is available as a visible choice, never silently ignored.
        default = (await preferences(update, context)).get('compression', 'fast') if action == 'compress' else None
        rows = [[(label + (' ✓' if value == default else ''),
                  f'option:{state["id"]}:{action}:{value}')] for label, value in CHOICES[action]]
        rows.append([('⏹ Cancel', f'flow:cancel:{state["id"]}')])
        state['step'] = 'option'
        await message.reply_text(TOOLS[action][1], reply_markup=keyboard(rows))
        return
    if action in ('trim', 'rename', 'screenshot', 'download'):
        state['step'] = 'parameter'
        if args:
            await parameter(update, context, ' '.join(args))
        else:
            await message.reply_text(TOOLS[action][1], reply_markup=controls(state))
        return
    if action in ('add_audio', 'add_subs'):
        state['step'] = 'attachment'
        await message.reply_text(TOOLS[action][1], reply_markup=controls(state))
        return
    await ready(update, context)


async def set_option(update, context, action, value, session_id=None):
    state = context.user_data.get('session', {})
    if busy(context) or state.get('action') != action or (session_id and state.get('id') != session_id):
        await update.effective_message.reply_text('This choice has expired. Open /menu to start again.')
        return
    allowed = [v for _, v in CHOICES[action]]
    if value.lower() not in allowed:
        state['step'] = 'option'
        rows = [[(label, f'option:{state["id"]}:{action}:{choice}')] for label, choice in CHOICES[action]]
        rows.append([('⏹ Cancel', f'flow:cancel:{state["id"]}')])
        await update.effective_message.reply_text('Choose one of the options below.', reply_markup=keyboard(rows))
        return
    state['option'] = value.lower()
    if action == 'merge':
        state['normalize'] = state['option'] == 'normalize'
    if action == 'add_watermark':
        state['step'] = 'attachment'
        await update.effective_message.reply_text('Send a PNG/JPG image for the watermark.', reply_markup=controls(state))
        return
    await ready(update, context)


async def parameter(update, context, text):
    state = context.user_data.get('session', {})
    action = state.get('action')
    try:
        if action == 'trim':
            values = text.split()
            if len(values) != 2:
                raise ValueError('Send start and duration, for example: 00:00:10 00:00:30')
            state['start'] = timestamp(values[0])
            state['duration'] = timestamp(values[1], positive=True)
        elif action == 'screenshot':
            state['timestamp'] = timestamp(text.strip())
        elif action == 'rename':
            state['name'] = safe_filename(text.strip())
        elif action == 'download':
            state['url'] = validate_url(text.strip())
            await launch(update, context)
            return
        else:
            return
    except ValueError as error:
        await update.effective_message.reply_text(str(error), reply_markup=controls(state))
        return
    await ready(update, context)


async def ready(update, context):
    state = context.user_data['session']
    state['step'] = 'media'
    action = state['action']
    if action in ('extract', 'archive_list') and state.get('attachment'):
        await launch(update, context)
    elif state.get('video') and action not in ('merge', 'archive', 'extract', 'archive_list'):
        await launch(update, context)
    else:
        prompt = TOOLS[action][1] if action in ('merge', 'archive', 'extract', 'archive_list', 'extract_audio', 'extract_subs') else ''
        if action not in ('merge', 'archive', 'extract', 'archive_list'):
            prompt = (prompt + '\n\n' if prompt else '') + 'Send the video now (as a video or document).'
        if action == 'archive':
            prompt = f'Creating {state["option"].upper()}. Send files, then /done.'
        if action == 'merge':
            prompt = ('Send at least two clips in order, then tap Finish. '
                      + ('The bot will normalize their sizes, frame rates and audio.' if state['normalize']
                         else 'Use clips with matching codecs, dimensions and audio tracks.'))
        await update.effective_message.reply_text(prompt, reply_markup=controls(state, batch=action in ('merge', 'archive')))


def media_descriptor(message):
    if message.video:
        file, kind = message.video, 'video'
    elif message.document:
        file = message.document
        ext = Path(file.file_name or '').suffix.lower()
        mime = file.mime_type or ''
        kind = ('video' if mime.startswith('video/') or ext in ('.mp4', '.mkv', '.mov', '.avi', '.webm', '.m4v')
                else 'audio' if mime.startswith('audio/') or ext in ('.mp3', '.aac', '.wav', '.m4a', '.ogg', '.flac')
                else 'image' if ext in ('.png', '.jpg', '.jpeg', '.webp') else 'document')
    elif message.audio:
        file, kind = message.audio, 'audio'
    elif message.photo:
        file, kind = message.photo[-1], 'image'
    else:
        return None
    fallback = {'image': 'image.jpg', 'audio': 'audio.mp3', 'video': 'video.mp4', 'document': 'file.bin'}[kind]
    name = getattr(file, 'file_name', None) or fallback
    # Incoming names are display data, never paths. Invalid ones use a safe fallback.
    try:
        safe_filename(name)
    except ValueError:
        name = fallback
    return {'file_id': file.file_id, 'name': name, 'size': file.file_size or 0, 'kind': kind}


async def media_handler(update, context):
    message = update.effective_message
    if getattr(message, 'has_protected_content', False):
        await message.reply_text('Telegram protects this file. Send a file you can share to use the editor.')
        return
    if busy(context):
        await message.reply_text('A job is running. Use /status or /cancel.')
        return
    state = context.user_data.get('session')
    if state and state['action'] == 'share_batch':
        from handlers.library_handlers import add_share_file
        await add_share_file(update, state)
        return
    media = media_descriptor(message)
    if not media:
        return
    if media['size'] > Config.INPUT_LIMIT:
        await message.reply_text(f'This file is too large. Input limit: {VP.format_size(Config.INPUT_LIMIT)}.')
        return
    if state and state.get('action') == 'thumbnail':
        if media['kind'] != 'image':
            await message.reply_text('Send a photo or PNG/JPG document, or /cancel.')
            return
        state['attachment'] = media
        await launch(update, context)
        return
    if not state:
        if media['kind'] == 'video':
            context.user_data.pop('pending_archive', None)
            context.user_data['pending_video'] = media
            await message.reply_text(f'🎬 {media["name"]}\nChoose a tool below. This video is ready to use.',
                                     reply_markup=menu_keyboard())
        elif media['name'].lower().endswith(ARCHIVE_SUFFIXES):
            context.user_data.pop('pending_video', None)
            context.user_data['pending_archive'] = media
            from handlers.ui import category_keyboard
            await message.reply_text(f'📁 {media["name"]}\nChoose Archive contents to inspect it or Extract archive to extract it.',
                                     reply_markup=category_keyboard('files'))
        else:
            await message.reply_text(
                'Reply with /save to keep this file or /share to share it. '
                'Open Files & archives for archive tools or use /set_thumbnail to save a thumbnail.',
                reply_markup=menu_keyboard())
        return
    if state.get('step') in ('option', 'parameter'):
        if media['kind'] == 'video' and state['action'] not in ('archive', 'merge', 'download'):
            state['video'] = media
            hint = 'Use the buttons above to continue.' if state['step'] == 'option' else TOOLS[state['action']][1]
            await message.reply_text('Video received. ' + hint, reply_markup=controls(state))
        else:
            await message.reply_text('Choose the option or send the requested text first.')
        return
    action = state['action']
    if state.get('step') == 'attachment':
        expected = {'add_audio': 'audio', 'add_subs': 'document', 'add_watermark': 'image'}[action]
        valid = media['kind'] == expected
        if action == 'add_subs':
            valid = media['name'].lower().endswith(('.srt', '.vtt'))
        if not valid:
            prompt = 'Send a PNG/JPG image for the watermark.' if action == 'add_watermark' else TOOLS[action][1]
            await message.reply_text(prompt, reply_markup=controls(state))
            return
        state['attachment'] = media
        await ready(update, context)
        return
    if action in ('archive', 'merge'):
        if action == 'merge' and media['kind'] != 'video':
            await message.reply_text('Merge accepts video files only.')
            return
        if len(state['files']) >= Config.MAX_BATCH_FILES:
            await message.reply_text(f'Batch limit: {Config.MAX_BATCH_FILES} files. Use /done or /cancel.')
            return
        if sum(f['size'] for f in state['files']) + media['size'] > Config.INPUT_LIMIT:
            await message.reply_text('The batch exceeds the input size limit. Use /done or /cancel.')
            return
        state['files'].append(media)
        await message.reply_text(f'✅ Added {len(state["files"])}: {media["name"]}\nSend more, or finish with /done.',
                                 reply_markup=controls(state, batch=True))
        return
    if action in ('extract', 'archive_list'):
        if not media['name'].lower().endswith(ARCHIVE_SUFFIXES):
            await message.reply_text('Send a ZIP, TAR, TAR.GZ or TGZ archive.')
            return
        state['attachment'] = media
    elif media['kind'] == 'video':
        state['video'] = media
    else:
        await message.reply_text('Send a video file, or /cancel.')
        return
    await launch(update, context)


async def text_handler(update, context):
    if busy(context):
        await update.effective_message.reply_text('A job is running. Use /status or /cancel.')
        return
    state = context.user_data.get('session', {})
    if state.get('step') == 'parameter':
        await parameter(update, context, update.effective_message.text)
    elif state.get('action') == 'share_batch':
        await update.effective_message.reply_text('Send files or an album, then tap Finish.', reply_markup=controls(state, batch=True))
    elif state:
        action = state['action']
        if state.get('step') == 'option':
            hint = 'Choose a button in the last prompt.'
        elif action == 'thumbnail':
            hint = 'Send a photo or image document to set the thumbnail.'
        elif state.get('step') == 'attachment':
            hint = ('Send a PNG or JPEG watermark image.' if action == 'add_watermark' else TOOLS[action][1])
        elif action in ('merge', 'archive', 'extract', 'archive_list'):
            hint = 'Send a file to continue. Use /done for a merge or archive batch.'
        else:
            hint = 'Send a video to continue.'
        await update.effective_message.reply_text(hint, reply_markup=controls(state, batch=action in ('merge', 'archive')))
    else:
        await update.effective_message.reply_text('Send a video or choose a tool from /menu.', reply_markup=menu_keyboard())


async def done_handler(update, context):
    state = context.user_data.get('session', {})
    if busy(context):
        await update.effective_message.reply_text('Your job is already running. Use /status or /cancel.')
        return
    if state.get('step') == 'option':
        await update.effective_message.reply_text('Choose a format or mode before finishing.')
        return
    if state.get('action') == 'share_batch':
        from handlers.library_handlers import finish_share_batch
        await finish_share_batch(update, context, state)
        return
    minimum = 2 if state.get('action') == 'merge' else 1
    if state.get('action') not in ('archive', 'merge'):
        await update.effective_message.reply_text('No batch is waiting. Start /merge, /archive or /sharebatch.')
    elif len(state['files']) < minimum:
        await update.effective_message.reply_text(f'Add at least {minimum} file(s) before finishing.')
    else:
        await launch(update, context)


async def cancel_handler(update, context):
    task = context.user_data.get('task')
    if not any(context.user_data.get(key) for key in ('session', 'pending_video', 'pending_archive', 'task')):
        await update.effective_message.reply_text('There is no active job to cancel.', reply_markup=menu_keyboard())
        return
    if task and not task.done():
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    context.user_data.pop('session', None)
    context.user_data.pop('pending_video', None)
    context.user_data.pop('pending_archive', None)
    context.user_data.pop('task', None)
    await update.effective_message.reply_text('⏹ Cancelled. Choose a tool to start again.', reply_markup=menu_keyboard())


async def status_handler(update, context):
    state = context.user_data.get('session')
    if not state:
        if context.user_data.get('pending_video'):
            text = 'No job running. Your video is ready for another tool.'
        elif context.user_data.get('pending_archive'):
            text = 'No job running. Your archive is ready to inspect or extract.'
        else:
            text = 'No active job. Send a file or choose a tool.'
    else:
        elapsed = int(time.monotonic() - state['created'])
        waiting = {'option': 'Choose a format or mode', 'parameter': 'Send the requested text',
                   'attachment': 'Send the requested attachment', 'media': 'Send your file'}
        stage_text = state.get('stage') or waiting.get(state.get('step'), 'Preparing')
        text = f'📋 {state["action"].replace("_", " ").title()}\n{stage_text}\nElapsed: {elapsed}s'
        if state['action'] in ('merge', 'archive', 'share_batch'):
            text += f'\nFiles collected: {len(state["files"])}'
    await update.effective_message.reply_text(text, reply_markup=controls(state) if state else menu_keyboard())


async def launch(update, context):
    state = context.user_data['session']
    state['stage'] = 'queued'
    state['status_message'] = await update.effective_message.reply_text('⏳ Queued. Use /status or /cancel.', reply_markup=controls(state))
    # No awaiting the job here: new updates (including /cancel) remain responsive.
    context.user_data['task'] = context.application.create_task(run_job(update, context, state), update=update)


async def stage(state, text):
    state['stage'] = text
    try:
        await state['status_message'].edit_text('⏳ ' + text, reply_markup=controls(state))
    except TelegramError:
        logger.debug('Could not update job progress')


async def finish_status(update, state, text, *, reply_markup=None):
    """Report a result even if the progress message was deleted during the job."""
    try:
        await state['status_message'].edit_text(text, reply_markup=reply_markup)
    except BadRequest:
        try:
            await update.effective_message.reply_text(text, reply_markup=reply_markup)
        except TelegramError:
            logger.debug('Could not post the final job status')
    except TelegramError:
        logger.debug('Could not update the final job status')


async def download_media(bot, media, path):
    if media['size'] > Config.INPUT_LIMIT:
        raise ValueError('The file exceeds the input size limit.')
    file = await bot.get_file(media['file_id'])
    if file.file_size and file.file_size > Config.INPUT_LIMIT:
        raise ValueError('The file exceeds the input size limit.')
    await file.download_to_drive(custom_path=path)
    if path.stat().st_size > Config.INPUT_LIMIT:
        raise ValueError('The file exceeds the input size limit.')


async def send_result(update, context, path, caption, kind='document', thumbnail=None):
    if not path.is_file() or not path.stat().st_size:
        raise ValueError('No output was produced. Check the timestamp or media tracks and try again.')
    if path.stat().st_size > Config.OUTPUT_LIMIT:
        raise ValueError(f'Output exceeds {VP.format_size(Config.OUTPUT_LIMIT)}. Try compression or a shorter clip.')
    kwargs = {'chat_id': update.effective_chat.id, 'caption': telegram_text(caption, 1024),
              'write_timeout': 120, 'read_timeout': 120}
    with ExitStack() as stack:
        source = stack.enter_context(path.open('rb'))
        if thumbnail and kind in ('video', 'document'):
            kwargs['thumbnail'] = stack.enter_context(thumbnail.open('rb'))
        if kind == 'document':
            await context.bot.send_document(document=source, filename=path.name, **kwargs)
            return
        try:
            if kind == 'photo':
                await context.bot.send_photo(photo=source, **kwargs)
            elif kind == 'audio':
                await context.bot.send_audio(audio=source, **kwargs)
            elif kind == 'video':
                await context.bot.send_video(video=source, supports_streaming=True, **kwargs)
        except BadRequest:
            # Telegram explicitly refused the preview. Retrying a network timeout could duplicate an upload.
            source.seek(0)
            kwargs.pop('thumbnail', None)
            kwargs['caption'] = 'Sent as a file.\n' + telegram_text(caption, 1007)
            await context.bot.send_document(document=source, filename=path.name, **kwargs)


def make_thumbnail(source, target):
    with Image.open(source) as image:
        image = ImageOps.exif_transpose(image).convert('RGB')
        image.thumbnail((320, 320))
        image.save(target, 'JPEG', quality=80)


def resize_watermark(source, target, width, height, percent):
    with Image.open(source) as image:
        overlay = ImageOps.exif_transpose(image).convert('RGBA')
        overlay.thumbnail((max(1, width * percent // 100), max(1, height * percent // 100)))
        overlay.save(target, 'PNG')


async def run_job(update, context, state):
    semaphore = context.application.bot_data.setdefault('job_slots', asyncio.Semaphore(Config.MAX_CONCURRENT_JOBS))
    completed = False
    try:
        async with semaphore:
            async with asyncio.timeout(Config.JOB_TIMEOUT):
                with tempfile.TemporaryDirectory(prefix='job-', dir=Config.DOWNLOAD_PATH) as directory:
                    await execute_job(update, context, state, Path(directory))
        completed = True
        text = {'metadata': '✅ Video inspected. Choose another tool to use this video again.',
                'archive_list': '✅ Archive inspected. Use /extract or /extract <path> to use this archive again.'
                }.get(state['action'], '✅ Complete. Send another file or open /menu.')
        await finish_status(update, state, text, reply_markup=menu_keyboard())
    except asyncio.CancelledError:
        await finish_status(update, state, '⏹ Job cancelled.')
        raise
    except (ValueError, asyncio.TimeoutError) as error:
        text = str(error) if isinstance(error, ValueError) else 'The job timed out. Try a smaller file or shorter clip.'
        await finish_status(update, state, '❌ ' + text, reply_markup=menu_keyboard())
    except RetryAfter:
        await finish_status(update, state, 'Telegram is rate limiting the bot. Wait a moment before retrying.')
    except BadRequest:
        await finish_status(update, state, 'Telegram could not accept that file or message. Try a smaller file or a different format.')
    except NetworkError:
        await finish_status(update, state, 'Telegram interrupted the transfer. Check this chat for the result before trying again.')
    except Exception:
        logger.exception('Job failed (%s)', state['action'])
        await finish_status(update, state, '❌ The job could not finish. Check your file and try again.',
                            reply_markup=menu_keyboard())
    finally:
        if context.user_data.get('session') is state:
            context.user_data.pop('session', None)
            if completed and state['action'] == 'metadata':
                context.user_data['pending_video'] = state['video']
            else:
                context.user_data.pop('pending_video', None)
            if completed and state['action'] == 'archive_list':
                context.user_data['pending_archive'] = state['attachment']
            elif state['action'] != 'extract':
                context.user_data.pop('pending_archive', None)
        context.user_data.pop('task', None)


async def execute_job(update, context, state, root):
    action = state['action']
    user_id = update.effective_user.id
    prefs = await preferences(update, context)
    await stage(state, 'Downloading files…')
    inputs = []
    for i, media in enumerate(state.get('files', [])):
        # Separate numbered directories preserve filenames without collisions.
        parent = root / str(i)
        parent.mkdir()
        path = parent / media['name']
        await download_media(context.bot, media, path)
        inputs.append(path)
    video = state.get('video')
    source = root / ('input' + Path(video['name']).suffix.lower()) if video else None
    if source:
        await download_media(context.bot, video, source)
        inputs.append(source)
    attachment = state.get('attachment')
    extra = root / ('attachment' + Path(attachment['name']).suffix.lower()) if attachment else None
    if extra:
        await download_media(context.bot, attachment, extra)
        inputs.append(extra)
    input_size = sum(path.stat().st_size for path in inputs)
    if state.get('files') and input_size > Config.INPUT_LIMIT:
        raise ValueError('The downloaded batch exceeds the input size limit.')
    await stage(state, 'Processing ' + action.replace('_', ' ') + '…')
    result = root / 'result.mp4'
    kind = 'video' if prefs.get('delivery', 'video') == 'video' else 'document'
    caption = '✅ ' + action.replace('_', ' ').title() + ' complete.'
    if source:
        info = await VP.get_video_info(source)
        streams = info.get('streams', [])
        if not any(s.get('codec_type') == 'video' for s in streams):
            raise ValueError('This file does not contain a video track.')
        duration = float(info.get('format', {}).get('duration') or 0)
        if action == 'extract_audio' and not any(s.get('codec_type') == 'audio' for s in streams):
            raise ValueError('This video has no audio track to extract.')
        if action == 'extract_subs' and not any(s.get('codec_type') == 'subtitle' for s in streams):
            raise ValueError('This video has no embedded subtitles. Automatic transcription is not supported.')
        if action in ('extract_audio', 'extract_subs') and 'track' in state:
            stream_type = 'audio' if action == 'extract_audio' else 'subtitle'
            count = sum(s.get('codec_type') == stream_type for s in streams)
            if state['track'] > count:
                raise ValueError(f'This video has {count} {stream_type} track(s). Use /metadata to see them.')
        if action == 'trim' and duration and (float(state['start']) >= duration or float(state['start']) + float(state['duration']) > duration + .1):
            raise ValueError(f'The trim range exceeds the video duration ({duration:.2f}s).')
        if action == 'screenshot' and duration and float(state['timestamp']) >= duration:
            raise ValueError(f'The timestamp must be less than the video duration ({duration:.2f}s).')
    if action == 'thumbnail':
        normalized = root / 'thumbnail.jpg'
        await in_thread(make_thumbnail, extra, normalized)
        sent = await update.effective_message.reply_photo(photo=normalized, caption='🖼 Permanent thumbnail saved.')
        await db.save_thumbnail(user_id, sent.photo[-1].file_id)
        return
    if action == 'metadata':
        fmt = info.get('format', {})
        lines = [f'ℹ️ {video["name"]}', f'Duration: {duration:.2f}s',
                 f'Size: {VP.format_size(source.stat().st_size)}', f'Format: {fmt.get("format_name", "unknown")}',
                 f'Bitrate: {int(fmt.get("bit_rate") or 0) // 1000} kbps']
        track_numbers = {}
        for stream in streams[:30]:
            stream_type = stream.get('codec_type', 'track')
            track_numbers[stream_type] = track_numbers.get(stream_type, 0) + 1
            detail = f'{stream_type.title()} {track_numbers[stream_type]} · {stream.get("codec_name", "unknown")}'
            if stream.get('width'):
                detail += f' · {stream["width"]}×{stream["height"]}'
            tags = stream.get('tags', {})
            for field in ('language', 'title'):
                if tags.get(field):
                    detail += f' · {str(tags[field])[:70]}'
            lines.append(detail)
        if len(streams) > 30:
            lines.append(f'{len(streams) - 30} more streams.')
        await update.effective_message.reply_text('\n'.join(lines)[:4000])
    else:
        if action == 'compress':
            await VP.compress_video(source, result, state['option'])
            change = (1 - result.stat().st_size / max(input_size, 1)) * 100
            caption += f'\n{VP.format_size(input_size)} → {VP.format_size(result.stat().st_size)}'
            caption += f'\n{change:.1f}% smaller.' if change >= 0 else '\nThis source did not shrink with the chosen preset.'
        elif action == 'trim':
            await VP.trim_video(source, result, state['start'], state['duration'])
        elif action == 'merge':
            await VP.merge_videos(inputs, result, normalize=state.get('normalize', False), output_limit=Config.OUTPUT_LIMIT)
        elif action == 'rename':
            name = state['name']
            if not Path(name).suffix:
                name += source.suffix
            result = root / 'renamed' / name
            result.parent.mkdir()
            shutil.copyfile(source, result)
            kind = 'document'
        elif action == 'encode':
            result = root / ('result.' + state['option'])
            await VP.encode_video(source, result)
            if state['option'] != 'mp4':
                kind = 'document'
        elif action == 'resize':
            await VP.resize_video(source, result, state['option'])
        elif action == 'rotate':
            await VP.rotate_video(source, result, state['option'])
        elif action == 'mute':
            result = root / ('muted' + source.suffix)
            await VP.mute_video(source, result)
            if source.suffix != '.mp4':
                kind = 'document'
        elif action == 'screenshot':
            result, kind = root / 'screenshot.jpg', 'photo'
            await VP.generate_screenshot(source, result, state['timestamp'])
        elif action == 'extract_audio':
            audio_format = state.get('audio_format', 'mp3')
            result = root / ('audio.' + audio_format)
            kind = 'audio' if audio_format == 'mp3' else 'document'
            await VP.extract_audio(source, result, state.get('track'))
        elif action == 'extract_subs':
            result, kind = root / 'subtitles.srt', 'document'
            await VP.extract_subtitles(source, result, state.get('track', 1))
        elif action == 'add_audio':
            await VP.add_audio(source, extra, result)
        elif action == 'add_subs':
            await VP.add_subtitles(source, extra, result)
        elif action == 'add_watermark':
            if 'watermark_size' in state:
                stream = next((item for item in streams if item.get('codec_type') == 'video'
                               and item.get('width') and item.get('height')), None)
                if stream is None:
                    raise ValueError('Could not determine the video dimensions for the watermark.')
                width, height = stream['width'], stream['height']
                rotation = next((item['rotation'] for item in stream.get('side_data_list', [])
                                 if 'rotation' in item), 0)
                if rotation % 180:
                    width, height = height, width
                overlay = root / 'overlay.png'
                await in_thread(resize_watermark, extra, overlay, width, height, state['watermark_size'])
                extra = overlay
            await VP.add_watermark(source, extra, result, state['option'])
        elif action == 'archive':
            result, kind = root / ('archive.' + state['option']), 'document'
            # Uniquify duplicate basenames in the archive, preserving every file.
            staging = root / 'archive-files'
            staging.mkdir()
            files = []
            for i, path in enumerate(inputs):
                target = staging / f'{i + 1:02d}_{path.name}'
                shutil.copyfile(path, target)
                files.append(target)
            await ArchiveProcessor.create_archive(files, result, state['option'])
        elif action in ('extract', 'archive_list'):
            extracted = root / 'extracted'
            if action == 'archive_list':
                names = await ArchiveProcessor.extract_archive(extra, extracted, list_only=True)
                if not names:
                    raise ValueError('The archive contains no files.')
                page = 'Archive files. Use /extract <path> to get just one file.\n'
                for name in sorted(names):
                    line = '\n' + name
                    if len(page) + len(line) > 1800:
                        await update.effective_message.reply_text(page)
                        page = 'Archive files (continued)\n'
                    page += line
                await update.effective_message.reply_text(page)
            else:
                await ArchiveProcessor.extract_archive(extra, extracted, member_path=state.get('member_path'))
                files = sorted(p for p in extracted.rglob('*') if p.is_file())
                if not files:
                    raise ValueError('The archive contains no files.')
                await stage(state, f'Uploading {len(files)} extracted files…')
                for path in files:
                    await send_result(update, context, path, '📂 ' + str(path.relative_to(extracted)))
            result = None
        elif action == 'download':
            result, kind = root / 'download.bin', 'document'
            filename = await DownloadProcessor.download_from_url(state['url'], result)
            if isinstance(filename, str):
                named = root / 'url-file' / filename
                named.parent.mkdir()
                result.rename(named)
                result = named
            input_size = result.stat().st_size
        else:
            raise ValueError('Unknown tool. Open /menu to choose another.')
        if result:
            await stage(state, 'Uploading result…')
            if prefs.get('output_caption') and result.is_file():
                from handlers.caption_handlers import validate_template
                template = validate_template(prefs['output_caption'])
                caption = template.format(filename=result.name, size=VP.format_size(result.stat().st_size),
                                          tool=action.replace('_', ' ').title())
            thumb = None
            thumbnail_id = await db.get_thumbnail(user_id) if kind in ('video', 'document') else None
            if thumbnail_id:
                try:
                    raw, thumb = root / 'saved-thumbnail', root / 'thumbnail.jpg'
                    await download_media(context.bot, {'file_id': thumbnail_id, 'size': 0}, raw)
                    await in_thread(make_thumbnail, raw, thumb)
                except Exception:
                    logger.warning('Could not prepare saved thumbnail', exc_info=True)
                    thumb = None
            await send_result(update, context, result, caption, kind, thumb)
    try:
        await db.record_job(user_id, action, input_size)
    except Exception:
        logger.exception('Could not record completed job')
