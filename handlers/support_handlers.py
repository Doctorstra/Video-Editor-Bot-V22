"""Explicit support submissions and replies from an operator inbox."""
import re
import time
from telegram.error import TelegramError
from config import Config
from database import db
from utils.security import digest, ticket


async def support_handler(update, context):
    message = update.effective_message
    if not Config.SUPPORT_CHAT_ID:
        await message.reply_text('The bot operator has not set up a support inbox.')
        return
    text = ' '.join(context.args)
    source = message.reply_to_message
    if not text and source is None:
        await message.reply_text('Send /support <message> or reply to a file with /support. '
                                 'Your submission goes to the bot operator’s support inbox.')
        return
    if not text and source.has_protected_content:
        await message.reply_text('Telegram protects this message. Send a separate description with /support.')
        return
    now = time.monotonic()
    previous = context.user_data.get('support_sent')
    if previous is not None and now - previous < 30:
        await message.reply_text('Wait 30 seconds between support submissions.')
        return
    token = await ticket('support', update.effective_user.id, minutes=7 * 24 * 60)
    label = f'Support ticket {token}\nReply with /supportreply {token} <message>'
    try:
        if text:
            # Telegram messages are limited to 4096 characters.
            await context.bot.send_message(Config.SUPPORT_CHAT_ID, label + '\n\n' + text[:3500])
        else:
            copied = await context.bot.copy_message(Config.SUPPORT_CHAT_ID, message.chat_id, source.message_id)
            from telegram import ReplyParameters
            await context.bot.send_message(Config.SUPPORT_CHAT_ID, label,
                reply_parameters=ReplyParameters(message_id=copied.message_id))
    except TelegramError:
        await message.reply_text('The support inbox could not receive this submission. Try again later.')
        return
    context.user_data['support_sent'] = now
    await message.reply_text(f'Sent to support. Keep this reference: {token}.')


async def support_reply_handler(update, context):
    message = update.effective_message
    if (not Config.SUPPORT_CHAT_ID or update.effective_chat.id != Config.SUPPORT_CHAT_ID
            or update.effective_user.id not in Config.ADMIN_IDS or message.sender_chat):
        await message.reply_text('Support replies are limited to bot admins in the configured support inbox.')
        return
    args = context.args
    if len(args) < 2 or not re.fullmatch(r'[A-Za-z0-9_-]{32}', args[0]):
        await message.reply_text('Use /supportreply <ticket> <message>.')
        return
    record = await db.get_ticket(digest(args[0]), 'support')
    if not record:
        await message.reply_text('This support ticket has expired or could not be found.')
        return
    try:
        await context.bot.send_message(record['user_id'], 'Reply from support\n\n' + ' '.join(args[1:])[:3900])
    except TelegramError:
        await message.reply_text('Telegram could not deliver this reply.')
        return
    await message.reply_text('Reply delivered.')


async def notifications_handler(update, context):
    args = context.args
    message = update.effective_message
    user_id = update.effective_user.id
    if not args:
        user = await db.get_user(user_id) or {}
        status = 'off' if user.get('broadcast_opt_out') else 'on'
        await message.reply_text(f'Broadcast notifications are {status}. Use /notifications on or /notifications off.')
        return
    if args not in (['on'], ['off']):
        await message.reply_text('Use /notifications on or /notifications off.')
        return
    await db.set_broadcast_opt_out(user_id, args == ['off'])
    await message.reply_text(f'Broadcast notifications are now {args[0]}.')
