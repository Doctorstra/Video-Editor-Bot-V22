"""Personal Drive/MEGA connections and cancellable mirror/leech jobs."""
import asyncio
import logging
from pathlib import Path
import secrets
import tempfile
import time
import uuid
from telegram import InlineKeyboardButton, InlineKeyboardMarkup
from telegram.error import TelegramError
from config import Config
from database import db
from handlers.ui import controls
from handlers.workflows import busy, can_start, download_media, finish_status, stage, send_result, media_descriptor
from services import cloud
from utils.download_utils import DownloadProcessor, validate_url
from utils.security import ticket
from utils.validation import safe_filename

logger = logging.getLogger(__name__)


async def connect_handler(update, context):
    if len(context.args) != 1 or context.args[0].lower() not in cloud.PROVIDERS:
        await update.effective_message.reply_text('Connect your own cloud account:\n/connect drive\n/connect mega\n'
            '/clouds — connection status\n/disconnect drive|mega — remove stored credentials')
        return
    provider = context.args[0].lower()
    if not cloud.portal_configured():
        await update.effective_message.reply_text('The administrator must configure the HTTPS account portal, encryption key and rclone first. '
            'No cloud credentials should be sent in Telegram chat.')
        return
    if provider == 'drive' and not (Config.GOOGLE_CLIENT_ID and Config.GOOGLE_CLIENT_SECRET):
        await update.effective_message.reply_text('Google Drive OAuth is not configured on this server yet.')
        return
    token = await ticket('connect', update.effective_user.id, provider=provider, csrf=secrets.token_urlsafe(24))
    link = Config.PUBLIC_BASE_URL + '/connect/' + token
    await update.effective_message.reply_text('Connect your own ' + provider.upper() + ' account using this private link. '
        'It expires in 10 minutes. Do not share it. The bot operator hosts this page and manages the encryption key.',
        reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton('Connect account securely', url=link)]]))


async def clouds_handler(update, context):
    user = await db.get_user(update.effective_user.id) or {}
    accounts = user.get('cloud_accounts', {})
    portal_ready = cloud.portal_configured()
    available = {'drive': bool(portal_ready and Config.GOOGLE_CLIENT_ID and Config.GOOGLE_CLIENT_SECRET),
                 'mega': portal_ready}
    names = {'drive': 'Google Drive', 'mega': 'MEGA'}
    rows = []
    lines = ['☁️ Your cloud accounts', '']
    for provider in cloud.PROVIDERS:
        if provider in accounts:
            lines.append(f'{names[provider]} · Connected')
            rows.append([InlineKeyboardButton(f'Browse {names[provider]} files', callback_data=f'hub:list:{provider}')])
        elif available[provider]:
            lines.append(f'{names[provider]} · Ready to connect')
            rows.append([InlineKeyboardButton(f'Connect {names[provider]}', callback_data=f'hub:connect:{provider}')])
        else:
            lines.append(f'{names[provider]} · Operator setup required')
    lines.extend(['', 'Reply to a file with /upload drive or /upload mega.',
                  'Use /mirror <url> <provider> to save a direct download in your cloud account.',
                  'Use /leech <url> to download directly into Telegram.',
                  'Use /disconnect <provider> to remove a connection.'])
    rows.append([InlineKeyboardButton('← Telegram utilities', callback_data='hub:utilities')])
    await update.effective_message.reply_text('\n'.join(lines), reply_markup=InlineKeyboardMarkup(rows))


async def disconnect_handler(update, context):
    if len(context.args) != 1 or context.args[0] not in cloud.PROVIDERS:
        await update.effective_message.reply_text('Usage: /disconnect drive|mega')
        return
    if busy(context):
        await update.effective_message.reply_text('Cancel the current job with /cancel before disconnecting.')
        return
    await db.delete_cloud(update.effective_user.id, context.args[0])
    await update.effective_message.reply_text('✅ Stored connection removed. For Drive, you can also revoke this app in your Google account permissions.')


async def transfer_handler(update, context, *, command=None):
    if not await can_start(update, context):
        return
    command = command or update.effective_message.text.split()[0].split('@')[0][1:]
    state = {'action': command, 'id': uuid.uuid4().hex, 'created': time.monotonic(), 'files': [], 'stage': 'queued'}
    try:
        if command == 'upload':
            if len(context.args) != 1 or context.args[0] not in cloud.PROVIDERS:
                raise ValueError('Reply to a file with /upload drive|mega')
            reply = update.effective_message.reply_to_message
            if not reply or getattr(reply, 'has_protected_content', False):
                raise ValueError('Reply to an accessible, unprotected Telegram file.')
            state['media'] = media_descriptor(reply)
            if not state['media']:
                raise ValueError('Reply to a document, video, audio file or photo.')
            if state['media']['size'] > Config.INPUT_LIMIT:
                raise ValueError('The Telegram file exceeds the input size limit.')
            state['provider'] = context.args[0]
        elif command == 'mirror':
            if len(context.args) != 2 or context.args[1] not in cloud.PROVIDERS:
                raise ValueError('Usage: /mirror <public direct file URL> drive|mega')
            state.update(url=validate_url(context.args[0]), provider=context.args[1])
        elif command == 'cloudfiles':
            if len(context.args) != 1 or context.args[0] not in cloud.PROVIDERS:
                raise ValueError('Usage: /cloudfiles drive|mega')
            state['provider'] = context.args[0]
        elif len(context.args) == 1 and context.args[0].startswith(('http://', 'https://')):
            state['url'] = validate_url(context.args[0])
        elif len(context.args) >= 2 and context.args[0] in cloud.PROVIDERS:
            state.update(provider=context.args[0], path=cloud.cloud_path(' '.join(context.args[1:])))
        else:
            raise ValueError('Usage: /leech <direct URL> or /leech drive|mega <file path from /cloudfiles>')
        if state.get('url') and not Config.ENABLE_URL_UPLOAD:
            raise ValueError('URL downloads are disabled by the administrator.')
        if state.get('provider'):
            await cloud.account(update.effective_user.id, state['provider'])
    except ValueError as error:
        await update.effective_message.reply_text(str(error))
        return
    context.user_data['session'] = state
    state['status_message'] = await update.effective_message.reply_text(
        '⏳ Transfer queued. Use /status to check progress.', reply_markup=controls(state))
    context.user_data['task'] = context.application.create_task(transfer_job(update, context, state), update=update)


async def transfer_job(update, context, state):
    semaphore = context.application.bot_data.setdefault('job_slots', asyncio.Semaphore(Config.MAX_CONCURRENT_JOBS))
    try:
        async with semaphore:
            async with asyncio.timeout(Config.JOB_TIMEOUT):
                with tempfile.TemporaryDirectory(prefix='transfer-', dir=Config.DOWNLOAD_PATH) as directory:
                    root = Path(directory)
                    action, provider = state['action'], state.get('provider')
                    if action == 'cloudfiles':
                        await stage(state, 'Listing your cloud folder…')
                        files = await cloud.list_files(update.effective_user.id, provider)
                        await update.effective_message.reply_text('☁️ Files (first 20):\n' + (
                            '\n'.join(item['Path'] for item in files)[:3500] or 'No files yet.') +
                            f'\n\nUse /leech {provider} <path> to receive one file.')
                    else:
                        await stage(state, 'Downloading source…')
                        if state.get('media'):
                            filename = state['media']['name']
                        elif state.get('path'):
                            filename = Path(state['path']).name
                        else:
                            from urllib.parse import urlsplit, unquote
                            filename = unquote(Path(urlsplit(state['url']).path).name) or 'download.bin'
                            try:
                                safe_filename(filename)
                            except ValueError:
                                filename = 'download.bin'
                        source = root / safe_filename(filename)
                        if state.get('media'):
                            await download_media(context.bot, state['media'], source)
                        elif state.get('url'):
                            downloaded_name = await DownloadProcessor.download_from_url(state['url'], source)
                            if isinstance(downloaded_name, str) and downloaded_name != filename:
                                filename = downloaded_name
                                named = root / filename
                                source.rename(named)
                                source = named
                        else:
                            await cloud.download(update.effective_user.id, provider, state['path'], source)
                        if action in ('upload', 'mirror'):
                            await stage(state, 'Uploading to your ' + provider.upper() + ' account…')
                            relative = uuid.uuid4().hex[:10] + '_' + filename
                            await cloud.upload(update.effective_user.id, provider, source, relative)
                            await update.effective_message.reply_text(f'✅ Uploaded to your {provider.upper()} account.\n'
                                f'Folder: {Config.CLOUD_FOLDER}\nFile: {relative}\n/leech {provider} {relative}')
                        else:
                            await stage(state, 'Uploading to Telegram…')
                            await send_result(update, context, source, '✅ Leech complete.')
                        try:
                            await db.record_job(update.effective_user.id, action, source.stat().st_size)
                        except Exception:
                            logger.warning('Could not save statistics for a completed transfer')
        await finish_status(update, state, '✅ Transfer complete. /clouds · /menu')
    except asyncio.CancelledError:
        await finish_status(update, state, '⏹ Transfer cancelled. Check your cloud folder if its upload had already started.')
        raise
    except (ValueError, asyncio.TimeoutError) as error:
        await finish_status(update, state, '❌ ' + (str(error) if isinstance(error, ValueError) else 'Transfer timed out.'))
    except Exception:
        # Provider errors can contain account details; do not include raw error text in chat/logs.
        await finish_status(update, state, '❌ Transfer failed. Check the account, file, quota and server configuration.')
    finally:
        if context.user_data.get('session') is state:
            context.user_data.pop('session', None)
            context.user_data.pop('pending_video', None)
        context.user_data.pop('task', None)
