"""Small Telegram utilities without external scraping or user sessions."""
import ast
import math
import operator
import re
from urllib.parse import urlsplit
from telegram import InlineKeyboardButton, InlineKeyboardMarkup
from telegram.error import TelegramError
from config import Config
from handlers.access import group_member
from utils.download_utils import resolve_url


def calculate(text):
    if len(text) > 200:
        raise ValueError('Expression is too long.')
    tree = ast.parse(text, mode='eval')
    if len(list(ast.walk(tree))) > 50:
        raise ValueError('Expression is too complex.')
    operations = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
                  ast.Div: operator.truediv, ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod,
                  ast.Pow: operator.pow}
    def evaluate(node):
        if isinstance(node, ast.Constant) and type(node.value) in (int, float):
            value = node.value
        elif isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)):
            value = evaluate(node.operand) * (-1 if isinstance(node.op, ast.USub) else 1)
        elif isinstance(node, ast.BinOp) and type(node.op) in operations:
            left, right = evaluate(node.left), evaluate(node.right)
            if isinstance(node.op, ast.Pow) and abs(right) > 10:
                raise ValueError('Exponent must be between -10 and 10.')
            value = operations[type(node.op)](left, right)
        else:
            raise ValueError('Use numbers and +, -, *, /, //, %, ** with parentheses.')
        if isinstance(value, complex) or not math.isfinite(value) or abs(value) > 10 ** 15:
            raise ValueError('Result is outside the supported range.')
        return value
    return evaluate(tree.body)


async def calculator_handler(update, context):
    try:
        result = calculate(' '.join(context.args))
    except (ValueError, SyntaxError, ZeroDivisionError, OverflowError) as error:
        await update.effective_message.reply_text('Use /calc (12 + 8) * 3. ' + (str(error) if isinstance(error, ValueError) else 'Invalid arithmetic expression.'))
        return
    await update.effective_message.reply_text('🧮 ' + str(result))


async def id_handler(update, context):
    lines = [f'Your ID: {update.effective_user.id}', f'Chat ID: {update.effective_chat.id}']
    reply = update.effective_message.reply_to_message
    if reply:
        if reply.from_user:
            lines.append(f'Replied user ID: {reply.from_user.id}')
        lines.append(f'Message ID: {reply.message_id}')
        for key in ('video', 'document', 'audio', 'sticker'):
            media = getattr(reply, key, None)
            if media:
                lines.append('File ID: ' + media.file_id)
                break
    await update.effective_message.reply_text('\n'.join(lines))


async def style_handler(update, context):
    message = update.effective_message
    parts = message.text.split(maxsplit=2)
    if len(parts) != 3 or parts[1] not in ('mono', 'wide') or len(parts[2]) > 1000:
        await message.reply_text('Use /style mono Hello or /style wide Hello. Limit 1000 characters.')
        return
    if parts[1] == 'wide':
        alphabet = {number: number + 0xFEE0 for number in range(33, 127)}
        alphabet[32] = 0x3000
    else:
        alphabet = {ord(start) + offset: target + offset
                    for start, target, count in [('A', 0x1D670, 26), ('a', 0x1D68A, 26), ('0', 0x1D7F6, 10)]
                    for offset in range(count)}
    await message.reply_text(parts[2].translate(alphabet))


async def donate_handler(update, context):
    try:
        link = urlsplit(Config.DONATION_URL)
        enabled = link.scheme == 'https' and link.hostname and not (link.username or link.password)
    except ValueError:
        enabled = False
    if not enabled:
        await update.effective_message.reply_text('The bot operator has not set up a donation link.')
        return
    await update.effective_message.reply_text('Open the bot operator’s donation page.',
        reply_markup=InlineKeyboardMarkup([[InlineKeyboardButton('Donation page', url=Config.DONATION_URL)]]))


async def bypass_handler(update, context):
    if len(context.args) != 1:
        await update.effective_message.reply_text('Usage: /bypass <HTTP/HTTPS URL>\nResolves ordinary redirects; login, CAPTCHA, paywalls and DRM are not bypassed.')
        return
    try:
        final, hops = await resolve_url(context.args[0])
        await update.effective_message.reply_text(f'🔗 Resolved {hops} redirect(s):\n{final}')
    except (ValueError, TelegramError) as error:
        await update.effective_message.reply_text(str(error))
    except Exception:
        await update.effective_message.reply_text('The URL could not be resolved. Check that it is a public HTTP/HTTPS link.')


def telegram_source(url):
    parsed = urlsplit(url)
    parts = parsed.path.strip('/').split('/')
    if parsed.scheme != 'https' or parsed.netloc.lower() not in ('t.me', 'www.t.me'):
        raise ValueError('Use a Telegram message URL: https://t.me/channel/123 or https://t.me/c/123/456.')
    if len(parts) == 3 and parts[0] == 'c' and parts[1].isdigit() and parts[2].isdigit():
        return int('-100' + parts[1]), int(parts[2])
    if len(parts) == 2 and re.fullmatch(r'[A-Za-z][A-Za-z0-9_]{3,31}', parts[0]) and parts[1].isdigit():
        return '@' + parts[0], int(parts[1])
    raise ValueError('Unsupported Telegram message URL.')


async def save_content_handler(update, context):
    if len(context.args) != 1:
        await update.effective_message.reply_text('Usage: /savecontent <Telegram message URL>\nBoth you and the bot must belong to the source chat. Protected content cannot be saved.')
        return
    try:
        chat_id, message_id = telegram_source(context.args[0])
        if not await group_member(context.bot, chat_id, update.effective_user.id):
            raise ValueError('Membership cannot be verified. You and the bot must have access to the source chat; the bot may need admin rights to verify members.')
        if not await group_member(context.bot, chat_id, context.bot.id):
            raise ValueError('Add the bot to the source chat before requesting that message.')
        chat = await context.bot.get_chat(chat_id)
        if chat.has_protected_content:
            raise ValueError('The source chat protects its content. Telegram does not allow this bot to forward it.')
        # Forward rather than rebuilding media: Telegram enforces message-level protection too.
        await context.bot.forward_message(update.effective_chat.id, chat_id, message_id)
    except ValueError as error:
        await update.effective_message.reply_text(str(error))
    except TelegramError:
        await update.effective_message.reply_text('Telegram could not forward that message. It may be protected, unavailable, or outside the bot’s access.')
