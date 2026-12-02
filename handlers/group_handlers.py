"""Group administration, opt-in autofilter/indexing and join controls."""
from collections import deque
from datetime import datetime, timedelta, timezone
import logging
import re
import secrets
import time
from telegram import ChatPermissions, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.error import TelegramError
from database import db
from handlers.access import require_admin
from handlers.library_handlers import deliver, file_record, index_message, search_handler
from utils.security import ticket, digest

logger = logging.getLogger(__name__)

GROUP_HELP = '''👥 Group tools
Give the bot the matching admin rights for moderation and join requests.

Reply to a member’s message:
/ban · /unban · /kick · /mute [minutes] · /unmute
/pin · /unpin · /purge (up to 100 messages)
Use /unban <user ID> if the original message is gone.

Group administrators:
/lock · /unlock
/welcome <text with {name} and {group}> | off
/autofilter on|off — search indexed files on text messages
/indexfiles on|off — index new group media automatically
/forcesub @channel or /forcesub off — require membership for group file search
/filter keyword | response — exact-text reply (or reply to a file with /filter keyword)
/filters · /stopfilter keyword
/antiflood <messages per 10 seconds, 0 to disable>
/captcha on|off — short join verification
/autoapprove on|off — approve join requests
/groupinfo · /invite
/index (reply to file) · /forget <file ID>

Everyone: /search <keywords> · /id · /calc <expression>
Files stay scoped to this group. Video editing and personal cloud transfers use private chat.'''


async def group_help_handler(update, context):
    await update.effective_message.reply_text(GROUP_HELP)


async def group_subscription_handler(update, context):
    if not await require_admin(update, context, 'can_restrict_members'):
        return
    message = update.effective_message
    chat_id = update.effective_chat.id
    args = context.args
    if args == ['off']:
        await db.set_group(chat_id, 'required_channel', None)
        await message.reply_text('Group file search no longer requires channel membership.')
        return
    if not args:
        required = (await db.get_group(chat_id)).get('required_channel')
        status = f'Current required channel: {required["title"]}.' if required else 'No channel required.'
        await message.reply_text(status + '\nUse /forcesub @channel or /forcesub -100… https://t.me/+invite. '
                                 'Make the bot a channel admin first. Disable with /forcesub off.')
        return
    public = re.fullmatch(r'@[a-zA-Z0-9_]{4,32}', args[0])
    private = re.fullmatch(r'-100[0-9]{1,16}', args[0])
    if public and len(args) == 1:
        source, invite = args[0], f'https://t.me/{args[0][1:]}'
    elif private and len(args) == 2 and re.fullmatch(r'https://t\.me/(?:\+|joinchat/)[A-Za-z0-9_-]+', args[1]):
        source, invite = int(args[0]), args[1]
    else:
        await message.reply_text('Use /forcesub @channel or /forcesub -100… https://t.me/+invite.')
        return
    try:
        channel = await context.bot.get_chat(source)
        if channel.type != 'channel':
            await message.reply_text('Choose a Telegram channel.')
            return
        bot_member = await context.bot.get_chat_member(channel.id, context.bot.id)
    except TelegramError:
        await message.reply_text('Add the bot as a channel admin, then retry.')
        return
    if bot_member.status not in ('administrator', 'creator'):
        await message.reply_text('Add the bot as a channel admin, then retry.')
        return
    await db.set_group(chat_id, 'required_channel', {'id': channel.id, 'url': invite, 'title': channel.title})
    await message.reply_text(f'Group file search now requires membership in {channel.title}.')


async def group_settings_handler(update, context):
    command = update.effective_message.text.split()[0].split('@')[0][1:]
    permission = 'can_invite_users' if command == 'autoapprove' else (
        'can_restrict_members' if command in ('captcha', 'antiflood') else None)
    if not await require_admin(update, context, permission):
        return
    key = {'autofilter': 'autofilter', 'indexfiles': 'index_files', 'autoapprove': 'autoapprove',
           'captcha': 'captcha', 'antiflood': 'antiflood', 'welcome': 'welcome'}[command]
    text = ' '.join(context.args)
    try:
        if key == 'welcome':
            if not text or len(text) > 500:
                raise ValueError('Use /welcome <text up to 500 characters> or /welcome off.')
            value = '' if text.lower() == 'off' else text
        elif key == 'antiflood':
            value = int(text)
            if value != 0 and not 3 <= value <= 30:
                raise ValueError('Use /antiflood 0 to disable, or a value from 3 to 30.')
        else:
            if text.lower() not in ('on', 'off'):
                raise ValueError(f'Usage: /{command} on|off')
            value = text.lower() == 'on'
            settings = await db.get_group(update.effective_chat.id)
            if value and ((key == 'captcha' and settings.get('autoapprove')) or
                          (key == 'autoapprove' and settings.get('captcha'))):
                raise ValueError('Disable the other join mode first: CAPTCHA and auto-approval cannot both be enabled.')
    except ValueError as error:
        await update.effective_message.reply_text(str(error) or 'Invalid value.')
        return
    await db.set_group(update.effective_chat.id, key, value)
    await update.effective_message.reply_text(f'✅ {command}: {value}')


async def filter_handler(update, context):
    if not await require_admin(update, context):
        return
    text = ' '.join(context.args)
    keyword, separator, response = text.partition('|')
    keyword, response = keyword.strip().casefold(), response.strip()
    message = update.effective_message
    if not 1 <= len(keyword) <= 64 or (separator and not 1 <= len(response) <= 1000):
        await message.reply_text('Use /filter keyword | response, or reply to a file with /filter keyword. '
                                 'Keywords can be 1–64 characters, text responses 1–1000.')
        return
    if not separator:
        if not message.reply_to_message:
            await message.reply_text('Reply to a file or use /filter keyword | response.')
            return
        try:
            response = file_record(message.reply_to_message)
        except ValueError as error:
            await message.reply_text(str(error))
            return
    await db.set_rule(update.effective_chat.id, keyword, response)
    await update.effective_message.reply_text('✅ Exact-text filter saved.')


async def filters_handler(update, context):
    if not await require_admin(update, context):
        return
    rules = await db.list_rules(update.effective_chat.id)
    await update.effective_message.reply_text('Filters (first 50):\n' + ('\n'.join(rule['keyword'] for rule in rules) or 'None'))


async def stopfilter_handler(update, context):
    if not await require_admin(update, context):
        return
    removed = await db.delete_rule(update.effective_chat.id, ' '.join(context.args).strip().casefold())
    await update.effective_message.reply_text('✅ Filter removed.' if removed else 'No matching filter.')


async def target_member_id(update, context, *, allow_id=False):
    reply = update.effective_message.reply_to_message
    if allow_id and context.args:
        argument = context.args[0]
        if len(context.args) != 1 or not re.fullmatch(r'[0-9]{1,16}', argument) or not 0 < int(argument) < 2 ** 52:
            await update.effective_message.reply_text('Use /unban <numeric user ID> or reply to the member.')
            return None
        target_id = int(argument)
    else:
        target = reply.from_user if reply and not getattr(reply, 'sender_chat', None) else None
        if not target:
            hint = 'Reply to a regular member’s message.'
            if allow_id:
                hint += ' If it was deleted, use /unban <user ID>.'
            await update.effective_message.reply_text(hint)
            return None
        target_id = target.id
    if target_id in (context.bot.id, update.effective_user.id):
        await update.effective_message.reply_text('Choose a member other than yourself or this bot.')
        return None
    member = await context.bot.get_chat_member(update.effective_chat.id, target_id)
    if member.status in ('administrator', 'creator', 'owner'):
        await update.effective_message.reply_text('This action cannot target a group administrator.')
        return None
    return target_id


async def moderation_handler(update, context):
    command = update.effective_message.text.split()[0].split('@')[0][1:]
    permission = 'can_delete_messages' if command == 'purge' else (
        'can_pin_messages' if command in ('pin', 'unpin') else 'can_restrict_members')
    if not await require_admin(update, context, permission):
        return
    chat_id = update.effective_chat.id
    message = update.effective_message
    try:
        if command in ('pin', 'unpin', 'purge'):
            reply = message.reply_to_message
            if not reply:
                await message.reply_text('Reply to the message to ' + command + '.')
                return
            if command == 'purge':
                count = message.message_id - reply.message_id + 1
                if not 1 <= count <= 100:
                    await message.reply_text('Reply to a message within the last 100 message IDs.')
                    return
                await context.bot.delete_messages(chat_id, list(range(reply.message_id, message.message_id + 1)))
            else:
                await getattr(context.bot, command + '_chat_message')(chat_id, reply.message_id)
            return
        if command == 'lock':
            settings = await db.get_group(chat_id)
            if settings.get('locked_permissions') is not None:
                await message.reply_text('This group is already locked by the bot. Use /unlock.')
                return
            chat = await context.bot.get_chat(chat_id)
            if chat.permissions is None:
                await message.reply_text('This chat does not expose editable default permissions.')
                return
            await db.set_group(chat_id, 'locked_permissions', chat.permissions.to_dict())
            try:
                await context.bot.set_chat_permissions(chat_id, ChatPermissions.no_permissions(), use_independent_chat_permissions=True)
            except TelegramError:
                await db.set_group(chat_id, 'locked_permissions', None)
                raise
        elif command == 'unlock':
            settings = await db.get_group(chat_id)
            permissions = settings.get('locked_permissions')
            if permissions is None:
                await message.reply_text('No saved permission state. Set group permissions in Telegram first.')
                return
            await context.bot.set_chat_permissions(chat_id, ChatPermissions.de_json(permissions, context.bot),
                                                   use_independent_chat_permissions=True)
            await db.set_group(chat_id, 'locked_permissions', None)
        else:
            target_id = await target_member_id(update, context, allow_id=command == 'unban')
            if target_id is None:
                return
            if command in ('ban', 'kick'):
                await context.bot.ban_chat_member(chat_id, target_id)
                if command == 'kick':
                    await context.bot.unban_chat_member(chat_id, target_id, only_if_banned=True)
            elif command == 'unban':
                await context.bot.unban_chat_member(chat_id, target_id, only_if_banned=True)
            elif command == 'mute':
                argument = context.args[0] if context.args else '60'
                if len(context.args) > 1 or not re.fullmatch(r'[0-9]{1,5}', argument) or not 1 <= int(argument) <= 10080:
                    raise ValueError('Mute duration must be 1–10080 minutes.')
                await context.bot.restrict_chat_member(chat_id, target_id, ChatPermissions.no_permissions(),
                    until_date=datetime.now(timezone.utc) + timedelta(minutes=int(argument)), use_independent_chat_permissions=True)
            elif command == 'unmute':
                chat = await context.bot.get_chat(chat_id)
                if chat.permissions is None:
                    raise ValueError('Unable to read the group’s default permissions.')
                await context.bot.restrict_chat_member(chat_id, target_id, chat.permissions, use_independent_chat_permissions=True)
        await message.reply_text('✅ ' + command.title() + ' complete.')
    except ValueError as error:
        await message.reply_text(str(error))
    except TelegramError:
        await message.reply_text('Telegram rejected the action. Check the bot’s admin rights and the target member’s status.')


async def group_info_handler(update, context):
    chat = update.effective_chat
    if chat.type not in ('group', 'supergroup'):
        await update.effective_message.reply_text('Run /groupinfo inside the group you want to inspect.')
        return
    count = await context.bot.get_chat_member_count(chat.id)
    await update.effective_message.reply_text(f'👥 {chat.title}\nChat ID: {chat.id}\nMembers: {count}')


async def invite_handler(update, context):
    if not await require_admin(update, context, 'can_invite_users'):
        return
    try:
        link = await context.bot.create_chat_invite_link(update.effective_chat.id,
            expire_date=datetime.now(timezone.utc) + timedelta(days=1), name='Utility bot · 24h')
    except TelegramError:
        await update.effective_message.reply_text('Give the bot permission to invite users, then run /invite again.')
        return
    await update.effective_message.reply_text('Invite valid for 24 hours:\n' + link.invite_link)


async def group_message_handler(update, context):
    message = update.effective_message
    settings = await db.get_group(update.effective_chat.id)
    if message.new_chat_members:
        await welcome_members(update, context, settings)
        return
    if not message.from_user or message.from_user.is_bot or message.sender_chat:
        return
    threshold = settings.get('antiflood', 0)
    if threshold:
        # Bound state to active senders in a short time window.
        now = time.monotonic()
        flood = context.chat_data.setdefault('flood', {})
        if len(flood) > 1000:
            for key in list(flood):
                if not flood[key] or now - flood[key][-1] > 10:
                    flood.pop(key, None)
        times = flood.setdefault(message.from_user.id, deque(maxlen=31))
        while times and now - times[0] > 10:
            times.popleft()
        times.append(now)
        if len(times) > threshold:
            member = await context.bot.get_chat_member(message.chat_id, message.from_user.id)
            if member.status not in ('administrator', 'creator', 'owner'):
                try:
                    await context.bot.delete_message(message.chat_id, message.message_id)
                    await context.bot.restrict_chat_member(message.chat_id, message.from_user.id,
                        ChatPermissions.no_permissions(), until_date=datetime.now(timezone.utc) + timedelta(minutes=5),
                        use_independent_chat_permissions=True)
                except TelegramError:
                    pass
                return
    if settings.get('index_files') and (message.video or message.document or message.audio or message.photo):
        try:
            await index_message(message, 'group', message.chat_id)
        except ValueError:
            pass
    if message.text and len(message.text) <= 1000:
        rule = await db.get_rule(message.chat_id, message.text.strip().casefold())
        if rule:
            response = rule['response']
            if isinstance(response, dict):
                try:
                    await deliver(context.bot, message.chat_id, response,
                                  message_thread_id=getattr(message, 'message_thread_id', None))
                except TelegramError:
                    logger.debug('Group filter media could not be delivered')
            else:
                await message.reply_text(response)
        elif settings.get('autofilter') and 2 <= len(message.text.strip()) <= 100:
            last = context.chat_data.get('last_autofilter', 0)
            if time.monotonic() - last >= 3:
                context.chat_data['last_autofilter'] = time.monotonic()
                await search_handler(update, context, message.text.strip(), quiet=True)


async def welcome_members(update, context, settings):
    chat = update.effective_chat
    for user in update.effective_message.new_chat_members:
        if user.is_bot:
            continue
        if settings.get('welcome'):
            text = settings['welcome'].replace('{name}', user.first_name).replace('{group}', chat.title or 'the group')
            await update.effective_message.reply_text(text[:1000])
        if settings.get('captcha'):
            left, right = secrets.randbelow(8) + 1, secrets.randbelow(8) + 1
            answer = left + right
            token = await ticket('captcha', user.id, minutes=5, chat_id=chat.id, answer=answer)
            await context.bot.restrict_chat_member(chat.id, user.id, ChatPermissions.no_permissions(),
                until_date=datetime.now(timezone.utc) + timedelta(minutes=5), use_independent_chat_permissions=True)
            options = sorted({answer, answer + 1, max(0, answer - 1)})
            await update.effective_message.reply_text(f'{user.first_name}, tap the answer: {left} + {right}. '
                'Verification expires in 5 minutes; Telegram’s timed restriction then expires automatically.',
                reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton(str(value), callback_data=f'captcha:{token}:{value}')
                                                    for value in options]]))


async def captcha_callback(update, context):
    query = update.callback_query
    parts = query.data.split(':')
    record = await db.get_ticket(digest(parts[1]), 'captcha') if len(parts) == 3 else None
    if (not record or record['user_id'] != update.effective_user.id or record['chat_id'] != update.effective_chat.id):
        await query.answer('This verification expired or belongs to another member.', show_alert=True)
        return
    if str(record['answer']) != parts[2]:
        await query.answer('Incorrect answer. Try again.', show_alert=True)
        return
    chat = await context.bot.get_chat(record['chat_id'])
    await context.bot.restrict_chat_member(chat.id, record['user_id'], chat.permissions,
                                           use_independent_chat_permissions=True)
    await db.consume_ticket(digest(parts[1]), 'captcha')
    await query.answer('Verified!')
    await query.message.edit_text('✅ Member verified.')


async def join_request_handler(update, context):
    request = update.chat_join_request
    settings = await db.get_group(request.chat.id)
    if settings.get('autoapprove'):
        await request.approve()
