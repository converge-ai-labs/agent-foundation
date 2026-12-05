#!/usr/bin/env python3
"""Opt-in synthetic native media probe (up to 22 paid requests, no Harness capabilities).

Example: uv run --locked python scripts/probe_model_media.py openai-responses:gpt-4o --live
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import sys
from array import array
from base64 import b64decode
from datetime import UTC, datetime
from io import BytesIO
from math import sin, tau
from secrets import randbelow, token_hex
from typing import Literal, TypedDict
from wave import open as open_wave

from a13n_harness.image_formats import raster_media_type, register_heif_opener
from a13n_harness.providers.model.credentials import ApiKeyCredential
from a13n_harness.providers.model.routes import ROUTES, build_api_key_model
from PIL import Image, ImageDraw, ImageFont
from pydantic import SecretStr
from pydantic_ai import Agent, BinaryContent
from pydantic_ai.exceptions import ModelFeatureUnsupportedError, ModelHTTPError, UserError
from pydantic_ai.messages import ModelMessage, ModelRequest, ModelResponse, ToolCallPart, ToolReturnPart, UserPromptPart
from pydantic_ai.models import Model

Slot = Literal["user_prompt", "tool_return"]
Status = Literal["read", "ignored", "rejected_by_adapter", "rejected_by_provider", "inconclusive"]
SLOTS: tuple[Slot, ...] = ("user_prompt", "tool_return")
FORMATS = ("PNG", "JPEG", "WEBP", "GIF", "AVIF", "BMP", "TIFF", "HEIF", "PDF", "WAV", "MP3")
_MEDIA_ERROR = re.compile(r"\b(?:media|image|audio|pdf|file|mime|format)\b", re.IGNORECASE)

# Independently decodable 8 kbps frames, without headers or bit reservoir, from
# libmp3lame encoding a 600 Hz sine and silence at 8 kHz. Concatenate in memory.
_MP3_TONE = b64decode(
    "/+MYxAALCAbNuUEAAv/wJbbQBg+D4PvUCAIHInB8H6gQBB2oEAQf8Qfgm/Lhjgmf0ghwG/hjl/d0piCmopmXGJgYAAAAAAAA/+MY"
    "xAAOwPakKYfIABJADjhsO/41EUeG3+D4dB6AL/wEkMdMKVDvP9cU7Aki/733WeGpGsW/8pjMZrU1Nid/lREFQVER7/wV/+MYxAAN"
    "gNpIAdYAAf////+sckkRqg3COwEICAMFoPAMGIVgMbINAPkY8QMdIogMKwZwMCIQwKgYAKAEDZ4hTEirQkxBTUUA/+MYxAANGNo4"
    "AAe2hP/dJL5C8KWgVAHMAIBwwFQRTA+C8MOti83A0FD2bk19lPwLzvhIMK0zG3ikvpAT//////KpiCmooAAA/+MYxAANcNo8AAe2"
    "hP/6sqdldqgRf0AgDGAgBCYH4OxiHI/nFgXQeMclU4OYVDiicBCydLXodpuCH/////9X////pTEFNRQA/+MYxAANsNZQAVYQAP//"
    "/16b9NyYYshf8TmGPAYJghAYRgxAY2C0Ac+DKgYKgSBlgDCyBYDA2BcAoAYXVmxcJwAHOGExBTUU/+MYxAAOiQakAYfAABoQYaTh"
    "t8aMNBIOG07yAiA4EgRo8C730CyDumNNPt4NahvWcp////ry+3unz3nrdVh30l3h8uBbf8mA/+MYxAAAAANIAcAAAExBTUUzLjEw"
    "MAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
)
_MP3_SILENCE = b64decode(
    "/+MYxAAAAANIAAAAAExBTUUzLjEwMAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA/+MY"
    "xAAAAANIAAAAAExBTUUzLjEwMAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA/+MYxAAA"
    "AANIAAAAAExBTUUzLjEwMAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA/+MYxAAAAANI"
    "AAAAAExBTUUzLjEwMAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA/+MYxAAAAANIAAAA"
    "AExBTUUzLjEwMAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA/+MYxAAAAANIAAAAAExB"
    "TUUzLjEwMAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA/+MYxAAAAANIAAAAAExBTUUz"
    "LjEwMAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
)


class Report(TypedDict):
    provider: str
    model: str
    transport: str
    timestamp: str
    matrix: dict[str, dict[Slot, Status]]


def _pdf(code: str) -> bytes:
    stream = f"BT /F1 28 Tf 30 100 Td ({code}) Tj ET".encode()
    objects = (
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 240 140] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Length %d >>\nstream\n%s\nendstream" % (len(stream), stream),
    )
    data, offsets = bytearray(b"%PDF-1.4\n"), []
    for index, obj in enumerate(objects, 1):
        offsets.append(len(data))
        data.extend(b"%d 0 obj\n%s\nendobj\n" % (index, obj))
    xref = len(data)
    data.extend(b"xref\n0 6\n0000000000 65535 f \n")
    for offset in offsets:
        data.extend(b"%010d 00000 n \n" % offset)
    data.extend(b"trailer\n<< /Root 1 0 R /Size 6 >>\nstartxref\n%d\n%%%%EOF\n" % xref)
    return bytes(data)


def _beep_groups(tone: bytes, gap: bytes, groups: list[int]) -> bytes:
    return gap + (gap * 3).join((tone + gap) * count for count in groups)


def fixture(kind: str) -> tuple[BinaryContent, str, str]:
    """A tiny file, its question, and the answer (which is never in the prompt)."""
    if kind in {"WAV", "MP3"}:
        groups = [1 + randbelow(4) for _ in range(5)]
        if kind == "MP3":
            media = BinaryContent(_beep_groups(_MP3_TONE, _MP3_SILENCE, groups), media_type="audio/mpeg")
        else:
            tone = array("h", (int(8000 * sin(tau * 600 * i / 8000)) for i in range(1600)))
            if sys.byteorder != "little":
                tone.byteswap()
            buffer = BytesIO()
            with open_wave(buffer, "wb") as wav:
                wav.setparams((1, 2, 8000, 0, "NONE", "not compressed"))
                wav.writeframes(_beep_groups(tone.tobytes(), bytes(3200), groups))
            media = BinaryContent(buffer.getvalue(), media_type="audio/wav")
        return (
            media,
            "Count the beeps in each of the five groups. Return five digits with no separators.",
            "".join(map(str, groups)),
        )
    code = token_hex(3)
    question = "Return only the six-character code in the file."
    if kind == "PDF":
        return BinaryContent(_pdf(code), media_type="application/pdf"), question, code
    register_heif_opener()
    buffer = BytesIO()
    with Image.new("RGB", (160, 64), "white") as image:
        ImageDraw.Draw(image).text((80, 32), code, font=ImageFont.load_default(size=34), fill="black", anchor="mm")
        image.save(buffer, format=kind)
    media_type = raster_media_type(kind)
    assert media_type is not None
    return BinaryContent(buffer.getvalue(), media_type=media_type), question, code


async def probe(
    agent: Agent[None, str], model: Model, slot: Slot, media: BinaryContent, question: str, expected: str
) -> Status:
    prompt = f"Inspect the supplied file. {question} If there is no readable file, answer NO_FILE. Do not guess."
    history: list[ModelMessage] = []
    try:
        async with asyncio.timeout(45):
            if slot == "tool_return":
                history = [
                    ModelRequest(parts=[UserPromptPart("Fetch the synthetic file.")]),
                    ModelResponse(parts=[ToolCallPart("fetch_file", {}, tool_call_id="call_probe")]),
                    ModelRequest(parts=[ToolReturnPart("fetch_file", media, tool_call_id="call_probe")]),
                ]
                # Native adapters can replace unsupported tool files with a note before sending.
                if not any(
                    isinstance(part, ToolReturnPart) and part.content == media
                    for message in model.prepare_messages(history)
                    if isinstance(message, ModelRequest)
                    for part in message.parts
                ):
                    return "rejected_by_adapter"
                result = await agent.run(prompt, message_history=history)
            else:
                result = await agent.run([prompt, media])
    except ModelFeatureUnsupportedError:
        return "rejected_by_adapter"
    except ModelHTTPError as exc:
        if exc.status_code == 415 or (exc.status_code in (400, 422) and _MEDIA_ERROR.search(str(exc.body))):
            return "rejected_by_provider"
        return "inconclusive"
    except UserError as exc:
        return "rejected_by_adapter" if _MEDIA_ERROR.search(str(exc)) else "inconclusive"
    except Exception:
        return "inconclusive"
    answer = result.output.strip().casefold()
    if answer == expected.casefold():
        return "read"
    return "ignored" if answer == "no_file" else "inconclusive"


async def run(route: str, key: str, base_url: str | None) -> Report:
    transport, _, name = route.partition(":")
    definition = ROUTES[transport]
    report: Report = {
        "provider": definition.provider_type,
        "model": name.replace(key, "[redacted]"),
        "transport": definition.model_api,
        "timestamp": datetime.now(UTC).isoformat(),
        "matrix": {},
    }
    model = await build_api_key_model(
        route, ApiKeyCredential(api_key=SecretStr(key)), base_url=base_url, http_retry=None
    )
    # A bare Pydantic AI Agent never installs ImageFilter or FileUnderstanding.
    async with model:
        agent = Agent(model, retries=0)
        for kind in FORMATS:
            report["matrix"]["HEIC" if kind == "HEIF" else kind] = {
                slot: await probe(agent, model, slot, *fixture(kind)) for slot in SLOTS
            }
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("route", help="declared Harness route and model, e.g. openai-responses:gpt-4o")
    parser.add_argument("--key-env", default="OPENAI_API_KEY", help="environment variable holding the API key")
    parser.add_argument("--base-url", help="gateway endpoint (omitted from reports)")
    parser.add_argument("--format", choices=("json", "markdown"), default="json")
    parser.add_argument("--live", action="store_true", required=True, help="authorize live provider requests")
    args = parser.parse_args()
    transport, _, model = args.route.partition(":")
    if transport not in ROUTES or not re.fullmatch(r"[\w./:@-]+", model) or "://" in model:
        parser.error("expected a declared transport and a model ID, not a URL or credential")
    key = os.getenv(args.key_env)
    if not key:
        parser.error("the API-key environment variable is unset or empty")
    try:
        report = asyncio.run(run(args.route, key, args.base_url))
    except Exception:
        parser.exit(1, "Could not complete the probe; verify the route, endpoint, and local media encoders.\n")
    if args.format == "json":
        print(json.dumps(report, indent=2))
    else:
        for field in ("provider", "model", "transport", "timestamp"):
            print(f"- {field}: `{report[field]}`")
        print("\n| Format | User prompt | Tool return |\n| --- | --- | --- |")
        for kind, cells in report["matrix"].items():
            print(f"| {kind} | {cells['user_prompt']} | {cells['tool_return']} |")


if __name__ == "__main__":
    main()
