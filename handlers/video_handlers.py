"""Command adapters for the shared guided workflow engine."""
from handlers.workflows import begin, media_handler
from database import db
from config import Config
from utils.video_utils import VideoProcessor


def tool_handler(action):
    async def handler(update, context):
        await begin(update, context, action, context.args)
    handler.__name__ = action + '_handler'
    return handler


compress_handler = tool_handler('compress')
trim_handler = tool_handler('trim')
merge_handler = tool_handler('merge')
rename_handler = tool_handler('rename')
encode_handler = tool_handler('encode')
screenshot_handler = tool_handler('screenshot')
metadata_handler = tool_handler('metadata')
extract_audio_handler = tool_handler('extract_audio')
extract_subs_handler = tool_handler('extract_subs')
add_audio_handler = tool_handler('add_audio')
add_subs_handler = tool_handler('add_subs')
add_watermark_handler = tool_handler('add_watermark')
resize_handler = tool_handler('resize')
rotate_handler = tool_handler('rotate')
mute_handler = tool_handler('mute')
video_handler = media_handler


async def storage_handler(update, context):
    processed = await db.get_storage(update.effective_user.id)
    await update.effective_message.reply_text(
        '💾 File limits & usage\n\n'
        f'Total bytes processed: {VideoProcessor.format_size(processed)}\n'
        f'Input / batch limit: {VideoProcessor.format_size(Config.INPUT_LIMIT)}\n'
        f'Output / extracted total limit: {VideoProcessor.format_size(Config.OUTPUT_LIMIT)}\n'
        f'Files per batch: {Config.MAX_BATCH_FILES}\n\n'
        'Usage is a lifetime counter. Job files are deleted after completion or cancellation.')
