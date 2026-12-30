"""Files that callers send, kept in ComfyUI's input folder."""

import asyncio
import base64
import binascii
import re
import uuid

from .errors import Refused

FOLDER = "workflow_endpoints"
SUPPORTED = (
    "Supported are PNG, JPEG, WebP and GIF images; MP4, MOV, WebM and MKV videos; "
    "WAV, MP3, FLAC, OGG, AAC and M4A audio; and GLB, OBJ, STL and FBX models."
)

_HEAD = 64 * 1024  # bytes that are enough to recognise a file
_CHUNK = 1024 * 1024
_KINDS = {
    "image": ("png", "jpg", "webp", "gif"),
    "video": ("mp4", "mov", "webm", "mkv"),
    "audio": ("wav", "mp3", "flac", "ogg", "aac", "m4a"),
    "model": ("glb", "obj", "stl", "fbx"),
}
_KIND_OF = {extension: kind for kind, extensions in _KINDS.items() for extension in extensions}
_SIGNATURES = (
    (b"\x89PNG\r\n\x1a\n", "png"),
    (b"\xff\xd8\xff", "jpg"),
    (b"GIF87a", "gif"),
    (b"GIF89a", "gif"),
    (b"fLaC", "flac"),
    (b"OggS", "ogg"),
    (b"ID3", "mp3"),
    (b"glTF", "glb"),
    (b"Kaydara FBX Binary", "fbx"),
)


class Files:
    def __init__(self, host):
        self._host = host

    async def save(self, chunks, limit=None):
        """Store a file from an async iterator of bytes, as {id, type, size}.

        The content decides the type and extension. Nothing the caller says about the file is used.
        """
        folder = self._host.input_folder() / FOLDER
        await asyncio.to_thread(folder.mkdir, parents=True, exist_ok=True)
        file_id = f"f_{uuid.uuid4().hex}"
        partial = folder / f"{file_id}.part"
        head, size = b"", 0
        try:
            with open(partial, "wb") as file:
                async for chunk in chunks:
                    size += len(chunk)
                    if limit and size > limit:
                        message = f"The file is larger than ComfyUI accepts ({limit // 1024**2} MB). Its --max-upload-size option changes that."
                        raise Refused(413, "file_too_large", message, "file")
                    head += chunk[: _HEAD - len(head)]
                    await asyncio.to_thread(file.write, chunk)
            extension = _extension(head, size)
            if extension is None:
                raise Refused(415, "unsupported_file", f"This file type isn't supported. {SUPPORTED}", "file")
            await asyncio.to_thread(partial.rename, partial.with_suffix(f".{extension}"))
        finally:
            partial.unlink(missing_ok=True)
        return {"id": file_id, "type": _KIND_OF[extension], "size": size}

    async def save_base64(self, text):
        """Store base64 data, or a data: address, and return the ID."""
        if not isinstance(text, str):
            raise ValueError("This is not base64 data.")
        if is_web_address(text):
            raise ValueError(NO_WEB_ADDRESSES)
        if text.startswith("data:"):
            text = text.partition(",")[2]
        try:
            content = await asyncio.to_thread(base64.b64decode, "".join(text.split()), validate=True)
        except (binascii.Error, ValueError):
            raise ValueError("This is not base64 data.") from None
        try:
            return (await self.save(_chunks(content)))["id"]
        except Refused as refusal:
            raise ValueError(refusal.body["message"]) from None

    def find(self, file_id):
        """An uploaded file as ComfyUI describes files: {filename, subfolder, type}. None if there is none."""
        if not isinstance(file_id, str) or not re.fullmatch(r"f_[0-9a-f]{32}", file_id):
            return None
        for extension in _KIND_OF:
            file = {"filename": f"{file_id}.{extension}", "subfolder": FOLDER, "type": "input"}
            if self._host.output_path(file):
                return file
        return None

    def remove(self, file_id):
        file = self.find(file_id)
        if file:
            self._host.output_path(file).unlink(missing_ok=True)


NO_WEB_ADDRESSES = "Web addresses aren't supported. Upload the file, or send it as base64 data."


def is_web_address(value):
    return isinstance(value, str) and re.match(r"\s*https?:", value, re.IGNORECASE) is not None


def kind_of(path):
    """The kind of a file on disk: image, video, audio or model. None if it isn't supported."""
    with open(path, "rb") as file:
        return _KIND_OF.get(_extension(file.read(_HEAD), path.stat().st_size))


async def _chunks(content):
    for start in range(0, len(content), _CHUNK):
        yield content[start : start + _CHUNK]


def _extension(head, size):
    """The usual extension for a file that starts like this, or None if it isn't supported."""
    for signature, extension in _SIGNATURES:
        if head.startswith(signature):
            return extension
    if head[:4] == b"RIFF":
        return {b"WEBP": "webp", b"WAVE": "wav"}.get(head[8:12])
    if head[4:8] == b"ftyp":
        brand = head[8:12]
        if brand in (b"avif", b"avis", b"heic", b"heix", b"mif1", b"msf1"):
            return None  # images
        return {b"qt  ": "mov", b"M4A ": "m4a", b"M4B ": "m4a"}.get(brand, "mp4")
    if head[:4] == b"\x1aE\xdf\xa3":
        return "webm" if b"webm" in head[:64] else "mkv"
    if len(head) > 2 and head[0] == 0xFF and head[1] & 0xE0 == 0xE0:
        return "aac" if head[1] & 0xF6 == 0xF0 else "mp3"
    if size >= 84 and size == 84 + 50 * int.from_bytes(head[80:84], "little"):
        return "stl"
    if head.startswith(b"solid") and b"facet" in head:
        return "stl"
    if b"\0" not in head and re.search(rb"^v[ \t]+-?[\d.]", head, re.MULTILINE):
        return "obj"
    return None
