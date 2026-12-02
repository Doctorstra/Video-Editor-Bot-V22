"""Stream direct HTTP downloads with public-address and size checks."""
import asyncio
import ipaddress
import mimetypes
import socket
from pathlib import Path
from urllib.parse import unquote, urljoin, urlsplit
import aiohttp
from aiohttp.abc import AbstractResolver
from config import Config
from utils.validation import safe_filename

REDIRECTS = (301, 302, 303, 307, 308)
URL_ERROR = 'Send a public HTTP or HTTPS URL without credentials or custom ports.'


def validate_url(url):
    if not url or len(url) > 4096 or any(char.isspace() or ord(char) < 32 or char == '\\' for char in url):
        raise ValueError(URL_ERROR)
    try:
        parsed = urlsplit(url)
        port = parsed.port
    except ValueError:
        raise ValueError(URL_ERROR) from None
    if (parsed.scheme not in ('https', 'http') or not parsed.hostname
            or parsed.username is not None or parsed.password is not None or port not in (None, 80, 443)):
        raise ValueError(URL_ERROR)
    return url


def public_address(address):
    return address.is_global and not address.is_multicast and not address.is_reserved


def redirect_location(url, response):
    location = response.headers.get('Location')
    if not location:
        raise ValueError('The server sent a redirect without a destination.')
    destination = urljoin(url, location)
    validate_public_url(destination)
    return destination


def response_filename(url, response):
    disposition = getattr(response, 'content_disposition', None)
    supplied = disposition.filename if disposition else None
    candidate = unquote(Path(urlsplit(url).path).name)
    extension = mimetypes.guess_extension(response.headers.get('Content-Type', '').partition(';')[0].strip().lower())
    for name in (supplied, candidate, 'download.bin'):
        if name:
            if extension and not Path(name).suffix:
                name += extension
            try:
                return safe_filename(name)
            except ValueError:
                continue


class PublicResolver(AbstractResolver):
    """Check the same DNS addresses the connector actually uses."""
    def __init__(self):
        self.resolver = aiohttp.resolver.ThreadedResolver()

    async def resolve(self, host, port=0, family=socket.AF_INET):
        results = await self.resolver.resolve(host, port, family)
        if not results or any(not public_address(ipaddress.ip_address(item['host'])) for item in results):
            raise ValueError('URLs must point to a public internet address.')
        return results

    async def close(self):
        await self.resolver.close()


class DownloadProcessor:
    @staticmethod
    async def download_from_url(url, output_path):
        resolver = PublicResolver()
        try:
            connector = aiohttp.TCPConnector(resolver=resolver)
            async with aiohttp.ClientSession(connector=connector,
                    timeout=aiohttp.ClientTimeout(total=Config.JOB_TIMEOUT), auto_decompress=False) as session:
                for _ in range(6):
                    validate_public_url(url)
                    async with session.get(url, allow_redirects=False) as response:
                        if response.status in REDIRECTS:
                            url = redirect_location(url, response)
                            continue
                        response.raise_for_status()
                        if 'text/html' in response.headers.get('Content-Type', '').lower():
                            raise ValueError('That URL points to a web page. Send a direct file download URL.')
                        if response.content_length and response.content_length > Config.OUTPUT_LIMIT:
                            raise ValueError('The download exceeds the configured output size limit.')
                        size = 0
                        with open(output_path, 'wb') as output:
                            async for chunk in response.content.iter_chunked(64 * 1024):
                                size += len(chunk)
                                if size > Config.OUTPUT_LIMIT:
                                    raise ValueError('The download exceeds the configured output size limit.')
                                output.write(chunk)
                        if not size:
                            raise ValueError('The server returned an empty file.')
                        return response_filename(url, response)
                raise ValueError('Too many redirects. Use the final file download URL.')
        except aiohttp.ClientResponseError as error:
            Path(output_path).unlink(missing_ok=True)
            if error.status in (401, 403):
                raise ValueError('The file server denied access. Check whether the direct link expired or requires sign-in.') from None
            raise ValueError(f'The file server returned HTTP {error.status}. Check the URL and try again.') from None
        except aiohttp.ClientError:
            Path(output_path).unlink(missing_ok=True)
            raise ValueError('The file server could not be reached or interrupted the download.') from None
        except BaseException:
            Path(output_path).unlink(missing_ok=True)
            raise
        finally:
            await resolver.close()


def validate_public_url(url):
    validate_url(url)
    host = urlsplit(url).hostname
    if host.rstrip('.').lower() == 'localhost' or host.rstrip('.').lower().endswith(('.localhost', '.local')):
        raise ValueError('URLs must point to a public internet address.')
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return
    if not public_address(address):
        raise ValueError('URLs must point to a public internet address.')


async def resolve_url(url):
    """Resolve standard HTTP redirects without executing scripts or reading response bodies."""
    resolver = PublicResolver()
    try:
        async with aiohttp.ClientSession(connector=aiohttp.TCPConnector(resolver=resolver),
                timeout=aiohttp.ClientTimeout(total=20)) as session:
            async with asyncio.timeout(20):
                for hops in range(11):
                    validate_public_url(url)
                    async with session.get(url, allow_redirects=False) as response:
                        if response.status in REDIRECTS:
                            url = redirect_location(url, response)
                            continue
                        response.raise_for_status()
                        return url, hops
            raise ValueError('The URL has too many redirects.')
    finally:
        await resolver.close()
