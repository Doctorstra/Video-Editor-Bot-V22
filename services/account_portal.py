"""Small HTTPS-proxied portal for personal Google OAuth and MEGA connections."""
from datetime import datetime, timedelta, timezone
from html import escape
import secrets
from urllib.parse import urlencode, urlsplit
import uuid
import aiohttp
from aiohttp import web
from config import Config
from database import db
from services import cloud
from services import web_links
from utils.security import digest, ticket, cipher, encrypt_credentials

SECURITY_HEADERS = {
    'Cache-Control': 'no-store', 'Referrer-Policy': 'no-referrer', 'X-Content-Type-Options': 'nosniff',
    'X-Frame-Options': 'DENY',
    'Content-Security-Policy': "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; base-uri 'none'; frame-ancestors 'none'",
}


def html(body, status=200):
    return web.Response(text='<!doctype html><html lang="en"><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        '<title>Connect your cloud account</title><style>'
        'body{font:17px system-ui;background:#101727;color:#edf1ff;max-width:580px;margin:8vh auto;padding:24px;line-height:1.6}'
        'input,button,a.button{box-sizing:border-box;display:block;width:100%;padding:12px;margin:10px 0;border-radius:8px;'
        'border:1px solid #7583a0;font:inherit}button,a.button{background:#94b4ff;color:#101727;text-decoration:none}'
        '</style><main>' + body + '</main></html>', status=status, content_type='text/html', headers=SECURITY_HEADERS)


@web.middleware
async def errors(request, handler):
    try:
        return await handler(request)
    except web.HTTPException:
        raise
    except Exception:
        # Request URLs contain capability/OAuth tokens. Never log URLs or raw provider errors.
        return html('<h1>Connection could not finish</h1><p>Return to Telegram and create a new /connect link. '
                    'Check provider credentials, quota and server setup.</p>', 400)


async def connect_page(request):
    token = request.match_info['token']
    record = await db.get_ticket(digest(token), 'connect')
    if not record:
        return html('<h1>Link expired</h1><p>Return to Telegram and use /connect again.</p>', 410)
    heading = f'<h1>Connect your {escape(record["provider"].upper())} account</h1>'
    identity = f'<p>This account will connect to Telegram user <strong>{int(record["user_id"])}</strong>. '
    identity += 'Continue only if this is your user ID. This page is hosted by the bot operator.</p>'
    if record['provider'] == 'drive':
        if not Config.GOOGLE_CLIENT_ID or not Config.GOOGLE_CLIENT_SECRET:
            return html('<h1>Google OAuth is not configured</h1>', 503)
        response = html(heading + identity + '<p>Google will ask permission to manage files created by this app. '
            'Your Google password stays with Google.</p>'
            f'<a class="button" href="/oauth/start/{escape(token)}">Continue with Google</a>')
    else:
        response = html(heading + identity + '<p>Your MEGA login is sent to this bot’s server over HTTPS and encrypted '
            'before database storage. The bot operator controls that server and encryption key. '
            'Use /disconnect mega to remove it. MEGA 2FA may require reconnecting for later transfers.</p>'
            f'<form method="post" action="/connect/{escape(token)}">'
            f'<input type="hidden" name="csrf" value="{escape(record["csrf"])}">'
            '<label>Email<input name="email" type="email" autocomplete="username" maxlength="254" required></label>'
            '<label>Password<input name="password" type="password" autocomplete="current-password" maxlength="512" required></label>'
            '<label>Current 2FA code, if enabled<input name="otp" inputmode="numeric" pattern="[0-9]{6}" maxlength="6"></label>'
            '<button>Connect MEGA</button></form>')
    response.set_cookie('connect_csrf', record['csrf'], secure=True, httponly=True, samesite='Strict', max_age=600,
                        path='/connect/' + token)
    return response


async def connect_mega(request):
    token = request.match_info['token']
    record = await db.get_ticket(digest(token), 'connect')
    if not record or record['provider'] != 'mega':
        return html('<h1>Link expired</h1>', 410)
    form = await request.post()
    expected_origin = urlsplit(Config.PUBLIC_BASE_URL)
    origin = f'{expected_origin.scheme}://{expected_origin.netloc}'
    if (request.headers.get('Origin') != origin or form.get('csrf') != record['csrf']
            or request.cookies.get('connect_csrf') != record['csrf']):
        return html('<h1>Session check failed</h1><p>Open your connection link again in the same browser.</p>', 403)
    email, password, otp = form.get('email', '').strip(), form.get('password', ''), form.get('otp', '').strip()
    if ('@' not in email or len(email) > 254 or not 1 <= len(password) <= 512
            or any(c in email + password for c in '\r\n\x00') or (otp and (not otp.isdigit() or len(otp) != 6))):
        return html('<h1>Invalid account details</h1>', 400)
    # Consume before expensive work: a browser cannot replay simultaneous login attempts.
    record = await db.consume_ticket(digest(token), 'connect')
    if not record:
        return html('<h1>Link already used</h1>', 410)
    credentials = {'provider': 'mega', 'email': email, 'password': password,
                   'connection_id': uuid.uuid4().hex, '2fa': otp}
    semaphore = request.app['cloud_login_slots']
    async with semaphore:
        await cloud.validate_account(credentials)
    await db.save_cloud(record['user_id'], 'mega', encrypt_credentials(credentials))
    return html('<h1>MEGA connected</h1><p>Return to Telegram. Use /clouds or reply to a file with /upload mega.</p>')


async def oauth_start(request):
    token = request.match_info['token']
    record = await db.consume_ticket(digest(token), 'connect')
    if not record or record['provider'] != 'drive':
        return html('<h1>Link expired</h1>', 410)
    browser_nonce = secrets.token_urlsafe(24)
    state = await ticket('google_oauth', record['user_id'], browser_nonce=digest(browser_nonce))
    params = {'client_id': Config.GOOGLE_CLIENT_ID,
              'redirect_uri': Config.PUBLIC_BASE_URL + '/oauth/callback', 'response_type': 'code',
              'scope': 'https://www.googleapis.com/auth/drive.file', 'access_type': 'offline',
              'prompt': 'consent', 'state': state}
    response = web.HTTPFound('https://accounts.google.com/o/oauth2/v2/auth?' + urlencode(params), headers=SECURITY_HEADERS)
    response.set_cookie('oauth_browser', browser_nonce, secure=True, httponly=True, samesite='Lax',
                        max_age=600, path='/oauth/callback')
    return response


async def oauth_callback(request):
    state = request.query.get('state', '')
    record = await db.get_ticket(digest(state), 'google_oauth')
    browser_nonce = request.cookies.get('oauth_browser', '')
    if not record or not browser_nonce or not secrets.compare_digest(record['browser_nonce'], digest(browser_nonce)):
        return html('<h1>OAuth session expired or invalid</h1><p>Create a new /connect drive link.</p>', 403)
    record = await db.consume_ticket(digest(state), 'google_oauth')
    if not record or request.query.get('error') or not request.query.get('code'):
        return html('<h1>Connection cancelled or expired</h1>', 400)
    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=30)) as session:
        async with session.post('https://oauth2.googleapis.com/token', data={
                'client_id': Config.GOOGLE_CLIENT_ID, 'client_secret': Config.GOOGLE_CLIENT_SECRET,
                'code': request.query['code'], 'grant_type': 'authorization_code',
                'redirect_uri': Config.PUBLIC_BASE_URL + '/oauth/callback'}) as response:
            response.raise_for_status()
            token = await response.json()
    if not token.get('refresh_token'):
        return html('<h1>Offline access was not granted</h1><p>Reconnect and grant the requested permission.</p>', 400)
    token['expiry'] = (datetime.now(timezone.utc) + timedelta(seconds=int(token.pop('expires_in', 3600)))).isoformat()
    credentials = {'provider': 'drive', 'token': token, 'connection_id': uuid.uuid4().hex}
    await db.save_cloud(record['user_id'], 'drive', encrypt_credentials(credentials))
    result = html('<h1>Google Drive connected</h1><p>Return to Telegram. Use /clouds or reply to a file with /upload drive.</p>')
    result.del_cookie('oauth_browser', path='/oauth/callback')
    return result


async def health(request):
    return web.json_response({'status': 'ok'}, headers={'Cache-Control': 'no-store'})


def create_portal(bot=None, *, cloud_enabled=True):
    import asyncio
    app = web.Application(middlewares=[errors], client_max_size=8192)
    app.add_routes([web.get('/health', health)])
    if cloud_enabled:
        app['cloud_login_slots'] = asyncio.Semaphore(Config.MAX_CONCURRENT_JOBS)
        app.add_routes([web.get('/connect/{token}', connect_page),
            web.post('/connect/{token}', connect_mega), web.get('/oauth/start/{token}', oauth_start),
            web.get('/oauth/callback', oauth_callback)])
    if web_links.enabled() and bot is not None:
        web_links.add_routes(app, bot)
    return app


async def start_portal(application):
    if not (Config.PUBLIC_BASE_URL or Config.ENABLE_WEB_LINKS):
        return
    parsed = urlsplit(Config.PUBLIC_BASE_URL)
    if (parsed.scheme != 'https' or not parsed.hostname or parsed.path not in ('', '/') or
            parsed.username or parsed.password or parsed.query or parsed.fragment):
        raise RuntimeError('PUBLIC_BASE_URL must be an HTTPS origin without a path, query or credentials.')
    cloud_enabled = cloud.portal_configured()
    if Config.CLOUD_ENCRYPTION_KEY or not Config.ENABLE_WEB_LINKS:
        if not cloud_enabled:
            raise RuntimeError('Personal cloud portal requires CLOUD_ENCRYPTION_KEY and rclone.')
        cipher()
    runner = web.AppRunner(create_portal(application.bot, cloud_enabled=cloud_enabled), access_log=None)
    await runner.setup()
    try:
        await web.TCPSite(runner, Config.WEB_HOST, Config.WEB_PORT).start()
    except BaseException:
        await runner.cleanup()
        raise
    application.bot_data['portal_runner'] = runner


async def stop_portal(application):
    runner = application.bot_data.get('portal_runner')
    if runner:
        await runner.cleanup()
