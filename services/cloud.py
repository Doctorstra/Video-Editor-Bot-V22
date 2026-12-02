"""Per-user rclone configuration. No global remotes or shared cloud identities."""
from contextlib import asynccontextmanager
from datetime import datetime, timezone
import json
import logging
import os
from pathlib import Path, PurePosixPath
import shutil
import tempfile
from config import Config
from database import db
from utils.process_utils import run_process
from utils.security import decrypt_credentials, encrypt_credentials

PROVIDERS = ('drive', 'mega')
logger = logging.getLogger(__name__)


def portal_configured():
    return bool(Config.PUBLIC_BASE_URL.startswith('https://') and Config.CLOUD_ENCRYPTION_KEY
                and shutil.which(Config.RCLONE_BINARY))


def cloud_path(value):
    path = PurePosixPath(value)
    if (not value or len(value) > 500 or path.is_absolute() or any(p in ('.', '..') for p in value.split('/'))
            or ':' in value or '\\' in value or any(ord(c) < 32 for c in value)):
        raise ValueError('Use a relative file path inside your Telegram Utility cloud folder.')
    return str(path)


async def account(user_id, provider):
    if provider not in PROVIDERS:
        raise ValueError('Choose drive or mega.')
    user = await db.get_user(user_id) or {}
    encrypted = user.get('cloud_accounts', {}).get(provider)
    if not encrypted:
        raise ValueError(f'Connect your own account first: /connect {provider}')
    return decrypt_credentials(encrypted)


@asynccontextmanager
async def remote_config(credentials):
    if not shutil.which(Config.RCLONE_BINARY):
        raise ValueError('Cloud transfers need rclone installed on the bot server.')
    with tempfile.TemporaryDirectory(prefix='cloud-', dir=Config.DOWNLOAD_PATH) as directory:
        path = Path(directory) / 'rclone.conf'
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            lines = ['[personal]', 'type = ' + credentials['provider']]
            if credentials['provider'] == 'drive':
                lines += ['client_id = ' + Config.GOOGLE_CLIENT_ID, 'client_secret = ' + Config.GOOGLE_CLIENT_SECRET,
                          'scope = drive.file', 'token = ' + json.dumps(credentials['token'])]
            else:
                # rclone obscure is only its config encoding; Fernet protects credentials at rest.
                obscured = await run_process(Config.RCLONE_BINARY, 'obscure', '-',
                    input_data=credentials['password'].encode() + b'\n', log_stderr=False,
                    error_message='Could not prepare the cloud account.')
                lines += ['user = ' + credentials['email'], 'pass = ' + obscured.decode().strip(), 'use_https = true']
                if credentials.get('2fa'):
                    lines.append('2fa = ' + credentials['2fa'])
            with os.fdopen(fd, 'w') as file:
                fd = None
                file.write('\n'.join(lines) + '\n')
            yield path
        finally:
            if fd is not None:
                os.close(fd)


async def rclone(config, *args):
    # Prevent environment-defined remotes or debug flags from overriding this user's config.
    env = {key: value for key, value in os.environ.items() if not key.startswith('RCLONE_')}
    return await run_process(Config.RCLONE_BINARY, '--config', config, '--log-level', 'ERROR',
        '--retries', '1', '--low-level-retries', '2', '--contimeout', '20s', '--timeout', '60s', *args,
        env=env, log_stderr=False, error_message='Cloud transfer failed. Check the account connection, quota and file path. '
                                               'MEGA accounts with 2FA may need reconnecting with a current code.')


async def validate_account(credentials):
    async with remote_config(credentials) as config:
        # One metadata request validates the login without listing a user's files.
        await rclone(config, 'lsjson', 'personal:', '--stat')


async def upload(user_id, provider, source, name):
    credentials = await account(user_id, provider)
    relative = cloud_path(name)
    async with remote_config(credentials) as config:
        await rclone(config, 'copyto', source, f'personal:{Config.CLOUD_FOLDER}/{relative}', '--immutable')
        await persist_drive_refresh(user_id, credentials, config)
    return relative


async def download(user_id, provider, relative, destination):
    credentials = await account(user_id, provider)
    relative = cloud_path(relative)
    remote = f'personal:{Config.CLOUD_FOLDER}/{relative}'
    async with remote_config(credentials) as config:
        info = json.loads(await rclone(config, 'lsjson', remote, '--stat'))
        if info.get('IsDir') or info.get('Size', -1) < 0 or info['Size'] > Config.OUTPUT_LIMIT:
            raise ValueError('Choose one file within the configured output size limit.')
        await rclone(config, 'copyto', remote, destination, '--max-size', str(Config.OUTPUT_LIMIT))
        await persist_drive_refresh(user_id, credentials, config)


async def list_files(user_id, provider):
    credentials = await account(user_id, provider)
    async with remote_config(credentials) as config:
        result = json.loads(await rclone(config, 'lsjson', f'personal:{Config.CLOUD_FOLDER}', '--max-depth', '1', '--files-only'))
        await persist_drive_refresh(user_id, credentials, config)
    return result[:20]


async def persist_drive_refresh(user_id, credentials, config):
    if credentials['provider'] != 'drive':
        return
    import configparser
    try:
        parser = configparser.ConfigParser(interpolation=None)
        parser.read(config)
        token = json.loads(parser['personal']['token'])
        if token != credentials['token']:
            # Do not resurrect an account that was disconnected during a running job.
            user = await db.get_user(user_id) or {}
            current = user.get('cloud_accounts', {}).get('drive')
            if current and decrypt_credentials(current).get('connection_id') == credentials.get('connection_id'):
                credentials['token'] = token
                await db.refresh_cloud(user_id, 'drive', current, encrypt_credentials(credentials))
    except Exception:
        # A provider transfer may already have completed. Don't tell the user to repeat it.
        logger.warning('Could not save a refreshed Drive connection')
