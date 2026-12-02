"""Video Studio Telegram bot entry point."""
import asyncio
import logging
from logging.handlers import RotatingFileHandler
import shutil
from telegram import BotCommand, BotCommandScopeAllGroupChats, BotCommandScopeAllPrivateChats, Update
from telegram.error import BadRequest, Forbidden, NetworkError, RetryAfter, TelegramError
from telegram.ext import (Application, ApplicationHandlerStop, CommandHandler,
                          MessageHandler, CallbackQueryHandler, TypeHandler, InlineQueryHandler,
                          ChatJoinRequestHandler, filters)
from config import Config
from database import db
import handlers as h
from handlers.features import (UTILITY_COMMANDS, access_guard, feature_callback,
                               inline_handler, join_request_handler)
from handlers.archive_handlers import archive_list_handler
from services.account_portal import start_portal, stop_portal

logging.basicConfig(
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s', level=logging.INFO,
    handlers=[RotatingFileHandler('logs/bot.log', maxBytes=5_000_000, backupCount=3), logging.StreamHandler()])
# HTTP request URLs contain the bot token. Keep them out of routine logs.
logging.getLogger('httpx').setLevel(logging.WARNING)
logger = logging.getLogger(__name__)

COMMANDS = {
    'start': (h.start_handler, 'Welcome and quick start'),
    'menu': (h.menu_handler, 'Browse all editing tools'),
    'help': (h.help_handler, 'Examples and supported formats'),
    'cancel': (h.cancel_handler, 'Cancel a prompt or running job'),
    'status': (h.status_handler, 'Check the current job'),
    'settings': (h.settings_handler, 'Save your preferences'),
    'compress': (h.compress_handler, 'Compress with Fast or HEVC'),
    'trim': (h.trim_handler, 'Trim by start time and duration'),
    'merge': (h.merge_handler, 'Merge matching videos'),
    'rename': (h.rename_handler, 'Rename a file'),
    'encode': (h.encode_handler, 'Convert to MP4, MKV, MOV or AVI'),
    'resize': (h.resize_handler, 'Resize to 480p, 720p or 1080p'),
    'rotate': (h.rotate_handler, 'Rotate a video'),
    'mute': (h.mute_handler, 'Remove audio'),
    'screenshot': (h.screenshot_handler, 'Capture a frame'),
    'metadata': (h.metadata_handler, 'View video details'),
    'extract_audio': (h.extract_audio_handler, 'Extract MP3, FLAC or WAV audio'),
    'extract_subs': (h.extract_subs_handler, 'Extract embedded text subtitles'),
    'add_audio': (h.add_audio_handler, 'Replace a video audio track'),
    'add_subs': (h.add_subs_handler, 'Add switchable subtitles'),
    'add_watermark': (h.add_watermark_handler, 'Add a watermark image'),
    'archive': (h.archive_handler, 'Create ZIP or TAR archives'),
    'extract': (h.extract_handler, 'Extract ZIP or TAR archives'),
    'archive_list': (archive_list_handler, 'List files in a ZIP or TAR archive'),
    'download': (h.download_handler, 'Download a direct file URL'),
    'done': (h.done_handler, 'Finish a merge or archive batch'),
    'set_thumbnail': (h.set_thumbnail_handler, 'Save a permanent thumbnail'),
    'show_thumbnail': (h.show_thumbnail_handler, 'View your thumbnail'),
    'delete_thumbnail': (h.delete_thumbnail_handler, 'Remove your thumbnail'),
    'stats': (h.stats_handler, 'Your completed jobs and recent tools'),
    'storage': (h.storage_handler, 'File limits and lifetime usage'),
    'about': (h.about_handler, 'About Video Studio'),
    'generate_link': (h.generate_link_handler, 'Reply to a file to create a Telegram share link'),
    'broadcast': (h.broadcast_handler, 'Admin: broadcast a message'),
    'stats_all': (h.stats_all_handler, 'Admin: bot statistics'),
}


COMMANDS.update(UTILITY_COMMANDS)


class VideoApplication(Application):
    async def stop(self):
        # PTB waits for create_task jobs on shutdown. Cancel ours first.
        tasks = [data['task'] for data in self.user_data.values()
                 if data.get('task') and not data['task'].done()]
        broadcast = self.bot_data.get('broadcast_task')
        if broadcast is not None and not broadcast.done():
            tasks.append(broadcast)
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        await super().stop()


async def private_chat_only(update, context):
    """Compatibility alias for the new group-aware access guard."""
    await access_guard(update, context)


async def unknown_command(update, context):
    await update.effective_message.reply_text('Unknown command. Open /menu or /help to see available tools.')


async def error_handler(update, context):
    logger.error('Update handler failed', exc_info=(type(context.error), context.error, context.error.__traceback__))
    if not isinstance(update, Update) or not update.effective_message or isinstance(context.error, Forbidden):
        return
    if isinstance(context.error, RetryAfter):
        text = 'Telegram is receiving too many requests. Wait a moment before trying again.'
    elif isinstance(context.error, BadRequest):
        text = 'Telegram rejected the action. Check the file, message or bot permissions before retrying.'
    elif isinstance(context.error, NetworkError):
        text = 'Telegram is temporarily unreachable. Check /status before retrying an upload.'
    else:
        text = 'That action could not finish. Use /status to check the job, or /help to see available commands.'
    try:
        await update.effective_message.reply_text(text)
    except TelegramError:
        logger.debug('Could not deliver the error message')


async def post_init(application):
    if not shutil.which('ffmpeg') or not shutil.which('ffprobe'):
        raise RuntimeError('Install FFmpeg and ffprobe before starting the bot.')
    await db.connect()
    await start_portal(application)
    private = ('start', 'menu', 'utilities', 'help', 'status', 'cancel', 'settings', 'compress',
               'trim', 'merge', 'encode', 'resize', 'metadata', 'share', 'sharebatch', 'search', 'clouds')
    groups = ('grouphelp', 'groupinfo', 'search', 'share', 'filter', 'filters', 'index',
              'forcesub', 'ban', 'mute', 'unmute', 'pin', 'purge', 'id')
    for scope, keys in ((BotCommandScopeAllPrivateChats(), private), (BotCommandScopeAllGroupChats(), groups)):
        await application.bot.set_my_commands([BotCommand(key, COMMANDS[key][1]) for key in keys], scope=scope)
    logger.info('Video Studio started')


async def post_shutdown(application):
    await stop_portal(application)
    await db.close()


def build_application():
    builder = (Application.builder().application_class(VideoApplication).token(Config.BOT_TOKEN)
               .concurrent_updates(False).connection_pool_size(16)
               .read_timeout(120).write_timeout(120).post_init(post_init).post_shutdown(post_shutdown))
    if Config.LOCAL_BOT_API:
        builder = builder.base_url(Config.BOT_API_URL).base_file_url(Config.BOT_FILE_URL).local_mode(True)
    application = builder.build()
    application.add_handler(TypeHandler(Update, private_chat_only), group=-1)
    for command, (handler, _) in COMMANDS.items():
        application.add_handler(CommandHandler(command, handler))
    application.add_handler(CallbackQueryHandler(feature_callback, pattern=r'^(lib:|captcha:|subscription:|hub:)'))
    application.add_handler(CallbackQueryHandler(h.button_handler))
    application.add_handler(InlineQueryHandler(inline_handler))
    application.add_handler(ChatJoinRequestHandler(join_request_handler))
    application.add_handler(MessageHandler(filters.COMMAND, unknown_command))
    application.add_handler(MessageHandler(filters.VIDEO | filters.PHOTO | filters.AUDIO | filters.Document.ALL,
                                           h.media_handler))
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, h.text_handler))
    application.add_error_handler(error_handler)
    return application


def main():
    if not Config.BOT_TOKEN or Config.BOT_TOKEN == 'your_bot_token_here':
        raise SystemExit('Set BOT_TOKEN in .env before starting the bot.')
    build_application().run_polling(
        allowed_updates=['message', 'callback_query', 'inline_query', 'chat_join_request', 'channel_post'])


if __name__ == '__main__':
    main()
