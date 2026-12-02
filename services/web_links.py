"""Revocable, expiring file and redirect links on the configured HTTPS origin."""
import asyncio
from pathlib import Path
import re
import tempfile
from urllib.parse import quote
from aiohttp import web
from telegram.error import TelegramError

from config import Config
from database import db
from handlers.workflows import download_media
from utils.security import digest

BOT = web.AppKey('telegram_bot', object)
SLOTS = web.AppKey('web_transfer_slots', asyncio.Semaphore)
TOKEN = re.compile(r'[A-Za-z0-9_-]{32}')
SAFE_INLINE = {'.mp4': 'video/mp4', '.webm': 'video/webm', '.mp3': 'audio/mpeg',
               '.wav': 'audio/wav', '.ogg': 'audio/ogg', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg',
               '.png': 'image/png', '.webp': 'image/webp'}
PRIVATE_HEADERS = {'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff',
                   'Referrer-Policy': 'no-referrer', 'X-Robots-Tag': 'noindex, nofollow',
                   'Content-Security-Policy': "default-src 'none'; sandbox"}


def enabled():
    return Config.ENABLE_WEB_LINKS and Config.PUBLIC_BASE_URL.startswith('https://')


async def live_link(request, kind):
    token = request.match_info['token']
    if not enabled() or not TOKEN.fullmatch(token):
        raise web.HTTPNotFound(headers=PRIVATE_HEADERS)
    link = await db.get_ticket(digest(token), kind)
    if not link:
        raise web.HTTPNotFound(headers=PRIVATE_HEADERS)
    return link


async def redirect(request):
    record = await live_link(request, 'short_url')
    raise web.HTTPFound(record['url'], headers=PRIVATE_HEADERS)


def byte_span(value, length):
    if not value:
        return 0, length
    match = re.fullmatch(r'bytes=([0-9]{0,20})-([0-9]{0,20})', value)
    if not match or not any(match.groups()) or length <= 0:
        raise ValueError('Invalid byte range')
    start, end = match.groups()
    if not start:
        left, right = max(0, length - int(end)), length
    else:
        left, right = int(start), min(length, int(end) + 1) if end else length
    if left >= right:
        raise ValueError('Unsatisfiable byte range')
    return left, right


async def serve_file(request):
    # Public HTTP has no Telegram identity with which to verify subscription.
    if Config.FORCE_SUB_CHANNELS:
        raise web.HTTPNotFound(headers=PRIVATE_HEADERS)
    record = await live_link(request, 'web_file')
    slots = request.app[SLOTS]
    if slots.locked():
        raise web.HTTPServiceUnavailable(headers={**PRIVATE_HEADERS, 'Retry-After': '10'})
    async with slots:
        with tempfile.TemporaryDirectory(prefix='weblink-', dir=Config.DOWNLOAD_PATH) as directory:
            path = Path(directory) / 'payload'
            try:
                async with asyncio.timeout(min(Config.JOB_TIMEOUT, 180)):
                    await download_media(request.app[BOT], record['media'], path)
            except (TelegramError, OSError, ValueError, TimeoutError):
                raise web.HTTPBadGateway(headers=PRIVATE_HEADERS) from None
            return await send_file(request, record['media']['name'], path)


async def send_file(request, name, path):
    length = path.stat().st_size
    range_header = request.headers.get('Range') if 'If-Range' not in request.headers else None
    try:
        left, right = byte_span(range_header, length)
    except ValueError:
        raise web.HTTPRequestRangeNotSatisfiable(
            headers={**PRIVATE_HEADERS, 'Content-Range': f'bytes */{length}'}) from None
    mime = SAFE_INLINE.get(Path(name).suffix.lower()) if request.match_info['mode'] == 'watch' else None
    disposition = 'inline' if mime else 'attachment'
    headers = {**PRIVATE_HEADERS, 'Accept-Ranges': 'bytes', 'Content-Length': str(right - left),
               'Content-Type': mime or 'application/octet-stream',
               'Content-Disposition': f"{disposition}; filename*=UTF-8''{quote(name, safe='')}"}
    if range_header:
        headers['Content-Range'] = f'bytes {left}-{right - 1}/{length}'
    if request.method == 'HEAD':
        return web.Response(status=206 if range_header else 200, headers=headers)
    response = web.StreamResponse(status=206 if range_header else 200, headers=headers)
    await response.prepare(request)
    try:
        async with asyncio.timeout(min(Config.JOB_TIMEOUT, 180)):
            with path.open('rb') as source:
                source.seek(left)
                remaining = right - left
                while remaining:
                    chunk = await asyncio.to_thread(source.read, min(remaining, 65536))
                    if not chunk:
                        response.force_close()
                        break
                    await response.write(chunk)
                    remaining -= len(chunk)
            await response.write_eof()
    except (ConnectionError, TimeoutError):
        response.force_close()
    return response


def add_routes(app, bot):
    app[BOT] = bot
    app[SLOTS] = asyncio.Semaphore(Config.WEB_LINK_TRANSFERS)
    app.add_routes([web.get('/s/{token}', redirect),
                    web.get(r'/{mode:download|watch}/{token}', serve_file)])
