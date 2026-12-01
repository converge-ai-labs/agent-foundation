"""Minimal JSON HTTP for provisioning and the SDK-independent smoke test."""

import json
import ssl
from http.cookiejar import CookieJar
from urllib.error import HTTPError
from urllib.request import HTTPCookieProcessor, HTTPRedirectHandler, HTTPSHandler, ProxyHandler, Request, build_opener


class UnexpectedStatus(Exception):
    pass


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class Client:
    def __init__(self, url: str, ca: str):
        self.url = url.rstrip("/")
        self.cookies = CookieJar()
        self.headers: dict[str, str] = {}
        self.opener = build_opener(
            ProxyHandler({}),
            NoRedirect(),
            HTTPCookieProcessor(self.cookies),
            HTTPSHandler(context=ssl.create_default_context(cafile=ca)),
        )

    def request(
        self,
        method: str,
        path: str,
        status: int = 200,
        *,
        body: dict | None = None,
        headers: dict | None = None,
        timeout: float = 5,
    ):
        request = Request(self.url + path, method=method, headers={**self.headers, **(headers or {})})
        if body is not None:
            request.data = json.dumps(body).encode()
            request.add_header("Content-Type", "application/json")
        try:
            with self.opener.open(request, timeout=timeout) as response:
                if response.status != status:
                    raise UnexpectedStatus(f"{method} {path} returned HTTP {response.status} (expected {status})")
                data = response.read()
        except HTTPError as error:
            error.close()
            if error.code == status:
                return None
            raise UnexpectedStatus(f"{method} {path} returned HTTP {error.code} (expected {status})") from None
        return json.loads(data) if data else None
