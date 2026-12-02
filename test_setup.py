"""Verify dependencies and configuration without contacting Telegram."""
import importlib
import os
from pathlib import Path
import shutil
import sys


def check_python_version():
    ok = sys.version_info >= (3, 11)
    print(f'{"✅" if ok else "❌"} Python {sys.version.split()[0]} (requires 3.11+)')
    return ok


def check_dependencies():
    missing = []
    for name in ('telegram', 'dotenv', 'pymongo', 'motor', 'PIL', 'aiohttp', 'cryptography'):
        try:
            importlib.import_module(name)
            print(f'✅ {name}')
        except ImportError:
            missing.append(name)
            print(f'❌ {name} — run pip install -r requirements.txt')
    return not missing


def check_ffmpeg():
    ok = True
    for binary in ('ffmpeg', 'ffprobe'):
        found = shutil.which(binary)
        print(f'{"✅" if found else "❌"} {binary}')
        ok = ok and bool(found)
    return ok


def check_environment():
    try:
        from dotenv import load_dotenv
        load_dotenv()
    except ImportError:
        print('❌ Install python-dotenv first.')
        return False
    token = os.getenv('BOT_TOKEN', '')
    ok = bool(token and token != 'your_bot_token_here' and ':' in token)
    print(f'{"✅" if ok else "❌"} BOT_TOKEN {"configured" if ok else "missing; copy .env.example to .env and set the token"}')
    # Importing also validates numeric environment settings without displaying credentials.
    try:
        from config import Config
        print(f'✅ Configuration valid; input limit {Config.INPUT_LIMIT // (1024 * 1024)} MB')
        if Config.PUBLIC_BASE_URL:
            from services.cloud import portal_configured
            from utils.security import cipher
            if (Config.CLOUD_ENCRYPTION_KEY or not Config.ENABLE_WEB_LINKS) and not portal_configured():
                print('❌ Cloud portal needs an HTTPS origin, encryption key and rclone.')
                return False
            if portal_configured():
                cipher()
                print('✅ Personal cloud portal prerequisites configured')
        if Config.ENABLE_WEB_LINKS:
            from services.web_links import enabled
            if not enabled():
                print('❌ Set PUBLIC_BASE_URL to enable HTTPS web links.')
                return False
            print('✅ Web link service configured')
    except (ValueError, OSError):
        print('❌ Invalid configuration. Check numeric settings and writable download/log paths.')
        return False
    print('ℹ️ MongoDB connectivity is verified when the bot starts.')
    return ok


def main():
    checks = [check_python_version, check_dependencies, check_ffmpeg, check_environment]
    passed = [check() for check in checks]
    print('✅ Ready to start: python bot.py' if all(passed) else '❌ Fix the issues above. See README.md.')
    return 0 if all(passed) else 1


if __name__ == '__main__':
    sys.exit(main())
