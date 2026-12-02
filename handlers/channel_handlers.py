"""Opt-in indexing and forwarding of new posts from configured channels."""
import logging
from telegram.error import TelegramError
from config import Config
from handlers.library_handlers import index_message

logger = logging.getLogger(__name__)


async def channel_post_handler(update, context):
    post = update.channel_post
    source = post.chat_id
    if post.has_protected_content:
        return
    if source in Config.PUBLIC_CATALOG_CHANNELS and (post.document or post.video or post.audio or post.photo):
        try:
            await index_message(post, 'public', 0)
        except ValueError:
            logger.info('Skipped an unsupported catalog post')
    destination = Config.CHANNEL_FORWARD_ROUTES.get(source)
    # Forwarding preserves Telegram attribution and message-level restrictions.
    if destination and destination != source and not post.forward_origin:
        try:
            await context.bot.forward_message(destination, source, post.message_id)
        except TelegramError:
            logger.warning('Configured channel forwarding failed. Check the bot’s posting permissions.')
