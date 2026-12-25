"""Render the fixed synthetic desktops and measure the actual Chrome hitboxes."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from websockets.asyncio.client import ClientConnection, connect

ROOT = Path(__file__).resolve().parent
ASSETS = ROOT / "assets"
SCENES = ("saas_aurora", "ide_cyber", "kanban_pop", "approval_glass")
WIDTH, HEIGHT = 1280, 720


class CDP:
    def __init__(self, socket: ClientConnection):
        self.socket = socket
        self.id = 0

    async def call(self, method: str, **params: Any) -> dict[str, Any]:
        self.id += 1
        await self.socket.send(json.dumps({"id": self.id, "method": method, "params": params}))
        async for message in self.socket:
            reply = json.loads(message)
            if reply.get("id") != self.id:
                continue
            if "error" in reply:
                raise RuntimeError(f"{method}: {reply['error']}")
            return reply["result"]
        raise RuntimeError(f"CDP closed while waiting for {method}")

    async def evaluate(self, expression: str) -> Any:
        result = await self.call("Runtime.evaluate", expression=expression, awaitPromise=True, returnByValue=True)
        if "exceptionDetails" in result:
            raise RuntimeError(result["exceptionDetails"])
        return result["result"]["value"]


# Check multiple points on each square target for occlusion; a scroll or drop region
# may have descendants at these points but not unrelated window chrome above it.
MEASURE = """(async () => {
  await document.fonts.ready;
  return Object.fromEntries([...document.querySelectorAll('[data-target]')].map(el => {
    const {left:x, top:y, right:r, bottom:b} = el.getBoundingClientRect();
    if (x < 0 || y < 0 || r > innerWidth || b > innerHeight || r <= x || b <= y)
      throw Error(`Offscreen target ${el.dataset.target}`);
    for (const u of [0.15, 0.5, 0.85]) for (const v of [0.15, 0.5, 0.85]) {
      if (!el.contains(document.elementFromPoint(x + (r-x)*u, y + (b-y)*v)))
        throw Error(`Occluded target ${el.dataset.target}`);
    }
    if (document.querySelectorAll(`[data-target="${el.dataset.target}"]`).length !== 1)
      throw Error(`Duplicate target ${el.dataset.target}`);
    return [el.dataset.target, [x,y,r,b]];
  }));
})()"""


async def render() -> None:
    ASSETS.mkdir(exist_ok=True)
    template = (ROOT / "desktop.html").read_text()
    manifest = {}
    with TemporaryDirectory(prefix="live-bench-chrome-", ignore_cleanup_errors=True) as directory:
        process = await asyncio.create_subprocess_exec(
            "/usr/bin/google-chrome",
            "--headless",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-background-networking",
            "--disable-component-update",
            "--remote-debugging-port=0",
            f"--user-data-dir={directory}",
            "about:blank",
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            async with asyncio.timeout(30):
                port_file = Path(directory) / "DevToolsActivePort"
                while not port_file.exists():
                    await asyncio.sleep(0.05)
                port, endpoint = port_file.read_text().splitlines()
                async with connect(f"ws://127.0.0.1:{port}{endpoint}", proxy=None) as browser:
                    browser_cdp = CDP(browser)
                    target = await browser_cdp.call("Target.createTarget", url="about:blank")
                    async with connect(
                        f"ws://127.0.0.1:{port}/devtools/page/{target['targetId']}",
                        proxy=None,
                        max_size=16 * 1024 * 1024,
                    ) as page:
                        cdp = CDP(page)
                        await cdp.call(
                            "Emulation.setDeviceMetricsOverride",
                            width=WIDTH,
                            height=HEIGHT,
                            deviceScaleFactor=1,
                            mobile=False,
                        )
                        frames = await cdp.call("Page.getFrameTree")
                        frame = frames["frameTree"]["frame"]["id"]
                        for scene in SCENES:
                            html = template.replace("<!-- CONTENT -->", (ROOT / f"{scene}.html").read_text())
                            await cdp.call(
                                "Page.setDocumentContent", frameId=frame, html=html.replace("SCENE_ID", scene)
                            )
                            boxes = await cdp.evaluate(MEASURE)
                            shot = await cdp.call("Page.captureScreenshot", format="png", fromSurface=True)
                            image = base64.b64decode(shot["data"])
                            (ASSETS / f"{scene}.png").write_bytes(image)
                            manifest[scene] = {
                                "width": WIDTH,
                                "height": HEIGHT,
                                "sha256": hashlib.sha256(image).hexdigest(),
                                "targets": {
                                    name: {
                                        "pixels": box,
                                        "normalized_1000": [
                                            round(value * 1000 / (WIDTH if index % 2 == 0 else HEIGHT), 6)
                                            for index, value in enumerate(box)
                                        ],
                                    }
                                    for name, box in boxes.items()
                                },
                            }
                    await browser_cdp.call("Browser.close")
                    await process.wait()
        finally:
            if process.returncode is None:
                process.terminate()
                await process.wait()
    (ASSETS / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    asyncio.run(render())
