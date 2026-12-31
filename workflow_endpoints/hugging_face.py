"""The user's access to Hugging Face: the token, and which models still need a licence."""

import asyncio
import logging
import os
import re
from urllib.parse import urlsplit

import aiohttp
from aiohttp import web
from yarl import URL

from .errors import Refused, explain
from .requests import TokenRequest, read
from .responses import PREFIX, reports_errors

log = logging.getLogger("workflow_endpoints")

HUGGING_FACE = "https://huggingface.co"

_TIMEOUT = aiohttp.ClientTimeout(total=15)


class HuggingFace:
    """A token pasted on the page overrides HF_TOKEN. It is only kept in memory, so a restart of ComfyUI forgets it.

    No token is ever sent back to the page, logged or saved.
    """

    def __init__(self, address):
        self.address = URL(address)
        self._pasted = None
        self._forget_access()

    def headers(self):
        """What to send to Hugging Face, and to no other host."""
        return _headers(self._pasted or _from_environment())

    def note_answer(self, link, response):
        """Remember from an answer whether the licence of a file's repository still has to be accepted."""
        page = repository_page(link)
        if response.status in (401, 403) and response.headers.get("X-Error-Code") == "GatedRepo":
            self._locked.add(page)
        elif response.status < 400:
            self._locked.discard(page)
            self._open.add(page)

    def unsure_about(self, links):
        """One link of each repository that this token isn't known to open."""
        by_page = {repository_page(link): link for link in links}
        return [link for page, link in by_page.items() if page not in self._open]

    def licence_pages(self, links):
        return [page for page in dict.fromkeys(map(repository_page, links)) if page in self._locked]

    def _forget_access(self):
        """What one token opens says nothing about another."""
        self._locked, self._open = set(), set()  # pages of repositories

    def add_routes(self, routes):
        @routes.get(PREFIX + "/admin/token")
        @reports_errors
        async def describe_token(request):
            return web.json_response(await self._describe())

        @routes.put(PREFIX + "/admin/token")
        @reports_errors
        async def set_token(request):
            token = (await read(request, TokenRequest))["token"]
            return web.json_response(await self._change(token))

    async def _describe(self):
        token = self._pasted or _from_environment()
        state, account = await self._check(token) if token else (None, None)
        return self._description(state, account)

    async def _change(self, token):
        if token is None:
            self._pasted = None
            self._forget_access()
            return await self._describe()
        token = token.strip()
        if not re.fullmatch(r"[!-~]{1,500}", token):
            raise Refused(400, "invalid_token", "This is not a Hugging Face token. Copy it again, without spaces.", "token")
        state, account = await self._check(token)
        if state == "rejected":
            raise Refused(400, "token_rejected", "Hugging Face doesn't accept this token. Copy it again, or create a new one.", "token")
        self._pasted = token
        self._forget_access()
        return self._description(state, account)

    def _description(self, state, account):
        in_environment = bool(_from_environment())
        source = "page" if self._pasted else "environment" if in_environment else None
        return {"source": source, "in_environment": in_environment, "state": state, "account": account}

    async def _check(self, token):
        """Whether Hugging Face accepts the token, and the name of its account."""
        try:
            async with aiohttp.ClientSession(timeout=_TIMEOUT, trust_env=True) as session:
                url = self.address.join(URL("/api/whoami-v2"))
                async with session.get(url, headers=_headers(token), allow_redirects=False) as response:
                    if response.status == 401:
                        return "rejected", None
                    if response.status == 200:
                        return "accepted", (await response.json()).get("name")
                    log.info("Can't check the Hugging Face token: status %d", response.status)
        except (aiohttp.ClientError, asyncio.TimeoutError, ValueError) as error:
            log.info("Can't check the Hugging Face token: %a", explain(error))
        return "unknown", None


def repository_page(link):
    """The page of the model a file belongs to, where its licence can be accepted."""
    return HUGGING_FACE + "/".join(urlsplit(link).path.split("/")[:3])


def _from_environment():
    return os.environ.get("HF_TOKEN", "").strip()


def _headers(token):
    return {"Authorization": f"Bearer {token}"} if token else {}
