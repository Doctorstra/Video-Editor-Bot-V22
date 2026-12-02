"""Search official video and movie catalogs, returning links to their providers."""
from html import unescape
from pathlib import Path
import re
import time
from urllib.parse import parse_qs, urlsplit

import aiohttp
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, LinkPreviewOptions
from config import Config

VIDEO_ID = re.compile(r'[A-Za-z0-9_-]{11}')
PLAYLIST_ID = re.compile(r'[A-Za-z0-9_-]{8,100}')
NO_PREVIEW = LinkPreviewOptions(is_disabled=True)


def playlist_id(value):
    if not PLAYLIST_ID.fullmatch(value):
        parsed = urlsplit(value)
        if parsed.scheme != 'https' or parsed.netloc not in ('www.youtube.com', 'youtube.com', 'm.youtube.com', 'youtu.be'):
            raise ValueError('Use a YouTube playlist URL or ID.')
        value = parse_qs(parsed.query).get('list', [''])[0]
    if not PLAYLIST_ID.fullmatch(value):
        raise ValueError('Use a YouTube link with a playlist ID.')
    return value


def provider_cooldown(context, provider):
    now = time.monotonic()
    key = provider + '_last_request'
    last = context.user_data.get(key)
    if last is not None and now - last < 5:
        return False
    context.user_data[key] = now
    return True


async def youtube_handler(update, context):
    message = update.effective_message
    if not Config.YOUTUBE_API_KEY:
        await message.reply_text('YouTube discovery needs a YouTube Data API key configured by the bot operator.')
        return
    text = ' '.join(context.args).strip()
    playlist = message.text.split()[0].split('@')[0] == '/ytplaylist'
    if not text or len(text) > 300:
        await message.reply_text('Use /youtube <keywords> or /ytplaylist <YouTube playlist URL or ID>.')
        return
    params = {'part': 'snippet', 'maxResults': 10 if playlist else 5, 'key': Config.YOUTUBE_API_KEY}
    if playlist:
        try:
            params['playlistId'] = playlist_id(text)
        except ValueError as error:
            await message.reply_text(str(error))
            return
    else:
        params.update(q=text, type='video', safeSearch='strict')
    if not provider_cooldown(context, 'youtube'):
        await message.reply_text('Wait a few seconds before another YouTube lookup.')
        return
    endpoint = 'playlistItems' if playlist else 'search'
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=8)) as session:
            async with session.get('https://www.googleapis.com/youtube/v3/' + endpoint, params=params,
                                   allow_redirects=False) as response:
                response.raise_for_status()
                result = await response.json()
    except (aiohttp.ClientError, TimeoutError, ValueError):
        # The request URL contains the API key. Keep the underlying error out of logs.
        await message.reply_text('YouTube lookup failed. The playlist may be private or the bot may have reached its API quota.')
        return
    buttons = []
    for item in result.get('items', []):
        snippet = item.get('snippet', {})
        identity = snippet.get('resourceId', {}) if playlist else item.get('id', {})
        video_id = identity.get('videoId', '')
        if VIDEO_ID.fullmatch(video_id):
            title = unescape(snippet.get('title', ''))[:64] or 'Open video'
            buttons.append([InlineKeyboardButton(title, url='https://www.youtube.com/watch?v=' + video_id)])
    if playlist and buttons:
        buttons.append([InlineKeyboardButton('Open full playlist',
            url='https://www.youtube.com/playlist?list=' + params['playlistId'])])
    await message.reply_text(('First ten playlist entries' if playlist else 'YouTube results') if buttons
                             else 'No available videos found.',
                             reply_markup=InlineKeyboardMarkup(buttons) if buttons else None)


def movie_enabled():
    logo = Path(Config.TMDB_LOGO_PATH)
    return bool(Config.TMDB_READ_TOKEN and Config.TMDB_LOGO_PATH and logo.is_file())


TMDB_NOTICE = 'This product uses the TMDB API but is not endorsed or certified by TMDB.'


async def movie_handler(update, context):
    message = update.effective_message
    if not movie_enabled():
        await message.reply_text('Movie lookup requires TMDB credentials and an approved TMDB logo configured by the operator.')
        return
    query = ' '.join(context.args).strip()
    if not 1 <= len(query) <= 150:
        await message.reply_text('Use /movie <title>.')
        return
    if not provider_cooldown(context, 'tmdb'):
        await message.reply_text('Wait a few seconds before another movie lookup.')
        return
    params = {'query': query, 'include_adult': 'false'}
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=8)) as session:
            async with session.get('https://api.themoviedb.org/3/search/movie', params=params,
                headers={'Authorization': 'Bearer ' + Config.TMDB_READ_TOKEN}, allow_redirects=False) as response:
                response.raise_for_status()
                result = await response.json()
    except (aiohttp.ClientError, TimeoutError, ValueError):
        await message.reply_text('Movie lookup could not reach TMDB. Try again later.')
        return
    rows = []
    for movie in result.get('results', [])[:5]:
        movie_id = movie.get('id')
        if not isinstance(movie_id, int) or movie_id <= 0:
            continue
        title = str(movie.get('title') or 'Movie')
        year = str(movie.get('release_date') or '')[:4]
        label = title[:55] + (f' ({year})' if year.isdigit() else '')
        rows.append([InlineKeyboardButton(label, url=f'https://www.themoviedb.org/movie/{movie_id}')])
    if not rows:
        await message.reply_text('No matching movies.')
        return
    await message.reply_photo(photo=Path(Config.TMDB_LOGO_PATH), caption='Movie results\n\n' + TMDB_NOTICE,
                              reply_markup=InlineKeyboardMarkup(rows))
