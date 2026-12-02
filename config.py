"""
Configuration module for the Video Editor Bot
"""
import os
import json
from dotenv import load_dotenv

load_dotenv()

class Config:
    """Bot configuration class"""
    
    # Telegram Bot Configuration
    BOT_TOKEN = os.getenv("BOT_TOKEN")
    API_ID = os.getenv("API_ID")  # Only needed by external MTProto integrations
    API_HASH = os.getenv("API_HASH")
    
    # MongoDB Configuration
    MONGODB_URI = os.getenv("MONGODB_URI", "mongodb://localhost:27017")
    DATABASE_NAME = os.getenv("DATABASE_NAME", "video_editor_bot")
    
    # Channel Configuration
    LOG_CHANNEL_ID = os.getenv("LOG_CHANNEL_ID")
    BROADCAST_AS_COPY = os.getenv("BROADCAST_AS_COPY", "True") == "True"
    
    # Admin Configuration
    ADMIN_IDS = [int(x) for x in os.getenv("ADMIN_IDS", "").split(",") if x.strip()]
    
    # File Settings
    MAX_FILE_SIZE = max(1, int(os.getenv("MAX_FILE_SIZE", "20")))  # MB
    LOCAL_BOT_API = os.getenv("LOCAL_BOT_API", "false").lower() == "true"
    BOT_API_URL = os.getenv("BOT_API_URL", "http://localhost:8081/bot")
    BOT_FILE_URL = os.getenv("BOT_FILE_URL", "http://localhost:8081/file/bot")
    INPUT_LIMIT = min(MAX_FILE_SIZE, 2000 if LOCAL_BOT_API else 20) * 1024 * 1024
    OUTPUT_LIMIT = min(MAX_FILE_SIZE, 2000 if LOCAL_BOT_API else 50) * 1024 * 1024
    MAX_BATCH_FILES = max(2, int(os.getenv("MAX_BATCH_FILES", "10")))
    MAX_CONCURRENT_JOBS = max(1, int(os.getenv("MAX_CONCURRENT_JOBS", "2")))
    JOB_TIMEOUT = max(30, int(os.getenv("JOB_TIMEOUT", "1800")))
    MAX_ARCHIVE_FILES = max(1, int(os.getenv("MAX_ARCHIVE_FILES", "100")))
    DOWNLOAD_PATH = os.getenv("DOWNLOAD_PATH", "./downloads")
    UPLOAD_PATH = os.getenv("UPLOAD_PATH", "./uploads")
    
    # Feature Toggles
    ENABLE_BROADCAST = os.getenv("ENABLE_BROADCAST", "True").lower() == "true"
    ENABLE_URL_UPLOAD = os.getenv("ENABLE_URL_UPLOAD", "True").lower() == "true"
    ENABLE_WATERMARK = os.getenv("ENABLE_WATERMARK", "True").lower() == "true"

    # Telegram utility modules
    SHARE_EXPIRY_HOURS = min(720, max(1, int(os.getenv('SHARE_EXPIRY_HOURS', '168'))))
    SEARCH_PAGE_SIZE = 6
    FORCE_SUB_CHANNELS = [x.strip() for x in os.getenv('FORCE_SUB_CHANNELS', '').split(',') if x.strip()]
    FORCE_SUB_LINKS = [x.strip() for x in os.getenv('FORCE_SUB_LINKS', '').split(',') if x.strip()]
    # Personal cloud accounts: HTTPS web portal; never ask for cloud passwords in chat.
    PUBLIC_BASE_URL = os.getenv('PUBLIC_BASE_URL', '').rstrip('/')
    ENABLE_WEB_LINKS = os.getenv('ENABLE_WEB_LINKS', 'false').lower() == 'true'
    WEB_LINK_TRANSFERS = max(1, min(8, int(os.getenv('WEB_LINK_TRANSFERS', '2'))))
    WEB_HOST = os.getenv('WEB_HOST', '127.0.0.1')
    WEB_PORT = int(os.getenv('WEB_PORT', '8080'))
    CLOUD_ENCRYPTION_KEY = os.getenv('CLOUD_ENCRYPTION_KEY', '')
    GOOGLE_CLIENT_ID = os.getenv('GOOGLE_CLIENT_ID', '')
    GOOGLE_CLIENT_SECRET = os.getenv('GOOGLE_CLIENT_SECRET', '')
    CLOUD_FOLDER = 'Telegram Utility'
    RCLONE_BINARY = os.getenv('RCLONE_BINARY', 'rclone')
    SUPPORT_CHAT_ID = int(os.getenv('SUPPORT_CHAT_ID', '') or '0')
    PUBLIC_CATALOG_CHANNELS = {int(value.strip()) for value in os.getenv('PUBLIC_CATALOG_CHANNELS', '').split(',') if value.strip()}
    # Explicit channel IDs only. Each source maps to one destination.
    CHANNEL_FORWARD_ROUTES = {
        int(source): int(destination)
        for source, destination in json.loads(os.getenv('CHANNEL_FORWARD_ROUTES') or '{}').items()}
    YOUTUBE_API_KEY = os.getenv('YOUTUBE_API_KEY', '')
    TMDB_READ_TOKEN = os.getenv('TMDB_READ_TOKEN', '')
    TMDB_LOGO_PATH = os.getenv('TMDB_LOGO_PATH', '')
    DONATION_URL = os.getenv('DONATION_URL', '')
    
    # Ensure directories exist
    os.makedirs(DOWNLOAD_PATH, exist_ok=True)
    os.makedirs(UPLOAD_PATH, exist_ok=True)
    os.makedirs("logs", exist_ok=True)
