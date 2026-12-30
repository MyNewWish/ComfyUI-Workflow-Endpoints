"""Downloading models from Hugging Face, one file at a time."""

import asyncio
import glob
import hashlib
import json
import logging
import os
import re
import shutil
from pathlib import Path
from typing import NamedTuple
from urllib.parse import urlsplit

import aiohttp
from yarl import URL

from .errors import Refused, explain

log = logging.getLogger("workflow_endpoints")

HUGGING_FACE = "https://huggingface.co"
ACTIVE = ("queued", "downloading")

_FILE_PATH = re.compile(r"/[^/]+/[^/]+/resolve/[^/]+/.+\.safetensors")
RETRY_DELAYS = (1, 5, 15)  # seconds

_REDIRECTS = (301, 302, 303, 307, 308)
_CHUNK = 4 * 1024 * 1024
_MAX_HEADER = 100_000_000  # the limit of the safetensors format
_TIMEOUT = aiohttp.ClientTimeout(total=None, sock_connect=30, sock_read=60)


class DownloadFailed(Exception):
    """A download that can't be completed, with a reason for the user and maybe a page that helps."""

    def __init__(self, message, link=None):
        super().__init__(message)
        self.link = link


class _Temporary(Exception):
    """A failure that may not happen again."""


def is_safe_name(name):
    """Whether the name stays inside the folder it is put in."""
    return not re.search(r'[\\:*?"<>|\x00-\x1f]', name) and all(p not in ("", ".", "..") for p in name.split("/"))


def download_problem(host, directory, name, url):
    """Why a model can't be downloaded, or None."""
    if not is_safe_name(name):
        return "Its name is not a plain file name."
    if host.model_folder(directory) is None:
        return f"ComfyUI has no model folder named {directory}."
    return file_problem(name, url)


def file_problem(name, url):
    """Why this kind of file is never downloaded, or None."""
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
                "link": None,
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
        else:
            _discard_partials(self._target(item))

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
                _discard_partials(self._target(item))
            except Exception as error:
                item["state"] = "failed"
                item["error"] = _reason(error)
                item["link"] = getattr(error, "link", None)
                log.warning("Download of %a failed: %a", item["name"], explain(error))

    def _target(self, item):
        return self._host.model_folder(item["directory"]) / item["name"]

    async def _download(self, item):
        target = self._target(item)
        # It may have been added by hand while it was queued.
        if await asyncio.to_thread(self._host.find_model, item["directory"], item["name"]):
            _discard_partials(target)
            return
        target.parent.mkdir(parents=True, exist_ok=True)
        received = await self._receive_with_retries(item, target)
        problem = None
        if item["total"] not in (None, item["received"]):
            problem = "The file is not the size Hugging Face gives. Try again."
        elif received.expected_sha256 not in (None, received.sha256):
            problem = "The file's checksum doesn't match the one on Hugging Face. Try again."
        elif not await _in_thread(_is_safetensors, received.path):
            problem = "The file is not a valid safetensors file."
        if problem:
            received.path.unlink()
            raise DownloadFailed(problem)
        # Nothing is awaited from here on, so a cancelled download can't be installed.
        if target.exists():  # keep a file the user added meanwhile
            received.path.unlink()
        else:
            os.rename(received.path, target)

    async def _receive_with_retries(self, item, target):
        """Gives up after several failures in a row without any progress."""
        failures = furthest = 0
        while True:
            try:
                return await self._receive(item, target)
            except (aiohttp.ClientError, asyncio.TimeoutError, _Temporary) as error:
                if item["received"] > furthest:
                    failures, furthest = 0, item["received"]
                if failures >= len(RETRY_DELAYS):
                    raise
                log.info("Download of %a was interrupted and will continue: %a", item["name"], explain(error))
                await asyncio.sleep(RETRY_DELAYS[failures])
                failures += 1

    async def _receive(self, item, target):
        """Fetch what is still missing of a file."""
        url = self._hugging_face.join(URL(urlsplit(item["url"]).path, encoded=True))
        remote = _Remote()
        partial, digest, start = _partial(target), hashlib.sha256(), 0
        async with aiohttp.ClientSession(timeout=_TIMEOUT, read_bufsize=_CHUNK, trust_env=True) as session:
            for _ in range(10):
                at_hugging_face = url.origin() == self._hugging_face.origin()
                headers = {"Accept-Encoding": "identity"}
                if at_hugging_face:
                    headers.update(_authorization())
                if start:
                    headers["Range"] = f"bytes={start}-"
                async with session.get(url, headers=headers, allow_redirects=False) as response:
                    if at_hugging_face:
                        remote.read(response)
                    if response.status in _REDIRECTS:
                        url = url.join(URL(response.headers["Location"], encoded=True))
                        if url.scheme != self._hugging_face.scheme:
                            raise DownloadFailed("Hugging Face sent an insecure link.")
                    elif response.status not in (200, 206):
                        if response.status == 416:
                            _discard_partials(target)
                        raise _failure(response.status, at_hugging_face, item["url"])
                    else:
                        if response.status == 200:
                            # The whole file, even if only the rest was asked for.
                            start, digest = 0, hashlib.sha256()
                            _discard_partials(target)
                        elif not response.headers.get("Content-Range", "").startswith(f"bytes {start}-"):
                            _discard_partials(target)
                            raise _Temporary("The server sent another part of the file than was asked for.")
                        item["received"], item["total"] = start, remote.size or response.content_length
                        _check_space(target, item["total"], start)
                        with open(partial, "ab" if start else "wb") as file:
                            await _save(response, file, digest, item)
                        return _Received(partial, digest.hexdigest(), remote.sha256)
                if remote.version and partial != _partial(target, remote.version):
                    partial = _partial(target, remote.version)
                    _discard_partials(target, keep=partial)
                    start = partial.stat().st_size if partial.exists() else 0
                    item["received"], item["total"] = start, remote.size
                    _check_space(target, remote.size, start)
                    await _hash_file(partial, digest)
                    if start and start == remote.size:
                        return _Received(partial, digest.hexdigest(), remote.sha256)
        raise DownloadFailed("Hugging Face redirected too many times.")


async def look_up_sizes(hugging_face, urls):
    """The sizes in bytes that Hugging Face gives for files, by link. Those it doesn't give are left out."""
    found, turns = {}, asyncio.Semaphore(16)
    offline = False

    async def look_up(session, link):
        nonlocal offline
        async with turns:
            if offline:
                return
            try:
                size = await _look_up_size(session, URL(hugging_face), link)
            except aiohttp.ClientConnectorError as error:
                offline = True  # so that hundreds of files don't each wait for this
                log.warning("Can't look up model sizes: %a", explain(error))
            except (aiohttp.ClientError, asyncio.TimeoutError) as error:
                log.info("Can't look up the size of a model: %a", explain(error))
            else:
                if size:
                    found[link] = size

    async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=15), trust_env=True) as session:
        await asyncio.gather(*(look_up(session, link) for link in urls))
    return found


async def _look_up_size(session, hugging_face, link):
    url = hugging_face.join(URL(urlsplit(link).path, encoded=True))
    remote = _Remote()
    for _ in range(5):
        async with session.head(url, headers=_authorization(), allow_redirects=False) as response:
            remote.read(response)
            if remote.size or response.status not in _REDIRECTS:
                return remote.size
            url = url.join(URL(response.headers["Location"], encoded=True))
        if url.origin() != hugging_face.origin():
            return None  # the token must not go there
    return None


class _Remote:
    """What Hugging Face says about a file, on the way to its content."""

    size = sha256 = version = None

    def read(self, response):
        self.size = int(response.headers.get("X-Linked-Size", 0)) or self.size
        etag = response.headers.get("X-Linked-Etag")
        if etag:
            match = re.fullmatch(r'"?([0-9a-f]{64})"?', etag)
            self.sha256 = match and match[1]
            self.version = hashlib.sha256(etag.encode()).hexdigest()[:16]


class _Received(NamedTuple):
    path: Path
    sha256: str
    expected_sha256: str | None


def _authorization():
    # Read each time and never kept, so it can't end up in a log or the database.
    token = os.environ.get("HF_TOKEN", "").strip()
    return {"Authorization": f"Bearer {token}"} if token else {}


def _failure(status, at_hugging_face, url):
    if at_hugging_face and status in (401, 403):
        repository = HUGGING_FACE + "/".join(urlsplit(url).path.split("/")[:3])
        if _authorization():
            advice = "Accept its licence on Hugging Face with the account HF_TOKEN belongs to, and check that the token is valid."
        else:
            advice = "Accept its licence on Hugging Face, set HF_TOKEN to an access token of your account, and restart ComfyUI."
        return DownloadFailed(f"This model needs a Hugging Face account with access. {advice}", repository)
    # The content's address is only valid for a while, so a refusal there can be temporary.
    if status in (408, 416, 429) or status >= 500 or not at_hugging_face:
        return _Temporary(f"The server answered with status {status}.")
    return DownloadFailed(f"Hugging Face answered with status {status}.")


def _partial(target, version=None):
    """Where an unfinished file is kept. A changed remote file has another version, so it starts again.

    Not a model file name, so it doesn't count as installed.
    """
    return target.with_name(f"{target.name}.{version}.partial" if version else f"{target.name}.partial")


def _discard_partials(target, keep=None):
    for path in target.parent.glob(f"{glob.escape(target.name)}.*partial"):
        if path != keep:
            try:
                path.unlink()
            except OSError as error:  # in use by another program; the next download tries again
                log.warning("Can't delete %a: %a", str(path), explain(error))


def _check_space(target, size, received):
    free = shutil.disk_usage(target.parent).free
    needed = (size or 0) - received
    if needed > free:
        raise DownloadFailed(f"This file needs {format_size(needed)}, but its drive has only {format_size(free)} free.")


def format_size(number):
    return f"{number / 1e9:.1f} GB" if number >= 1e9 else f"{number / 1e6:.0f} MB"


async def _hash_file(path, digest):
    if not path.exists():
        return
    with open(path, "rb") as file:
        while chunk := await _in_thread(file.read, _CHUNK):
            await _in_thread(digest.update, chunk)


async def _save(response, file, digest, item):
    def write(chunk):
        file.write(chunk)
        digest.update(chunk)

    async for chunk in response.content.iter_chunked(_CHUNK):
        await _in_thread(write, chunk)
        item["received"] += len(chunk)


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


def _reason(error):
    if isinstance(error, DownloadFailed):
        return str(error)
    if isinstance(error, (aiohttp.ClientError, asyncio.TimeoutError, _Temporary)):
        return "The connection to Hugging Face failed. Try again to continue where it stopped."
    if isinstance(error, OSError):
        return f"The file could not be saved: {error.strerror or error}."
    return "Something went wrong. ComfyUI's log has the details."
