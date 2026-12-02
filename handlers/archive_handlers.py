"""Archive commands use the same state, limits and cleanup as video tools."""
from handlers.video_handlers import tool_handler
from handlers.workflows import media_handler, done_handler

archive_handler = tool_handler('archive')
extract_handler = tool_handler('extract')
archive_list_handler = tool_handler('archive_list')
download_handler = tool_handler('download')
document_handler = media_handler


async def generate_link_handler(update, context):
    """Compatibility command: generate a revocable Telegram file-sharing deep link."""
    from handlers.library_handlers import share_handler
    await share_handler(update, context)
