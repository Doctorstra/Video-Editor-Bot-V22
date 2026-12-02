"""Bounded ZIP/TAR support; reject traversal, links and archive bombs."""
import asyncio
import shutil
import stat
import tarfile
import zipfile
from pathlib import Path
from config import Config
from utils.validation import archive_member


async def in_thread(function, *args):
    # Wait for filesystem work before a cancelled job removes its temporary directory.
    task = asyncio.create_task(asyncio.to_thread(function, *args))
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        try:
            await task
        finally:
            raise


class ArchiveProcessor:
    @staticmethod
    async def create_archive(input_files, output_file, archive_type='zip'):
        def create():
            if archive_type == 'zip':
                with zipfile.ZipFile(output_file, 'w', zipfile.ZIP_DEFLATED) as archive:
                    for file in input_files:
                        archive.write(file, Path(file).name)
            elif archive_type == 'tar':
                with tarfile.open(output_file, 'w') as archive:
                    for file in input_files:
                        archive.add(file, arcname=Path(file).name)
            else:
                raise ValueError('Choose ZIP or TAR. RAR creation requires a separate licensed tool.')
            return True
        return await in_thread(create)

    @staticmethod
    async def extract_archive(archive_file, output_dir, *, member_path=None, list_only=False):
        def extract():
            root = Path(output_dir)
            root.mkdir(parents=True, exist_ok=True)
            is_zip = zipfile.is_zipfile(archive_file)
            archive = zipfile.ZipFile(archive_file) if is_zip else tarfile.open(archive_file, 'r:*')
            with archive:
                members = archive.infolist() if is_zip else []
                if not is_zip:
                    # Avoid materializing arbitrarily large TAR metadata in memory.
                    for member in archive:
                        members.append(member)
                        if len(members) > Config.MAX_ARCHIVE_FILES:
                            raise ValueError('This archive contains too many entries.')
                if len(members) > Config.MAX_ARCHIVE_FILES:
                    raise ValueError('This archive contains too many entries.')
                total = 0
                targets = set()
                files = []
                for member in members:
                    name = member.filename if is_zip else member.name
                    target = archive_member(name, root)
                    if target in targets:
                        raise ValueError('This archive contains duplicate paths.')
                    targets.add(target)
                    directory = member.is_dir() if is_zip else member.isdir()
                    size = member.file_size if is_zip else member.size
                    mode = member.external_attr >> 16 if is_zip else 0
                    if (is_zip and stat.S_ISLNK(mode)) or (not is_zip and not (member.isfile() or directory)):
                        raise ValueError('Links and special files are not supported in archives.')
                    total += size
                    if size > Config.OUTPUT_LIMIT or total > Config.OUTPUT_LIMIT:
                        raise ValueError('Extracted files exceed the configured output size limit.')
                    if not directory:
                        files.append((target, member))
                if list_only:
                    return [path.relative_to(root.resolve()).as_posix() for path, _ in files]
                if member_path is not None:
                    selected = archive_member(member_path, root)
                    files = [(target, member) for target, member in files if target == selected]
                    if not files:
                        raise ValueError('File not found in the archive. Use /archive_list to see the available paths.')
                else:
                    for member in members:
                        directory = member.is_dir() if is_zip else member.isdir()
                        if directory:
                            name = member.filename if is_zip else member.name
                            archive_member(name, root).mkdir(parents=True, exist_ok=True)
                for target, member in files:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with (archive.open(member) if is_zip else archive.extractfile(member)) as source:
                        with target.open('wb') as destination:
                            shutil.copyfileobj(source, destination, 64 * 1024)
            return True
        return await in_thread(extract)
