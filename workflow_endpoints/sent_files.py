"""Reading the files in a request to run an endpoint."""

import asyncio
from dataclasses import dataclass, field

from .errors import Refused
from .files import NO_WEB_ADDRESSES, is_web_address, kind_of
from .mapping import REFERENCES, references

_NAMES = {
    "image": "an image",
    "video": "a video",
    "audio": "an audio file",
    "model": "a 3D model",
    None: "another kind of file",
}


@dataclass
class SentFiles:
    records: dict = field(default_factory=dict)  # by parameter, in the shape callers send them, without data
    loaded: dict = field(default_factory=dict)  # by parameter, a list of what the loaders call the files
    saved: list = field(default_factory=list)  # IDs of files that came inside the request


class FileReader:
    def __init__(self, host, files, output):
        self._host = host
        self._files = files
        self._output = output  # finds a result by job ID and number

    async def read(self, mapping, given):
        """The files that a request gives for the references of a mapping."""
        sent = SentFiles()
        try:
            for parameter in references(mapping):
                await self._read_reference(parameter, given.get(parameter["name"]), sent)
        except BaseException:
            self.discard(sent)
            raise
        return sent

    def discard(self, sent):
        """Remove the files that came inside a request that is refused."""
        for file_id in sent.saved:
            self._files.remove(file_id)

    async def _read_reference(self, parameter, given, sent):
        name = parameter["name"]
        rules = REFERENCES[parameter["kind"]]
        items = _as_list(name, given, rules["list"])
        least, most = parameter["minimum"] or 0, len(parameter["targets"])
        if len(items) > most:
            raise Refused(400, "invalid_parameter", f"{name} takes at most {_count(most)}.", name)
        if len(items) < least:
            raise Refused(400, "missing_parameter", f"{name} needs at least {_count(least)}.", name)
        records, loaded = [], []
        for number, item in enumerate(items):
            try:
                record, file = await self._read_file(item, rules["accepts"], sent.saved)
            except ValueError as error:
                label = f"{name}[{number}]" if rules["list"] else name
                raise Refused(400, "invalid_parameter", f"{label}: {error}", name) from None
            records.append(record)
            loaded.append(self._host.loader_name(file))
        sent.records[name] = records if rules["list"] else next(iter(records), None)
        sent.loaded[name] = loaded

    async def _read_file(self, item, accepted, saved):
        """What to record for a file, and the file as ComfyUI describes it. ValueError says why it can't be used."""
        if is_web_address(item) or (isinstance(item, dict) and "url" in item):
            raise ValueError(NO_WEB_ADDRESSES)
        keys = set(item) if isinstance(item, dict) else set()
        if keys == {"data"}:
            file_id = await self._files.save_base64(item["data"])
            saved.append(file_id)
            item, keys = {"file_id": file_id}, {"file_id"}
        if keys == {"file_id"}:
            record, file = item, await asyncio.to_thread(self._files.find, item["file_id"])
            if file is None:
                raise ValueError("There is no uploaded file with this ID.")
            path = self._host.output_path(file)
        elif keys in ({"job_id"}, {"job_id", "output"}):
            record = {"job_id": item["job_id"], "output": item.get("output", 0)}
            try:
                file, path = await self._output(str(record["job_id"]), str(record["output"]))
            except Refused as refusal:
                raise ValueError(refusal.body["message"]) from None
        else:
            raise ValueError("Send an object with file_id, data or job_id.")
        found = await asyncio.to_thread(kind_of, path)
        if found != accepted:
            raise ValueError(f"This is {_NAMES[found]}, not {_NAMES[accepted]}.")
        return record, file


def _as_list(name, given, is_list):
    if given is None:
        return []
    if is_web_address(given):
        raise Refused(400, "invalid_parameter", f"{name}: {NO_WEB_ADDRESSES}", name)
    if isinstance(given, list) != is_list:
        message = f"{name} must be a list." if is_list else f"{name} must be one file, not a list."
        raise Refused(400, "invalid_parameter", message, name)
    return given if is_list else [given]


def _count(number):
    return f"{number} file" if number == 1 else f"{number} files"
