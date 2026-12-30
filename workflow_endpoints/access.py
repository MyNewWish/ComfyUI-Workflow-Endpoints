"""The optional API key."""

import asyncio
import hashlib
import hmac
import re
import secrets
from functools import wraps

from aiohttp import web

from .errors import Refused
from .requests import KeyRequest, LoginRequest, read
from .responses import PREFIX, reports_errors

# The page has to load before it can ask for the key.
OPEN_PATHS = {PREFIX, PREFIX + "/", PREFIX + "/assets/{name}", PREFIX + "/login"}

_COOKIE = "workflow_endpoints_session"
_COOKIE_AGE = 30 * 24 * 3600  # seconds
_SETTING = "api_key"


class Access:
    def __init__(self, store):
        self._store = store
        self._saved = store.setting(_SETTING)  # {salt, hash} of the key, or None
        self._accepted = None  # a quick hash of the key, once it has been checked the slow way

    @property
    def needs_key(self):
        return self._saved is not None

    def protect(self, table, routes):
        """Add the routes of a table, asking for the key on all but the open ones."""
        for route in table:
            handler = route.handler if route.path in OPEN_PATHS else self._guarded(route.handler)
            routes.route(route.method, route.path, **route.kwargs)(handler)

    def add_routes(self, routes):
        @routes.post(PREFIX + "/login")
        @reports_errors
        async def login(request):
            """Lets the page use a cookie, because images and videos can't send a header."""
            if self._saved and not await self._is_key((await read(request, LoginRequest))["key"]):
                raise Refused(401, "wrong_api_key", "This is not the API key.")
            return self._signed_in(request)

        @routes.get(PREFIX + "/admin/key")
        @reports_errors
        async def has_key(request):
            return web.json_response({"set": self.needs_key})

        @routes.put(PREFIX + "/admin/key")
        @reports_errors
        async def set_key(request):
            await self._change((await read(request, KeyRequest))["key"])
            return self._signed_in(request)

    def _guarded(self, handler):
        @wraps(handler)
        async def handle(request):
            if self._saved is None or self._has_session(request):
                return await handler(request)
            key = _key_in(request)
            if key is None:
                return _denied("api_key_required", "Send the API key in an Authorization: Bearer or X-API-Key header.")
            if not await self._is_key(key):
                return _denied("wrong_api_key", "This is not the API key.")
            return await handler(request)

        return handle

    async def _change(self, key):
        if key is None:
            saved = None
        else:
            if not re.fullmatch(r"[!-~]{8,200}", key):
                message = "Use 8 to 200 letters, digits and symbols, without spaces or accents."
                raise Refused(400, "invalid_api_key", message, "key")
            salt = secrets.token_bytes(16)
            saved = {"salt": salt.hex(), "hash": (await asyncio.to_thread(_slow_hash, key, salt)).hex()}
        await asyncio.to_thread(self._store.save_setting, _SETTING, saved)
        self._saved, self._accepted = saved, None

    async def _is_key(self, key):
        quick = hashlib.sha256(key.encode("utf-8", "surrogateescape")).digest()
        if self._accepted and hmac.compare_digest(quick, self._accepted):
            return True
        saved = self._saved
        if saved is None:
            return False
        found = await asyncio.to_thread(_slow_hash, key, bytes.fromhex(saved["salt"]))
        if not hmac.compare_digest(found, bytes.fromhex(saved["hash"])):
            return False
        if saved is self._saved:  # it may have been changed meanwhile
            self._accepted = quick
        return True

    def _signed_in(self, request):
        response = web.json_response({"set": self.needs_key})
        if self._saved:
            options = {"httponly": True, "samesite": "Strict", "secure": request.secure}
            response.set_cookie(_COOKIE, self._session(), max_age=_COOKIE_AGE, **options)
        else:
            response.del_cookie(_COOKIE)
        return response

    def _session(self):
        """Follows from the saved key, so it survives a restart and ends when the key changes."""
        return hmac.new(bytes.fromhex(self._saved["hash"]), b"page session", hashlib.sha256).hexdigest()

    def _has_session(self, request):
        return hmac.compare_digest(request.cookies.get(_COOKIE, "").encode("utf-8", "surrogateescape"), self._session().encode())


def _key_in(request):
    scheme, _, key = request.headers.get("Authorization", "").partition(" ")
    if scheme.lower() == "bearer" and key:
        return key.strip()
    return request.headers.get("X-API-Key")


def _denied(code, message):
    return web.json_response({"code": code, "message": message}, status=401, headers={"WWW-Authenticate": "Bearer"})


def _slow_hash(key, salt):
    return hashlib.scrypt(key.encode("utf-8", "surrogateescape"), salt=salt, n=2**14, r=8, p=1)
