"""Membership checks shared by commands, callbacks and private downloads."""
import logging
from telegram import InlineKeyboardButton, InlineKeyboardMarkup
from telegram.error import TelegramError
from config import Config
from database import db

logger = logging.getLogger(__name__)


def is_member(member):
    return member.status in ('member', 'administrator', 'creator', 'owner') or (
        member.status == 'restricted' and bool(member.is_member))


async def group_member(bot, chat_id, user_id):
    try:
        return is_member(await bot.get_chat_member(chat_id, user_id))
    except TelegramError:
        return False


async def require_admin(update, context, permission=None):
    if update.effective_chat.type not in ('group', 'supergroup'):
        await update.effective_message.reply_text('Use this command inside a group.')
        return False
    # Anonymous administrator messages do not identify the real actor.
    if getattr(update.effective_message, 'sender_chat', None):
        await update.effective_message.reply_text('Send this command using your personal admin account.')
        return False
    try:
        member = await context.bot.get_chat_member(update.effective_chat.id, update.effective_user.id)
    except TelegramError:
        await update.effective_message.reply_text(
            'Unable to check your group permissions. Make sure the bot is an administrator here.')
        return False
    if member.status not in ('administrator', 'creator', 'owner'):
        await update.effective_message.reply_text('Only this group’s administrators can use that command.')
        return False
    if permission and member.status == 'administrator' and not getattr(member, permission, False):
        await update.effective_message.reply_text('Your administrator role does not include the permission required for that action.')
        return False
    return True


async def check_subscription(update, context, show=True):
    if not Config.FORCE_SUB_CHANNELS or update.effective_user.id in Config.ADMIN_IDS:
        return True
    missing = []
    unavailable = False
    for i, channel in enumerate(Config.FORCE_SUB_CHANNELS):
        chat_id = int(channel) if channel.lstrip('-').isdigit() else channel
        try:
            member = await context.bot.get_chat_member(chat_id, update.effective_user.id)
            if is_member(member):
                continue
        except TelegramError:
            unavailable = True
            logger.warning('Cannot verify required channel membership; check bot admin permissions')
        link = Config.FORCE_SUB_LINKS[i] if i < len(Config.FORCE_SUB_LINKS) else (
            'https://t.me/' + channel.lstrip('@') if channel.startswith('@') else None)
        missing.append((channel, link))
    if not missing:
        return True
    if show and update.effective_message:
        rows = [[InlineKeyboardButton('Join ' + name, url=link)] for name, link in missing
                if link and link.startswith('https://t.me/')]
        rows.append([InlineKeyboardButton('✅ Check membership', callback_data='subscription:check')])
        text = 'Join the required channel(s), then tap Check membership to continue.'
        if unavailable:
            text += '\nMembership verification is unavailable for a channel. The administrator must check the bot’s channel permissions.'
        await update.effective_message.reply_text(text, reply_markup=InlineKeyboardMarkup(rows))
    return False


async def check_group_subscription(update, context, group_id, *, show=True):
    """Gate group catalog access without changing a member's chat permissions."""
    required = (await db.get_group(group_id)).get('required_channel')
    if not required:
        return True
    try:
        member = await context.bot.get_chat_member(required['id'], update.effective_user.id)
    except TelegramError:
        if show:
            await update.effective_message.reply_text(
                'The bot could not verify the group’s required channel. Ask a group admin to check its permissions.')
        return False
    if is_member(member):
        return True
    if show:
        buttons = InlineKeyboardMarkup([[InlineKeyboardButton('Join required channel', url=required['url'])]])
        await update.effective_message.reply_text(
            'Join the required channel, then retry the search or open the file link again.', reply_markup=buttons)
    return False
