"""Downloading models from Hugging Face, one file at a time."""

import asyncio
import hashlib
import json
import logging
import os
import re
from urllib.parse import urlsplit

import aiohttp
from yarl import URL

from .errors import Refused

log = logging.getLogger("workflow_endpoints")

HUGGING_FACE = "https://huggingface.co"
ACTIVE = ("queued", "downloading")

_FILE_PATH = re.compile(r"/[^/]+/[^/]+/resolve/[^/]+/.+\.safetensors")
_REDIRECTS = (301, 302, 303, 307, 308)
_CHUNK = 4 * 1024 * 1024
_MAX_HEADER = 100_000_000  # the limit of the safetensors format
_TIMEOUT = aiohttp.ClientTimeout(total=None, sock_connect=30, sock_read=60)


class DownloadFailed(Exception):
    """A download that can't be completed, with a reason for the user."""


def is_safe_name(name):
    """Whether the name stays inside the folder it is put in."""
    return not re.search(r'[\\:*?"<>|\x00-\x1f]', name) and all(p not in ("", ".", "..") for p in name.split("/"))


def download_problem(host, directory, name, url):
    """Why a model can't be downloaded, or None."""
    if not is_safe_name(name):
        return "Its name is not a plain file name."
    if host.model_folder(directory) is None:
        return f"ComfyUI has no model folder named {directory}."
    if not name.endswith(".safetensors"):
        return "Only .safetensors files are downloaded. If you trust this file, add it to the folder yourself."
    parts = urlsplit(url or "")
    if (parts.scheme, parts.netloc) != ("https", "huggingface.co") or not _FILE_PATH.fullmatch(parts.path):
        return "Its link is not a .safetensors file on Hugging Face. If you trust the source, add it to the folder yourself."
    return None


class Downloads:
    def __init__(self, host, hugging_face=HUGGING_FACE):
        self._host = host
        self._hugging_face = URL(hugging_face)
        self._items = {}  # by (directory, name), in queue order
        self._worker = None
        self._transfer = None

    def list(self):
        return [{key: value for key, value in item.items() if key != "url"} for item in self._items.values()]

    def add(self, models):
        """Queue models, given as {directory, name, url}. Must run in the event loop."""
        if not any(item["state"] in ACTIVE for item in self._items.values()):
            self._items.clear()
        for model in models:
            key = model["directory"], model["name"]
            if key in self._items and self._items[key]["state"] in ACTIVE:
                continue
            self._items.pop(key, None)  # so that a retry goes to the end of the queue
            self._items[key] = {
                "directory": model["directory"],
                "name": model["name"],
                "url": model["url"],
                "state": "queued",
                "received": 0,
                "total": None,
                "error": None,
            }
        if self._worker is None or self._worker.done():
            self._worker = asyncio.create_task(self._work())

    def cancel(self, directory, name):
        item = self._items.get((directory, name))
        if item is None or item["state"] not in ACTIVE:
            raise Refused(404, "download_not_found", f"{directory}/{name} is not being downloaded.")
        running = item["state"] == "downloading"
        item["state"] = "cancelled"
        if running:
            self._transfer.cancel()

    async def _work(self):
        while item := next((i for i in self._items.values() if i["state"] == "queued"), None):
            item["state"] = "downloading"
            self._transfer = asyncio.create_task(self._download(item))
            try:
                await self._transfer
                item["state"] = "done"
            except asyncio.CancelledError:
                if item["state"] != "cancelled":
                    raise  # ComfyUI is stopping
            except Exception as error:
                item["state"] = "failed"
                item["error"] = _reason(error)
                log.warning("Download of %a failed: %a", item["name"], error)

    async def _download(self, item):
        # It may have been added by hand while it was queued.
        if await asyncio.to_thread(self._host.find_model, item["directory"], item["name"]):
            return
        target = self._host.model_folder(item["directory"]) / item["name"]
        # Not a model file name, so it doesn't count as installed.
        partial = target.with_name(target.name + ".partial")
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            with open(partial, "wb") as file:
                sha256, expected = await self._receive(item, file)
            if expected and sha256 != expected:
                raise DownloadFailed("The file's checksum doesn't match the one on Hugging Face. Try again.")
            if not await _in_thread(_is_safetensors, partial):
                raise DownloadFailed("The file is not a valid safetensors file.")
            # Nothing is awaited from here on, so a cancelled download can't be installed.
            if not target.exists():  # keep a file the user added meanwhile
                os.rename(partial, target)
        finally:
            partial.unlink(missing_ok=True)

    async def _receive(self, item, file):
        """Save the file. Returns its SHA-256 and the one Hugging Face gives, if any."""
        url = self._hugging_face.join(URL(urlsplit(item["url"]).path, encoded=True))
        headers = {"Accept-Encoding": "identity"}
        size = expected = None
        async with aiohttp.ClientSession(timeout=_TIMEOUT, headers=headers, read_bufsize=_CHUNK, trust_env=True) as session:
            for _ in range(10):
                async with session.get(url, allow_redirects=False) as response:
                    if url.origin() == self._hugging_face.origin():
                        size = int(response.headers.get("X-Linked-Size", 0)) or size
                        expected = _sha256_in(response.headers.get("X-Linked-Etag", "")) or expected
                    if response.status in _REDIRECTS:
                        url = url.join(URL(response.headers["Location"], encoded=True))
                        if url.scheme != self._hugging_face.scheme:
                            raise DownloadFailed("Hugging Face sent an insecure link.")
                        continue
                    if response.status in (401, 403):
                        raise DownloadFailed("Hugging Face only gives this file to accounts with access. Add it to the folder yourself.")
                    if response.status != 200:
                        raise DownloadFailed(f"Hugging Face answered with status {response.status}.")
                    item["total"] = size or response.content_length
                    sha256 = await _save(response, file, item)
                    if item["total"] not in (None, item["received"]):
                        raise DownloadFailed("The file is not the size Hugging Face gives. Try again.")
                    return sha256, expected
        raise DownloadFailed("Hugging Face redirected too many times.")


async def _save(response, file, item):
    digest = hashlib.sha256()

    def write(chunk):
        file.write(chunk)
        digest.update(chunk)

    async for chunk in response.content.iter_chunked(_CHUNK):
        await _in_thread(write, chunk)
        item["received"] += len(chunk)
    return digest.hexdigest()


async def _in_thread(function, *args):
    """Like asyncio.to_thread, but a cancelled caller waits, so the file is no longer in use."""
    job = asyncio.ensure_future(asyncio.to_thread(function, *args))
    try:
        return await asyncio.shield(job)
    except asyncio.CancelledError:
        await asyncio.wait([job])
        raise


def _is_safetensors(path):
    """Whether the header is readable and describes exactly the bytes that follow it."""
    size = path.stat().st_size
    with open(path, "rb") as file:
        length = int.from_bytes(file.read(8), "little")
        if length > min(size - 8, _MAX_HEADER):
            return False
        try:
            header = json.loads(file.read(length))
            end = max((t["data_offsets"][1] for name, t in header.items() if name != "__metadata__"), default=0)
        except (ValueError, AttributeError, KeyError, IndexError, TypeError):
            return False
    return end == size - 8 - length


def _sha256_in(etag):
    match = re.fullmatch(r'"?([0-9a-f]{64})"?', etag)
    return match and match[1]


def _reason(error):
    if isinstance(error, DownloadFailed):
        return str(error)
    if isinstance(error, (aiohttp.ClientError, asyncio.TimeoutError)):
        return "The connection to Hugging Face failed. Try again."
    if isinstance(error, OSError):
        return f"The file could not be saved: {error.strerror or error}."
    return "Something went wrong. ComfyUI's log has the details."
