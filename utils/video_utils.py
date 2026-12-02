"""FFmpeg operations. Every process is asynchronous and cancellable."""
import json
import os
from pathlib import Path
from utils.process_utils import run_process


class VideoProcessor:
    @staticmethod
    async def get_video_info(file_path):
        return json.loads(await run_process(
            'ffprobe', '-v', 'error', '-print_format', 'json',
            '-show_format', '-show_streams', file_path))

    @staticmethod
    async def ffmpeg(*args):
        await run_process('ffmpeg', '-hide_banner', '-loglevel', 'error', '-nostdin', '-y', *args)
        return True

    @staticmethod
    async def merge_videos(input_files, output_file, normalize=False, *, output_limit=None):
        # Stream-copy concat requires matching codecs, dimensions and audio layouts.
        signatures = []
        all_streams = []
        for file in input_files:
            info = await VideoProcessor.get_video_info(file)
            streams = info.get('streams', [])
            all_streams.append(streams)
            signatures.append([
                tuple(stream.get(k) for k in ('codec_type', 'codec_name', 'width', 'height',
                                             'pix_fmt', 'sample_rate', 'channels', 'time_base'))
                for stream in streams])
        if normalize:
            return await VideoProcessor.merge_normalized(input_files, all_streams, output_file, output_limit)
        if any(sig != signatures[0] for sig in signatures[1:]):
            raise ValueError('Videos must have matching codecs, resolution and audio layout. '
                             'Use /merge normalize to prepare different clips automatically.')
        concat_file = Path(str(output_file) + '.txt')
        try:
            lines = ["file '" + str(Path(f).resolve()).replace("'", "'\\''") + "'\n" for f in input_files]
            concat_file.write_text(''.join(lines))
            return await VideoProcessor.ffmpeg('-f', 'concat', '-safe', '0', '-i', concat_file,
                                                '-map', '0:v:0', '-map', '0:a?', '-c', 'copy', output_file)
        finally:
            concat_file.unlink(missing_ok=True)

    @staticmethod
    async def merge_normalized(input_files, stream_lists, output_file, output_limit):
        """Fit each clip to one canvas before concatenation, padding when needed."""
        video_streams = [next((stream for stream in streams
                               if stream.get('codec_type') == 'video' and stream.get('width') and stream.get('height')),
                              None) for streams in stream_lists]
        if any(stream is None for stream in video_streams):
            raise ValueError('Every clip needs a video track.')
        first = video_streams[0]
        width, height = first['width'], first['height']
        rotation = next((entry.get('rotation', 0) for entry in first.get('side_data_list', [])
                         if 'rotation' in entry), 0)
        if rotation % 180:
            width, height = height, width
        max_width, max_height = (1280, 720) if width >= height else (720, 1280)
        ratio = min(1, max_width / width, max_height / height)
        width, height = max(2, int(width * ratio) // 2 * 2), max(2, int(height * ratio) // 2 * 2)
        video_filter = (f'scale={width}:{height}:force_original_aspect_ratio=decrease:force_divisible_by=2,'
                        f'pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps=30')
        normalized = []
        total = 0
        try:
            for index, (source, streams) in enumerate(zip(input_files, stream_lists)):
                path = Path(output_file).with_name(f'normalized-clip-{index}.mp4')
                normalized.append(path)
                has_audio = any(stream.get('codec_type') == 'audio' for stream in streams)
                audio_input = () if has_audio else ('-f', 'lavfi', '-i', 'anullsrc=r=48000:cl=stereo')
                audio_map = '0:a:0' if has_audio else '1:a:0'
                remaining = ('-fs', str(output_limit - total + 1)) if output_limit else ()
                await VideoProcessor.ffmpeg('-i', source, *audio_input, '-map', '0:v:0', '-map', audio_map,
                    '-vf', video_filter, '-af', 'apad', '-c:v', 'libx264', '-pix_fmt', 'yuv420p',
                    '-preset', 'fast', '-crf', '23', '-c:a', 'aac', '-ar', '48000', '-ac', '2',
                    '-shortest', *remaining, path)
                total += path.stat().st_size
                # FFmpeg may stop at -fs before the clip ends. Don't return a truncated merge.
                if output_limit and total >= output_limit:
                    raise ValueError('The normalized clips exceed the size budget. Use fewer or shorter clips.')
            return await VideoProcessor.merge_videos(normalized, output_file)
        finally:
            for path in normalized:
                path.unlink(missing_ok=True)

    @staticmethod
    async def trim_video(input_file, output_file, start_time, duration):
        # Re-encode for accurate cuts rather than stopping at the nearest keyframe.
        return await VideoProcessor.ffmpeg('-ss', start_time, '-i', input_file, '-t', duration,
                                            '-c:v', 'libx264', '-preset', 'fast', '-c:a', 'aac', output_file)

    @staticmethod
    async def compress_video(input_file, output_file, mode='fast'):
        codec = 'libx265' if mode == 'hevc' else 'libx264'
        return await VideoProcessor.ffmpeg('-i', input_file, '-c:v', codec,
            '-crf', '28' if mode == 'hevc' else '25', '-preset', 'fast',
            '-c:a', 'aac', '-b:a', '128k', '-movflags', '+faststart', output_file)

    @staticmethod
    async def encode_video(input_file, output_file, codec='libx264'):
        audio = 'libmp3lame' if str(output_file).endswith('.avi') else 'aac'
        return await VideoProcessor.ffmpeg('-i', input_file, '-c:v', codec, '-preset', 'fast',
                                            '-pix_fmt', 'yuv420p', '-c:a', audio, output_file)

    @staticmethod
    async def extract_audio(input_file, output_file, track=None):
        selection = ('-map', f'0:a:{track - 1}') if track is not None else ()
        encoding = {
            '.flac': ('-c:a', 'flac'),
            '.wav': ('-c:a', 'pcm_s16le'),
        }.get(Path(output_file).suffix.lower(), ('-c:a', 'libmp3lame', '-q:a', '2'))
        return await VideoProcessor.ffmpeg('-i', input_file, *selection, '-vn', *encoding, output_file)

    @staticmethod
    async def add_audio(video_file, audio_file, output_file):
        return await VideoProcessor.ffmpeg('-i', video_file, '-i', audio_file,
            '-map', '0:v:0', '-map', '1:a:0', '-c:v', 'libx264', '-preset', 'fast',
            '-c:a', 'aac', '-shortest', output_file)

    @staticmethod
    async def extract_subtitles(input_file, output_file, track=1):
        return await VideoProcessor.ffmpeg('-i', input_file, '-map', f'0:s:{track - 1}', output_file)

    @staticmethod
    async def add_subtitles(video_file, subtitle_file, output_file):
        return await VideoProcessor.ffmpeg('-i', video_file, '-i', subtitle_file,
            '-map', '0:v:0', '-map', '0:a?', '-map', '1:0', '-c:v', 'libx264',
            '-preset', 'fast', '-c:a', 'aac', '-c:s', 'mov_text', output_file)

    @staticmethod
    async def generate_screenshot(input_file, output_file, timestamp='1'):
        return await VideoProcessor.ffmpeg('-ss', timestamp, '-i', input_file,
                                            '-frames:v', '1', '-q:v', '3', output_file)

    @staticmethod
    async def add_watermark(video_file, watermark_file, output_file, position='bottom-right'):
        positions = {'top-left': '10:10', 'top-right': 'W-w-10:10',
                     'bottom-left': '10:H-h-10', 'bottom-right': 'W-w-10:H-h-10',
                     'center': '(W-w)/2:(H-h)/2'}
        return await VideoProcessor.ffmpeg('-i', video_file, '-i', watermark_file,
            '-filter_complex', f"overlay={positions[position]}", '-c:v', 'libx264',
            '-preset', 'fast', '-c:a', 'aac', output_file)

    @staticmethod
    async def resize_video(input_file, output_file, height):
        # Preserve aspect ratio and avoid upscaling.
        return await VideoProcessor.ffmpeg('-i', input_file, '-vf',
            f"scale=-2:'min({int(height)},ih)':force_divisible_by=2", '-c:v', 'libx264',
            '-preset', 'fast', '-c:a', 'aac', output_file)

    @staticmethod
    async def rotate_video(input_file, output_file, angle):
        effect = {'90': 'transpose=1', '180': 'hflip,vflip', '270': 'transpose=2'}[str(angle)]
        return await VideoProcessor.ffmpeg('-i', input_file, '-vf', effect,
            '-c:v', 'libx264', '-preset', 'fast', '-c:a', 'aac', output_file)

    @staticmethod
    async def mute_video(input_file, output_file):
        return await VideoProcessor.ffmpeg('-i', input_file, '-an', '-c:v', 'copy', output_file)

    @staticmethod
    def get_file_size(file_path):
        return os.path.getsize(file_path)

    @staticmethod
    def format_size(size_bytes):
        size_bytes = float(size_bytes)
        for unit in ['B', 'KB', 'MB', 'GB', 'TB']:
            if size_bytes < 1024 or unit == 'TB':
                return f'{size_bytes:.2f} {unit}'
            size_bytes /= 1024
