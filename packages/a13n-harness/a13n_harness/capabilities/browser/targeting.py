"""Hit testing and coordinate projection along a Chromium frame path."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, NamedTuple

from . import BrowserError
from .cdp import PointerPoint
from .dom import INERT, SCROLL_INTO_VIEW
from .snapshot import field_text

if TYPE_CHECKING:
    from .cdp import Chromium, Frame, Page


_HIT_TEST = """
    const parent=n=>n.parentElement||n.getRootNode()?.host;
    function test(element,x,y){
        let hit=element.ownerDocument.elementFromPoint(x,y);
        while(hit?.shadowRoot){const inner=hit.shadowRoot.elementFromPoint(x,y);if(!inner||inner===hit)break;hit=inner;}
        for(let n=hit;n;n=parent(n)){if(n===element)return null;}
        if(!hit)return {reason:'hidden'};
        let label=hit.getAttribute('aria-label');
        if(label===null&&!hit.matches('input,textarea,select,[contenteditable]')&&!hit.isContentEditable){
            label='';
            for(const node of hit.childNodes){
                if(node.nodeType!==3)continue;
                if(label)label+=' ';
                label+=node.textContent.slice(0,80-label.length);
                if(label.length>=80)break;
            }
            label=label.trim();
        }
        return {reason:'covered',blocker:[hit.localName,hit.getAttribute('role'),label]
            .map(value=>(value||'').slice(0,80))};
    }
    function unavailable(element){
        if(!element.isConnected)return 'detached';
        if(element.matches(':disabled')||element.getAttribute('aria-disabled')==='true')return 'disabled';
        if(INERT(element))return 'inert';
        if(!element.checkVisibility({visibilityProperty:true}))return 'hidden';
    }
""".replace("INERT", f"({INERT})")

_LOCAL_POINTS = """function(fixed){
    HIT_TEST
    const reason=unavailable(this);
    if(reason)return {reason};
    const win=this.ownerDocument.defaultView, points=[];
    let failure={reason:'hidden'};
    function candidate(element,x,y){
        if(!Number.isFinite(x)||!Number.isFinite(y)){failure={reason:'unsupported geometry'};return;}
        const missed=test(element,x,y);
        if(!missed)points.push([x,y]);
        else if(missed.blocker)failure=missed;
    }
    if(fixed){candidate(this,...fixed);}
    else for(const r of this.getClientRects()){
        const left=Math.max(0,r.left),right=Math.min(win.innerWidth,r.right);
        const top=Math.max(0,r.top),bottom=Math.min(win.innerHeight,r.bottom);
        if(right<=left||bottom<=top)continue;
        for(const [fx,fy] of [[.5,.5],[.2,.5],[.8,.5],[.5,.2],[.5,.8]]){
            candidate(this,left+(right-left)*fx,top+(bottom-top)*fy);
        }
        if(points.length)break;
    }
    return points.length?{points}:failure;
}""".replace("HIT_TEST", _HIT_TEST)

_PROJECT = """function(points){
    HIT_TEST
    const reason=unavailable(this);
    if(reason)return {reason};
    const invalid={reason:'unsupported geometry'};
    const r=this.getBoundingClientRect(), style=getComputedStyle(this);
    if(!this.offsetWidth||!this.offsetHeight||!r.width||!r.height)return invalid;
    for(let a=this;a;a=parent(a)){
        const {transform,scale,rotate,perspective}=getComputedStyle(a);
        const t=new DOMMatrix(transform==='none'?undefined:transform);
        if(t.a<=0||t.d<=0||t.b||t.c||!t.is2D||perspective!=='none'||
            (rotate!=='none'&&rotate!=='0deg')||
            (scale!=='none'&&scale.split(' ').some(axis=>parseFloat(axis)<=0)))return invalid;
    }
    const left=this.clientLeft+parseFloat(style.paddingLeft), top=this.clientTop+parseFloat(style.paddingTop);
    let failure={reason:'hidden'};
    const projected=[];
    for(const [index,x,y] of points){
        const px=r.left+(left+x)*r.width/this.offsetWidth, py=r.top+(top+y)*r.height/this.offsetHeight;
        if(!Number.isFinite(px)||!Number.isFinite(py))return invalid;
        const missed=test(this,px,py);
        if(!missed)projected.push([index,px,py]);
        else if(missed.blocker)failure=missed;
    }
    return projected.length?{points:projected}:failure;
}""".replace("HIT_TEST", _HIT_TEST)


class HitFailure(NamedTuple):
    frame: Frame
    backend: int
    result: dict

    def error(self) -> BrowserError:
        reason = self.result.get("reason", "unsupported geometry")
        blocker = ", ".join(field_text(value, 80) for value in self.result.get("blocker", ()) if value)
        return BrowserError(f"Pointer target is {reason}." + (f" Blocker: {blocker}." if blocker else ""))


async def _settle_owner(browser: Chromium, page: Page, frame: Frame, identity: str) -> None:
    # Background renderers throttle timers. Poll owner geometry from the Host.
    previous, stable = None, 0
    deadline = asyncio.get_running_loop().time() + 0.5
    while asyncio.get_running_loop().time() < deadline:
        await asyncio.sleep(0.02)
        current = await browser.call_on(
            page, frame, identity, "function(){const r=this.getBoundingClientRect();return [r.x,r.y,r.width,r.height];}"
        )
        stable = stable + 1 if current is not None and current == previous else 0
        previous = current
        if stable >= 2:
            return
    raise BrowserError("Iframe geometry did not settle. Observe again; no click sent.")


async def _project(browser: Chromium, page: Page, frame: Frame, points: list, *, scroll: bool) -> tuple | HitFailure:
    # Keep candidate indices and renderer-local coordinates through ancestor hit testing.
    candidates = [(index, x, y) for index, (x, y) in enumerate(points)]
    renderer, input_candidates = None, {}
    seen = set()
    while frame.parent:
        if frame.identity in seen or frame.parent not in page.frames:
            raise BrowserError("Frame ancestry changed. Observe again.")
        seen.add(frame.identity)
        parent = page.frames[frame.parent]
        if renderer is None and parent.session != frame.session:
            renderer = frame
            input_candidates = {index: (x, y) for index, x, y in candidates}
        owner = await browser.send_page(page, "DOM.getFrameOwner", {"frameId": frame.identity}, frame=parent)
        backend = owner["backendNodeId"]
        async with browser.object_for(page, parent, backend) as identity:
            if scroll:
                await browser.call_on(page, parent, identity, SCROLL_INTO_VIEW, "nearest")
                await _settle_owner(browser, page, parent, identity)
            result = await browser.call_on(page, parent, identity, _PROJECT, candidates)
        if not isinstance(result, dict) or not result.get("points"):
            return HitFailure(parent, backend, result or {})
        candidates = result["points"]
        frame = parent
    index, root_x, root_y = candidates[0]
    x, y = input_candidates[index] if renderer else (root_x, root_y)
    return points[index], PointerPoint(renderer or frame, x, y, root_x, root_y)


async def hit_path(
    browser: Chromium,
    page: Page,
    frame: Frame,
    backend: int,
    identity: str,
    *,
    fixed: list | None = None,
    scroll: bool = False,
) -> tuple | HitFailure:
    result = await browser.call_on(page, frame, identity, _LOCAL_POINTS, fixed)
    if not isinstance(result, dict) or not result.get("points"):
        return HitFailure(frame, backend, result or {})
    return await _project(browser, page, frame, result["points"], scroll=scroll)


async def pointer_position(
    browser: Chromium, page: Page, frame: Frame, backend: int, identity: str, *, recover: bool
) -> tuple:
    await browser.call_on(page, frame, identity, SCROLL_INTO_VIEW, "nearest")
    await browser.settle_rendering(page, frame)
    position = await hit_path(browser, page, frame, backend, identity, scroll=True)
    if recover and isinstance(position, HitFailure) and position.result.get("reason") == "covered":
        if position.frame == frame and position.backend == backend:
            await browser.call_on(page, frame, identity, SCROLL_INTO_VIEW, "center")
        else:
            async with browser.object_for(page, position.frame, position.backend) as owner:
                await browser.call_on(page, position.frame, owner, SCROLL_INTO_VIEW, "center")
                await _settle_owner(browser, page, position.frame, owner)
        await browser.settle_rendering(page, position.frame)
        position = await hit_path(browser, page, frame, backend, identity)
    if isinstance(position, HitFailure):
        raise position.error()
    return position
