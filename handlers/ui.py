"""Shared keyboards and tool descriptions."""
from telegram import InlineKeyboardButton, InlineKeyboardMarkup
from config import Config

TOOLS = {
    'compress': ('📦 Compress', 'Reduce file size. HEVC is smaller but less widely supported.'),
    'trim': ('✂️ Trim', 'Send a start time and duration, for example: 10 30'),
    'merge': ('🔗 Merge', 'Choose how to join your clips. Normalize sizes, frame rates and audio if they differ.'),
    'rename': ('✏️ Rename', 'Send the new filename, for example: holiday.mp4'),
    'encode': ('🔄 Convert', 'Choose an output container.'),
    'resize': ('📐 Resize', 'Choose the maximum output height. Aspect ratio is preserved.'),
    'rotate': ('↪️ Rotate', 'Choose a clockwise rotation.'),
    'mute': ('🔇 Mute', 'Remove all audio tracks.'),
    'screenshot': ('📸 Screenshot', 'Send a timestamp, for example: 00:00:05'),
    'metadata': ('ℹ️ Video info', 'View duration, resolution, codecs and file size.'),
    'extract_audio': ('🎵 Extract audio', 'Extract audio as MP3, FLAC or WAV. Use /metadata for track numbers, then /extract_audio 2 flac.'),
    'extract_subs': ('📝 Extract subtitles', 'Extract embedded text subtitles as SRT. Use /metadata to find track numbers, then /extract_subs 2 to select one.'),
    'add_audio': ('🎧 Replace audio', 'Send an audio file first, then a video. Output ends at the shorter track.'),
    'add_subs': ('💬 Add subtitles', 'Send an SRT or VTT file first, then a video. Adds switchable subtitles.'),
    'add_watermark': ('🏷 Watermark', 'Choose a position for your watermark.'),
    'archive': ('🗃 Create archive', 'Choose ZIP or TAR, send files, then /done.'),
    'extract': ('📂 Extract archive', 'Send a ZIP, TAR, TAR.GZ or TGZ archive.'),
    'archive_list': ('📋 Archive contents', 'Send a ZIP or TAR archive to see its file paths.'),
    'download': ('🌐 Download URL', 'Send a direct HTTP/HTTPS file URL. Web pages and DRM streams are unsupported.'),
}
CHOICES = {
    'merge': [('Fast · matching clips', 'fast'), ('Normalize · mixed clips', 'normalize')],
    'compress': [('Fast · compatible', 'fast'), ('HEVC · smaller', 'hevc')],
    'encode': [('MP4', 'mp4'), ('MKV', 'mkv'), ('MOV', 'mov'), ('AVI', 'avi')],
    'resize': [('480p', '480'), ('720p', '720'), ('1080p', '1080')],
    'rotate': [('90°', '90'), ('180°', '180'), ('270°', '270')],
    'archive': [('ZIP', 'zip'), ('TAR', 'tar')],
    'add_watermark': [('Bottom right', 'bottom-right'), ('Bottom left', 'bottom-left'),
                      ('Top right', 'top-right'), ('Top left', 'top-left'), ('Center', 'center')],
}


def keyboard(rows):
    return InlineKeyboardMarkup([[InlineKeyboardButton(label, callback_data=data)
                                  for label, data in row] for row in rows])


def menu_keyboard():
    rows = tool_rows(('compress', 'trim', 'resize', 'encode', 'merge', 'metadata'))
    rows += [[('🎬 More video tools', 'menu:edit'), ('📁 Files & archives', 'menu:files')]]
    rows += [[('🧰 Telegram utilities', 'hub:utilities'), ('☁️ My cloud', 'hub:clouds')],
             [('⚙️ Preferences', 'settings'), ('🖼 Thumbnail', 'thumbnail')],
             [('📖 Help', 'help'), ('📋 Job status', 'status')]]
    return keyboard(rows)


def tool_rows(actions):
    items = [(TOOLS[action][0], 'tool:' + action) for action in actions
             if (action != 'add_watermark' or Config.ENABLE_WATERMARK)
             and (action != 'download' or Config.ENABLE_URL_UPLOAD)]
    return [items[index:index + 2] for index in range(0, len(items), 2)]


def category_keyboard(category):
    actions = {
        'edit': ('rotate', 'mute', 'screenshot', 'extract_audio', 'extract_subs',
                 'add_audio', 'add_subs', 'add_watermark'),
        'files': ('rename', 'archive', 'archive_list', 'extract', 'download'),
    }
    rows = tool_rows(actions[category])
    if category == 'files':
        rows.append([('🔗 Share files', 'hub:sharebatch')])
    return keyboard(rows + [[('← Main menu', 'menu')]])


def controls(state, batch=False):
    session_id = state.get('id')
    if not session_id:
        return None
    row = [('✅ Finish', f'flow:done:{session_id}')] if batch else []
    return keyboard([row + [('⏹ Cancel', f'flow:cancel:{session_id}')]])
