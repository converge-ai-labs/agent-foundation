"""GitHub resource recognition, Host credentials, and artifact observations."""

from __future__ import annotations

import os
import re
import shutil
from collections import OrderedDict
from dataclasses import dataclass
from subprocess import DEVNULL
from time import monotonic
from typing import Literal
from urllib.parse import SplitResult

import httpx2
from anyio import Lock, fail_after, run_process

from a13n_harness_ui.thread_link_models import LinkArtifactView

_TTL = 60
_PATH = re.compile(r"/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)/(pull|issues|discussions)/([1-9][0-9]{0,9})(?:/.*)?")
_HOST = re.compile(r"[a-z0-9](?:[a-z0-9.-]*[a-z0-9])?\.[a-z0-9]+")
_DISCUSSION = """
query($owner: String!, $repo: String!, $number: Int!) {
  repository(owner: $owner, name: $repo) {
    discussion(number: $number) { title closed answerChosenAt }
  }
}
"""
_TOKEN_ENV = {"GH_TOKEN", "GITHUB_TOKEN", "GH_ENTERPRISE_TOKEN", "GITHUB_ENTERPRISE_TOKEN"}
_KIND: dict[str, Literal["pr", "issue", "discussion"]] = {"pull": "pr", "issues": "issue", "discussions": "discussion"}


def known_host(host: str) -> bool:
    return host in {"github.com", "github.localhost"} or host.endswith((".github.com", ".github.localhost", ".ghe.com"))


@dataclass(frozen=True, slots=True)
class Resource:
    host: str
    owner: str
    repo: str
    kind: Literal["pr", "issue", "discussion"]
    number: int

    @classmethod
    def parse(cls, parts: SplitResult) -> Resource | None:
        host = parts.hostname
        match = _PATH.fullmatch(parts.path)
        if host is None or not _HOST.fullmatch(host) or parts.port is not None or not match:
            return None
        owner, repo, kind, number = match.groups()
        # gh can return its canonical host's stored credentials for aliases.
        if known_host(host) and host != "github.com" and not (host.endswith(".ghe.com") and host.count(".") == 2):
            return None
        if owner in {".", ".."} or repo in {".", ".."}:
            return None
        return cls(host, owner, repo, _KIND[kind], int(number))

    @property
    def public(self) -> bool:
        return self.host == "github.com"

    @property
    def canonical_cloud(self) -> bool:
        return self.public or self.host.endswith(".ghe.com")

    def artifact(self) -> LinkArtifactView:
        return LinkArtifactView(
            provider="github", kind=self.kind, project_label=f"{self.owner}/{self.repo}", number=self.number
        )


async def _host_token(host: str) -> str | None:
    gh = shutil.which("gh")
    if gh is None:
        return None
    # Generic Enterprise environment tokens are not bound to the requested host.
    environment = {key: value for key, value in os.environ.items() if key.upper() not in _TOKEN_ENV}
    try:
        with fail_after(3):
            result = await run_process(
                [gh, "auth", "token", "--hostname", host], env=environment, stderr=DEVNULL, check=False
            )
        return result.stdout.decode("utf-8").strip() or None if result.returncode == 0 else None
    except (OSError, TimeoutError, UnicodeError):
        return None


@dataclass(slots=True)
class _Token:
    expires: float = 0
    value: str | None = None


class Credentials:
    def __init__(self, *, share_computer: bool) -> None:
        self._share_computer = share_computer
        self._tokens: OrderedDict[str, _Token] = OrderedDict()
        self._lock = Lock()

    async def token(self, host: str) -> str | None:
        if host == "github.com" and (token := os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")):
            return token
        if not self._share_computer:
            return None
        async with self._lock:
            if (cached := self._tokens.get(host)) is not None and monotonic() < cached.expires:
                self._tokens.move_to_end(host)
                return cached.value
            entry = self._tokens[host] = _Token()
            self._tokens.move_to_end(host)
            if len(self._tokens) > 64:
                self._tokens.popitem(last=False)
            token = await _host_token(host)
            # A concurrent 401 can evict the slot during the lookup.
            if self._tokens.get(host) is not entry:
                return None
            entry.value, entry.expires = token, monotonic() + _TTL
            return token

    def evict(self, host: str) -> None:
        self._tokens.pop(host, None)


async def fetch(client: httpx2.AsyncClient, resource: Resource, token: str | None) -> LinkArtifactView:
    headers = {"Accept": "application/vnd.github+json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    cloud = resource.public or resource.host.endswith(".ghe.com")
    host = f"api.{resource.host}" if cloud else resource.host
    base = f"https://{host}" if cloud else f"https://{host}/api/v3"
    if resource.kind == "discussion":
        graphql = f"{base}/graphql" if cloud else f"https://{host}/api/graphql"
        request = httpx2.Request(
            "POST",
            graphql,
            headers=headers,
            json={
                "query": _DISCUSSION,
                "variables": {"owner": resource.owner, "repo": resource.repo, "number": resource.number},
            },
        )
    else:
        collection = "pulls" if resource.kind == "pr" else "issues"
        request = httpx2.Request(
            "GET", f"{base}/repos/{resource.owner}/{resource.repo}/{collection}/{resource.number}", headers=headers
        )
    # The shared client's response cookies are not artifact credentials.
    response = await client.send(request)
    response.raise_for_status()
    data = response.json()
    if resource.kind == "discussion":
        data = data["data"]["repository"]["discussion"]
    title = data["title"]
    if not isinstance(title, str):
        raise TypeError("Expected title")
    if resource.kind == "discussion":
        status = "answered" if data.get("answerChosenAt") else "closed" if data.get("closed") else "open"
    elif resource.kind == "pr" and data.get("merged"):
        status = "merged"
    elif data.get("state") == "closed":
        status = "closed"
    elif resource.kind == "pr" and data.get("draft"):
        status = "draft"
    else:
        status = "open"
    return LinkArtifactView(
        provider="github",
        kind=resource.kind,
        project_label=f"{resource.owner}/{resource.repo}",
        number=resource.number,
        status=status,
        title=title,
    )
