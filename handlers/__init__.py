"""Telegram command handlers."""
from .basic_handlers import (
    start_handler, menu_handler, help_handler, stats_handler, about_handler,
    settings_handler, broadcast_handler, stats_all_handler, button_handler,
)
from .video_handlers import (
    compress_handler, trim_handler, merge_handler, rename_handler,
    encode_handler, screenshot_handler, metadata_handler, extract_audio_handler,
    extract_subs_handler, add_audio_handler, add_subs_handler, add_watermark_handler,
    resize_handler, rotate_handler, mute_handler, storage_handler, video_handler,
)
from .thumbnail_handlers import (
    set_thumbnail_handler, show_thumbnail_handler, delete_thumbnail_handler, photo_handler,
)
from .archive_handlers import (
    archive_handler, extract_handler, download_handler, generate_link_handler,
    document_handler, done_handler,
)
from .workflows import cancel_handler, status_handler, text_handler, media_handler
