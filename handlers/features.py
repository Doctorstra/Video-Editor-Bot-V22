"""Utility command registry and access-aware routing for private chats and groups."""
from telegram import InlineKeyboardButton, InlineKeyboardMarkup
from telegram.ext import ApplicationHandlerStop
from database import db
from handlers.access import check_subscription
from handlers.library_handlers import (share_handler, share_batch_handler, unshare_handler, save_handler, index_handler,
    forget_handler, search_handler, search_page, inline_handler)
from handlers.group_handlers import (group_help_handler, group_settings_handler, filter_handler,
    filters_handler, stopfilter_handler, moderation_handler, group_info_handler, invite_handler,
    group_message_handler, captcha_callback, join_request_handler, group_subscription_handler)
from handlers.cloud_handlers import (connect_handler, clouds_handler, disconnect_handler, transfer_handler)
from handlers.utility_handlers import (calculator_handler, id_handler, bypass_handler, save_content_handler,
                                       style_handler, donate_handler)
from handlers.web_link_handlers import file_link_handler, shorten_handler, unlink_handler
from handlers.channel_handlers import channel_post_handler
from handlers.support_handlers import support_handler, support_reply_handler, notifications_handler
from handlers.caption_handlers import caption_handler
from handlers.discovery_handlers import youtube_handler, movie_handler

UTILITY_COMMANDS = {
    'share': (share_handler, 'Reply to a file to create an expiring share'),
    'sharebatch': (share_batch_handler, 'Share a batch of files with one expiring link'),
    'filelink': (file_link_handler, 'Reply to a file for an expiring public web link'),
    'shorten': (shorten_handler, 'Admin: create a short HTTPS link'),
    'unlink': (unlink_handler, 'Revoke a web link you created'),
    'support': (support_handler, 'Send a message or replied file to support'),
    'supportreply': (support_reply_handler, 'Admin: reply to a support ticket'),
    'notifications': (notifications_handler, 'Manage broadcast notifications'),
    'caption': (caption_handler, 'Set a personal caption for video tools'),
    'youtube': (youtube_handler, 'Search for videos on YouTube'),
    'ytplaylist': (youtube_handler, 'List the first ten items in a YouTube playlist'),
    'movie': (movie_handler, 'Look up movie titles on TMDB'),
    'unshare': (unshare_handler, 'Revoke a share you created'),
    'save': (save_handler, 'Save a file to your personal library'),
    'search': (search_handler, 'Search accessible indexed files'),
    'index': (index_handler, 'Admin: index a file for a group or public catalog'),
    'forget': (forget_handler, 'Remove a file from an index you manage'),
    'connect': (connect_handler, 'Connect your own Google Drive or MEGA'),
    'clouds': (clouds_handler, 'Your personal cloud accounts and transfer help'),
    'disconnect': (disconnect_handler, 'Remove your stored cloud connection'),
    'upload': (transfer_handler, 'Upload a replied Telegram file to your cloud'),
    'mirror': (transfer_handler, 'Download a direct URL to your cloud account'),
    'leech': (transfer_handler, 'Send a direct URL or your cloud file to Telegram'),
    'cloudfiles': (transfer_handler, 'List files in your app cloud folder'),
    'bypass': (bypass_handler, 'Resolve ordinary public HTTP redirects'),
    'savecontent': (save_content_handler, 'Forward an accessible unprotected message'),
    'calc': (calculator_handler, 'Calculate an arithmetic expression'),
    'id': (id_handler, 'Show Telegram user, chat and replied file IDs'),
    'style': (style_handler, 'Style Latin letters with monospace or full-width Unicode'),
    'donate': (donate_handler, 'Open the operator’s configured donation page'),
    'grouphelp': (group_help_handler, 'Group setup and moderation guide'),
    'groupinfo': (group_info_handler, 'Show group ID and member count'),
    'invite': (invite_handler, 'Admin: create a 24-hour group invite'),
    'forcesub': (group_subscription_handler, 'Admin: require a channel for group file search'),
    'filter': (filter_handler, 'Admin: save an exact-text reply'),
    'filters': (filters_handler, 'Admin: list custom reply keywords'),
    'stopfilter': (stopfilter_handler, 'Admin: remove a custom reply'),
}
for command in ('autofilter', 'indexfiles', 'autoapprove', 'captcha', 'antiflood', 'welcome'):
    UTILITY_COMMANDS[command] = (group_settings_handler, 'Admin: configure ' + command)
for command in ('ban', 'unban', 'kick', 'mute', 'unmute', 'pin', 'unpin', 'purge', 'lock', 'unlock'):
    UTILITY_COMMANDS[command] = (moderation_handler, 'Admin: ' + command + ' in this group')

GROUP_COMMANDS = set(UTILITY_COMMANDS) - {
    'save', 'sharebatch', 'filelink', 'shorten', 'unlink', 'connect', 'clouds', 'disconnect', 'upload', 'mirror',
    'leech', 'cloudfiles', 'bypass', 'savecontent', 'caption', 'support', 'notifications',
    'youtube', 'ytplaylist', 'movie', 'donate'}


async def utilities_handler(update, context):
    username = (await context.bot.get_me()).username
    await update.effective_message.reply_text(
        '🧰 Telegram Utility Hub\n\n'
        '🔗 /share · /sharebatch — expiring links for files or albums\n'
        '🌐 /filelink — public download and playback (if enabled)\n'
        '🗂 /save · /search — personal library\n'
        '👥 /grouphelp — moderation, filters, indexing and join controls\n'
        '☁️ /clouds · /connect drive|mega — your own cloud accounts\n'
        '↗️ /upload · /mirror · /leech — file transfers\n'
        '🌐 /bypass — resolve ordinary redirects\n'
        '📥 /savecontent — accessible unprotected Telegram messages\n'
        '🔎 /youtube · /ytplaylist · /movie — discovery (if configured)\n'
        '💬 /support · /notifications — support and broadcast preferences\n'
        '🧮 /calc · /id · /style · /donate — handy utilities\n\n'
        'Inline search: enable inline mode with BotFather, then type @' + username + ' keywords in a chat. '
        'Inline results use only the public catalog.',
        reply_markup=InlineKeyboardMarkup([
            [InlineKeyboardButton('🔗 Share files', callback_data='hub:sharebatch'),
             InlineKeyboardButton('☁️ My cloud accounts', callback_data='hub:clouds')],
            [InlineKeyboardButton('➕ Add to a group', url=f'https://t.me/{username}?startgroup=true')],
            [InlineKeyboardButton('👥 Group guide', callback_data='hub:groups')],
            [InlineKeyboardButton('🎬 Video tools', callback_data='menu')]]))


UTILITY_COMMANDS['utilities'] = (utilities_handler, 'File sharing, groups, cloud transfers and more')


async def access_guard(update, context):
    if getattr(update, 'channel_post', None):
        await channel_post_handler(update, context)
        raise ApplicationHandlerStop
    if getattr(update, 'inline_query', None) or getattr(update, 'chat_join_request', None):
        return
    if not update.effective_chat or not update.effective_user:
        raise ApplicationHandlerStop
    chat = update.effective_chat
    message = update.effective_message
    if update.callback_query and (message is None or not getattr(message, 'is_accessible', True)):
        await update.callback_query.answer('This button has expired. Open /menu in the chat.', show_alert=True)
        raise ApplicationHandlerStop
    if chat.type in ('group', 'supergroup'):
        if update.callback_query:
            if (update.callback_query.data or '').startswith(('captcha:', 'lib:')):
                return
            await update.callback_query.answer('Open a private chat with the bot for this tool.', show_alert=True)
            raise ApplicationHandlerStop
        text = message.text or ''
        if text.startswith('/'):
            raw_command = text.split()[0][1:]
            command, _, target_bot = raw_command.partition('@')
            if target_bot and target_bot.lower() != context.bot.username.lower():
                raise ApplicationHandlerStop
            if command in ('start', 'help', 'grouphelp'):
                await group_help_handler(update, context)
                raise ApplicationHandlerStop
            if command in GROUP_COMMANDS:
                return
            await message.reply_text('Use this tool in a private chat with me. Group tools: /grouphelp')
        else:
            await group_message_handler(update, context)
        raise ApplicationHandlerStop
    if chat.type != 'private':
        raise ApplicationHandlerStop
    callback = (update.callback_query.data or '') if update.callback_query else ''
    words = (message.text or '').split() if message else []
    command = words[0].split('@')[0] if words else ''
    if (command in ('/help', '/id', '/cancel', '/status', '/disconnect', '/unlink', '/unshare', '/notifications')
            or callback in ('subscription:check', 'status') or callback.startswith('flow:cancel:')):
        return
    if not await check_subscription(update, context):
        if command == '/start':
            parts = message.text.split(maxsplit=1)
            if len(parts) == 2 and len(parts[1]) <= 64:
                context.user_data['deferred_start'] = parts[1]
        if update.callback_query:
            await update.callback_query.answer()
        raise ApplicationHandlerStop


async def feature_callback(update, context):
    query = update.callback_query
    data = query.data or ''
    if data.startswith('captcha:'):
        await captcha_callback(update, context)
        return
    await query.answer()
    if data == 'subscription:check':
        if await check_subscription(update, context):
            from handlers.basic_handlers import start_handler
            await query.message.reply_text('✅ Channel membership verified.')
            context.args = []
            await start_handler(update, context)
    elif data.startswith('lib:'):
        parts = data.split(':')
        if len(parts) == 3 and parts[2].isdigit():
            await search_page(update, context, parts[1], int(parts[2]))
    elif data == 'hub:clouds':
        await clouds_handler(update, context)
    elif data in ('hub:connect:drive', 'hub:connect:mega', 'hub:list:drive', 'hub:list:mega'):
        _, action, provider = data.split(':')
        context.args = [provider]
        if action == 'connect':
            await connect_handler(update, context)
        else:
            await transfer_handler(update, context, command='cloudfiles')
    elif data == 'hub:sharebatch':
        context.args = []
        await share_batch_handler(update, context)
    elif data == 'hub:groups':
        await group_help_handler(update, context)
    elif data == 'hub:utilities':
        await utilities_handler(update, context)
