"""Opaque, expiring capabilities and encrypted personal cloud credentials."""
from datetime import datetime, timedelta, timezone
import hashlib
import json
import secrets
from cryptography.fernet import Fernet, InvalidToken
from config import Config
from database import db


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


async def ticket(kind, user_id, minutes=10, **data):
    token = secrets.token_urlsafe(24)
    await db.issue_ticket({'_id': digest(token), 'kind': kind, 'user_id': user_id,
                           'expires_at': datetime.now(timezone.utc) + timedelta(minutes=minutes), **data})
    return token


def cipher():
    if not Config.CLOUD_ENCRYPTION_KEY:
        raise ValueError('Cloud connections are not configured. Ask the administrator to enable the HTTPS account portal.')
    return Fernet(Config.CLOUD_ENCRYPTION_KEY.encode())


def encrypt_credentials(credentials):
    return cipher().encrypt(json.dumps(credentials).encode()).decode()


def decrypt_credentials(value):
    try:
        return json.loads(cipher().decrypt(value.encode()))
    except (InvalidToken, json.JSONDecodeError) as error:
        raise ValueError('This cloud connection cannot be read. Reconnect the account.') from error
