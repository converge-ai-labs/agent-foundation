"""Bounded HTTP acquisition of direct image, video, and audio resources."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import PurePosixPath
from urllib.parse import urljoin, urlsplit

from pydantic_ai import AudioUrl, BinaryContent, ImageUrl, VideoUrl

from a13n_harness._timeouts import context_free_timeout
from a13n_harness._urls import require_audience_safe_url
from a13n_harness.http import ProviderHttpError, bounded_response_body, outbound_tls_verify
from a13n_harness.media_types import audio_mime_for_extension, normalize_audio_media_type
from a13n_harness.providers.endpoint_policy import EndpointPolicy
from a13n_harness.providers.http_transport import EnvironmentProxyClient, GuardedHTTPTransport
from a13n_harness.toolsets.file_media import NativeInputMediaKind


def media_kind(media_type: str) -> NativeInputMediaKind:
    kind, separator, subtype = media_type.partition("/")
    if kind not in {"image", "video", "audio"} or not separator or not subtype.strip():
        raise ProviderHttpError("media_mime_invalid")
    return kind


def _infer_media_type(url: str) -> str:
    if audio_mime := audio_mime_for_extension(PurePosixPath(urlsplit(url).path).suffix):
        return audio_mime
    for url_type in (ImageUrl, VideoUrl, AudioUrl):
        try:
            return url_type(url).media_type
        except ValueError:
            continue
    raise ProviderHttpError("media_mime_invalid")


async def download_media(
    url: str,
    *,
    media_type: str | None,
    policy: EndpointPolicy,
    byte_limit: Callable[[NativeInputMediaKind, str], int],
) -> BinaryContent:
    """Authorize every hop, then bound the body for its resolved media kind."""
    require_audience_safe_url(url)
    if media_type is not None:
        media_type = normalize_audio_media_type(media_type)
        media_kind(media_type)
    verify = outbound_tls_verify()
    async with (
        context_free_timeout(120.0),
        EnvironmentProxyClient(
            GuardedHTTPTransport(policy.effective_private_network_access, verify=verify),
            verify=verify,
            timeout=30.0,
            follow_redirects=False,
        ) as client,
    ):
        endpoint = await policy.validate(url)
        for hop in range(6):
            async with client.stream("GET", endpoint) as response:
                if response.status_code in {301, 302, 303, 307, 308}:
                    location = response.headers.get("location")
                    if location is None or hop == 5:
                        raise ProviderHttpError("media_redirect_invalid")
                    target = urljoin(endpoint, location)
                    require_audience_safe_url(target)
                    if VideoUrl(target).is_youtube:
                        raise ProviderHttpError("media_redirect_invalid")
                    endpoint, _ = await policy.validate_redirect(endpoint, target)
                    continue
                response.raise_for_status()
                declared = response.headers.get("content-type", "").split(";", 1)[0].strip().lower()
                resolved = (
                    declared
                    if declared and declared not in {"application/octet-stream", "binary/octet-stream"}
                    else media_type or _infer_media_type(endpoint)
                )
                resolved = normalize_audio_media_type(resolved)
                kind = media_kind(resolved)
                data = await bounded_response_body(response, max_bytes=byte_limit(kind, resolved))
                if not data:
                    raise ProviderHttpError("media_empty")
                return BinaryContent(data=data, media_type=resolved)
    raise ProviderHttpError("media_redirect_invalid")
