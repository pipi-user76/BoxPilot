"""独立沙箱执行器。仅输出观测证据，规则判定在宿主后端进行。

运行：python inspection_worker.py inspection-input.json inspection-raw.json
依赖沙箱中的 playwright 和 Chromium；不在任务运行时下载安装。
"""

from __future__ import annotations

import ipaddress
import json
import os
import shutil
import socket
import sys
import time
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit


def clean_url(url):
    p = urlsplit(url)
    return urlunsplit((p.scheme, p.netloc, p.path, "", ""))[:1200]


def run(cfg, destination):
    from playwright.sync_api import sync_playwright

    output = {
        "views": {},
        "performance": [],
        "coverage": "仅所选目标、有限滚动范围与观察窗口；不覆盖登录和全部业务交互",
    }
    root = Path(destination).parent
    deadline = time.monotonic() + 160
    with sync_playwright() as pw:
        executable = (
            os.environ.get("INSPECTION_CHROMIUM")
            or shutil.which("chromium")
            or shutil.which("chromium-browser")
            or shutil.which("google-chrome")
        )
        browser = pw.chromium.launch(
            headless=True,
            executable_path=executable,
            args=["--no-sandbox", "--disable-dev-shm-usage"],
        )
        output["environment"] = {
            "browser": browser.version,
            "engine": "Chromium",
            "desktop": "1440x900",
            "mobile": "390x844",
            "cache": "独立上下文",
            "timezone": "UTC",
        }
        try:
            # 跨 desktop / performance 采样 / mobile 复用 DNS 校验缓存，避免重复阻塞 getaddrinfo。
            hosts = {}

            def observe(name, viewport, diagnostic=True, screenshot=None):
                if time.monotonic() > deadline:
                    raise TimeoutError("任务观测预算已用尽")
                context = browser.new_context(
                    viewport=viewport,
                    service_workers="block",
                    is_mobile=name == "mobile",
                    has_touch=name == "mobile",
                    timezone_id="UTC",
                )
                page = context.new_page()
                budget = min(
                    cfg["wait_seconds"], max(1, int((deadline - time.monotonic()) / 5))
                )
                page.set_default_timeout(budget * 1000)
                d = {
                    "viewport": viewport,
                    "console": [],
                    "network": [],
                    "redirects": [],
                }
                seen = {}
                pending = {}

                def guard(route):
                    # 拦截非必要的大体积音视频媒体流，避免 2C4G 沙箱 Chromium 被音视频缓冲拖慢或 OOM
                    if route.request.resource_type == "media":
                        route.abort()
                        return
                    p = urlsplit(route.request.url)
                    if p.scheme not in ("http", "https"):
                        route.abort()
                        return
                    try:
                        if p.username or p.password or p.port not in (None, 80, 443):
                            raise ValueError("地址不允许")
                        key = (
                            p.hostname,
                            p.port or (443 if p.scheme == "https" else 80),
                        )
                        if key not in hosts:
                            try:
                                ips = [
                                    x[4][0]
                                    for x in socket.getaddrinfo(
                                        *key, type=socket.SOCK_STREAM
                                    )
                                ]
                                hosts[key] = bool(ips) and all(
                                    ipaddress.ip_address(x).is_global
                                    or (
                                        cfg.get("trust_proxy_dns")
                                        and ipaddress.ip_address(x)
                                        in ipaddress.ip_network("198.18.0.0/15")
                                    )
                                    for x in ips
                                )
                            except OSError:
                                hosts[key] = False
                        if not hosts[key]:
                            raise ValueError("拒绝内网地址")
                        route.continue_()
                    except Exception:  # noqa: BLE001 - 拒绝无法安全校验的请求
                        route.abort()

                context.route("**/*", guard)

                def console(kind, message, source=""):
                    key = (kind, message[:1500], source)
                    if key in seen:
                        seen[key]["count"] += 1
                        return
                    if len(d["console"]) >= 200:
                        d["console_truncated"] = True
                        return
                    p = urlsplit(source)
                    entry = {
                        "kind": kind,
                        "message": message[:1500],
                        "source": clean_url(source) if source else "",
                        "origin": "同域"
                        if p.hostname == urlsplit(cfg["url"]).hostname
                        else "跨域或未知",
                        "count": 1,
                    }
                    seen[key] = entry
                    d["console"].append(entry)

                if diagnostic and "console" in cfg["checks"]:
                    page.on("pageerror", lambda e: console("pageerror", str(e)))
                    page.on(
                        "console",
                        lambda m: (
                            console("console.error", m.text, m.location.get("url", ""))
                            if m.type == "error"
                            else None
                        ),
                    )

                def request(req):
                    if len(d["network"]) >= 500:
                        d["network_truncated"] = True
                        return
                    item = {
                        "url": clean_url(req.url),
                        "type": req.resource_type,
                        "status": None,
                        "error": None,
                        "origin": "同域"
                        if urlsplit(req.url).hostname == urlsplit(cfg["url"]).hostname
                        else "跨域",
                        "started": time.monotonic(),
                    }
                    pending[req] = item
                    d["network"].append(item)

                def response(res):
                    item = pending.get(res.request)
                    if item:
                        item.update(
                            status=res.status,
                            duration_ms=round(
                                (time.monotonic() - item["started"]) * 1000, 1
                            ),
                        )
                    if (
                        res.request.is_navigation_request()
                        and res.request.frame == page.main_frame
                    ):
                        d["redirects"].append(
                            {"url": clean_url(res.url), "status": res.status}
                        )

                def failure(req):
                    item = pending.get(req)
                    if item:
                        item.update(
                            error=str(req.failure),
                            duration_ms=round(
                                (time.monotonic() - item["started"]) * 1000, 1
                            ),
                        )

                page.on("request", request)
                page.on("response", response)
                page.on("requestfailed", failure)
                start = time.monotonic()
                try:
                    res = page.goto(
                        cfg["url"], wait_until="domcontentloaded", timeout=budget * 1000
                    )
                    d.update(
                        status=res.status if res else None,
                        final_url=clean_url(page.url),
                        title=page.title(),
                    )
                    content_error = ""
                    try:
                        if cfg["selector"] and any(
                            g in cfg["checks"]
                            for g in ("content", "responsive", "performance")
                        ):
                            page.locator(cfg["selector"]).first.wait_for(
                                state="visible"
                            )
                        if cfg["expected_text"] and any(
                            g in cfg["checks"] for g in ("content", "performance")
                        ):
                            page.get_by_text(
                                cfg["expected_text"], exact=False
                            ).first.wait_for(state="visible")
                        ready_ms = round((time.monotonic() - start) * 1000, 1)
                    except Exception as exc:  # noqa: BLE001 - 执行边界将任意失败写入证据，不中止其余检查
                        ready_ms = None
                        content_error = str(exc)[:500]
                    page.wait_for_timeout(cfg["observe_seconds"] * 1000)
                    if (
                        diagnostic
                        and "images" in cfg["checks"]
                        and not cfg["first_screen_only"]
                    ):
                        for _ in range(cfg["scroll_steps"]):
                            if time.monotonic() > deadline:
                                break
                            page.evaluate("window.scrollBy(0,window.innerHeight)")
                            page.wait_for_timeout(300)
                        page.wait_for_timeout(700)
                    d["timing"] = page.evaluate(
                        """() => { const n=performance.getEntriesByType('navigation')[0];return n?{response_ms:n.responseStart,dom_ms:n.domContentLoadedEventEnd||null,load_ms:n.loadEventEnd||null}:{} }"""
                    )
                    d["timing"]["ready_ms"] = ready_ms
                    if diagnostic:

                        def safe_eval(expression):
                            try:
                                return page.evaluate(expression, cfg)
                            except Exception as exc:  # noqa: BLE001 - 执行边界将任意失败写入证据，不中止其余检查
                                return {
                                    "error": f"{type(exc).__name__}: {str(exc)[:300]}"
                                }

                        d["content"] = safe_eval(
                            """cfg=>{const visible=e=>!!e&&e.getBoundingClientRect().width>0&&e.getBoundingClientRect().height>0&&getComputedStyle(e).visibility!=='hidden'&&getComputedStyle(e).display!=='none';const main=document.querySelector('main,article,[role="main"]')||document.body;const text=main?.innerText||'';let el=null;try{el=cfg.selector?document.querySelector(cfg.selector):null}catch(e){return {error:'关键区域定位规则无效'}};return {text_length:text.trim().length,text_sample:text.slice(0,1500),visible_count:main?[main,...main.querySelectorAll('*')].filter(visible).length:0,selector_visible:visible(el),expected_found:!!cfg.expected_text&&text.includes(cfg.expected_text),forbidden_found:!!cfg.forbidden_text&&text.includes(cfg.forbidden_text),error_hint:/internal server error|service unavailable|服务器内部错误|页面不存在|^loading[. ]*$|^加载中[。 .]*$/i.test(text.slice(0,500))}}"""
                        )
                        if content_error:
                            d["content"]["wait_error"] = content_error
                        d["images"] = safe_eval(
                            """cfg=>{const images=[...document.images];return {truncated:images.length>500,items:images.slice(0,500).filter(i=>{const r=i.getBoundingClientRect();return r.width>0&&r.height>0&&!cfg.ignore_images.split('\\n').filter(Boolean).some(s=>(i.currentSrc||i.src).includes(s))}).map(i=>{const r=i.getBoundingClientRect(),hit=r.top<innerHeight&&r.bottom>0;return {url:(i.currentSrc||i.src).split('?')[0],alt:i.alt.slice(0,120),top:r.top+scrollY,state:cfg.first_screen_only&&!hit?'unobserved':!hit&&i.loading==='lazy'&&!i.complete?'unobserved':!i.complete?'timeout':i.naturalWidth>0?'loaded':'failed'}})}}"""
                        )
                        page.evaluate("window.scrollTo(0,0)")
                        d["layout"] = safe_eval(
                            """cfg=>{let key=null;try{key=cfg.selector?document.querySelector(cfg.selector):null}catch(e){}const elements=[...document.body.querySelectorAll('*')].filter(e=>{try{return !cfg.layout_ignore||!e.matches(cfg.layout_ignore)}catch(x){return true}});const overflow=elements.filter(e=>{let r=e.getBoundingClientRect();return r.width>0&&(r.right>innerWidth+2||r.left < -2)&&getComputedStyle(e).position!=='fixed'}).slice(0,30).map(e=>({tag:e.tagName,id:e.id.slice(0,100),class:e.className?.toString().slice(0,100)}));let r=key?.getBoundingClientRect(),occluded=false;if(r&&r.width&&r.height&&r.top<innerHeight&&r.bottom>0){let x=Math.min(innerWidth-1,Math.max(0,r.x+r.width/2)),y=Math.min(innerHeight-1,Math.max(0,r.y+r.height/2)),hit=document.elementFromPoint(x,y);occluded=!!hit&&!key.contains(hit)&&hit!==key}return {overflow,occluded,key_missing:!!cfg.selector&&(!r||!r.width||!r.height),document_width:document.documentElement.scrollWidth,viewport_width:innerWidth}}"""
                        )
                        if screenshot:
                            try:
                                page.screenshot(
                                    path=str(root / screenshot),
                                    full_page=False,
                                    timeout=10000,
                                )
                                d["screenshot"] = screenshot
                            except Exception as exc:  # noqa: BLE001 - 执行边界将任意失败写入证据，不中止其余检查
                                d["screenshot_error"] = str(exc)[:300]
                except Exception as exc:  # noqa: BLE001 - 执行边界将任意失败写入证据，不中止其余检查
                    d["navigation_error"] = f"{type(exc).__name__}: {str(exc)[:700]}"
                    if screenshot:
                        try:
                            page.screenshot(path=str(root / screenshot), timeout=3000)
                            d["screenshot"] = screenshot
                        except Exception as exc:  # noqa: BLE001 - 执行边界将任意失败写入证据，不中止其余检查
                            d["screenshot_error"] = str(exc)[:300]
                finally:
                    for item in d["network"]:
                        item.pop("started", None)
                        if item["status"] is None and not item["error"]:
                            item["error"] = "观察结束时请求尚未完成"
                    try:
                        context.unroute("**/*")
                    except Exception:  # noqa: BLE001 - 关闭前解绑路由防止残留回调竞争
                        pass
                    context.close()
                return d

            desktop = observe(
                "desktop", {"width": 1440, "height": 900}, True, "page.png"
            )
            output["views"]["desktop"] = desktop
            if "performance" in cfg["checks"]:
                output["performance"].append(desktop.get("timing", {}))
                for _ in range(cfg["samples"] - 1):
                    try:
                        output["performance"].append(
                            observe(
                                "desktop", {"width": 1440, "height": 900}, False
                            ).get("timing", {})
                        )
                    except Exception as exc:  # noqa: BLE001 - 执行边界将任意失败写入证据，不中止其余检查
                        output["performance"].append({"error": str(exc)[:300]})
            if "responsive" in cfg["checks"]:
                try:
                    output["views"]["mobile"] = observe(
                        "mobile", {"width": 390, "height": 844}, True, "mobile.png"
                    )
                except Exception as exc:  # noqa: BLE001 - 执行边界将任意失败写入证据，不中止其余检查
                    output["views"]["mobile"] = {"navigation_error": str(exc)[:300]}
        except Exception as exc:  # noqa: BLE001 - 执行边界将任意失败写入证据，不中止其余检查
            output["error"] = f"{type(exc).__name__}: {str(exc)[:700]}"
        finally:
            browser.close()
    return output


if __name__ == "__main__":
    cfg = json.loads(Path(sys.argv[1]).read_text(encoding="utf8"))
    try:
        result = run(cfg, sys.argv[2])
    except Exception as exc:  # noqa: BLE001 - 执行边界将任意失败写入证据，不中止其余检查
        result = {
            "error": f"浏览器检查执行器不可用：{type(exc).__name__}: {str(exc)[:700]}",
            "views": {},
        }
    Path(sys.argv[2]).write_text(
        json.dumps(result, ensure_ascii=False), encoding="utf8"
    )
