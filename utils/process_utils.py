"""Cancellable subprocesses shared by media tools."""
import asyncio
import logging
from config import Config

logger = logging.getLogger(__name__)


async def run_process(*args, input_data=None, env=None, log_stderr=True,
                      error_message='The media could not be processed. Check the file and selected options.'):
    process = await asyncio.create_subprocess_exec(
        *map(str, args), stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        stdin=asyncio.subprocess.PIPE if input_data is not None else asyncio.subprocess.DEVNULL, env=env
    )
    try:
        stdout, stderr = await asyncio.wait_for(process.communicate(input_data), Config.JOB_TIMEOUT)
    except (asyncio.CancelledError, asyncio.TimeoutError):
        if process.returncode is None:
            process.kill()
        await process.communicate()
        raise
    if process.returncode:
        if log_stderr:
            logger.warning("%s failed: %s", args[0], stderr.decode(errors="replace")[-3000:])
        raise ValueError(error_message)
    return stdout
