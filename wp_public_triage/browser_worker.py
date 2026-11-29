"""Isolated Playwright worker. Not a standalone web collector.

Only the parent broker owns network access. All route requests use bounded pipes;
an unavailable namespace/sandbox returns before the first network RPC.
"""
from __future__ import annotations

import base64
import json
import math
import os
import signal
import sys
import threading
import time
from urllib.parse import urlsplit

from .browser_runtime import MAX_EVENTS, MAX_MESSAGE, MAX_RENDER_SECONDS, MAX_SCREENSHOT, RENDERER_VERSION
from .collection import utcnow


_DOM_SCRIPT = r"""() => {
  const limits = [], headings = [], images = [], broken = [];
  let elements = 0, visibleElements = 0, visibleImages = 0, canvases = 0, videos = 0, backgrounds = 0, svgs = 0;
  const visible = el => {
    const r = el.getBoundingClientRect(), s = getComputedStyle(el);
    return r.width > 0 && r.height > 0 && s.display !== 'none' && s.visibility !== 'hidden' && Number(s.opacity) !== 0;
  };
  const editorial = el => {
    for (let node = el; node; node = node.parentElement) {
      if (/^(article|pre|code|samp|kbd|blockquote|q|nav|footer)$/i.test(node.tagName)) return true;
      if (/(^|[\s_-])(testimonials?|t[ée]moignages?|comments?|quote|citation|example|syntaxhighlighter)($|[\s_-])/i.test((node.className || '') + ' ' + (node.id || ''))) return true;
    }
    return false;
  };
  const walker = document.createTreeWalker(document.documentElement || document, NodeFilter.SHOW_ELEMENT);
  let el = document.documentElement;
  while (el) {
    elements++;
    if (elements > 20000) { limits.push('dom_node_limit'); break; }
    if (!visible(el)) { el = walker.nextNode(); continue; }
    visibleElements++;
    const tag = el.tagName.toLowerCase();
    if (getComputedStyle(el).backgroundImage !== 'none') backgrounds++;
    if (tag === 'svg') svgs++;
    if (/^h[1-6]$/.test(tag)) {
      if (headings.length < 40) headings.push({tag, text:(el.innerText || '').slice(0,400), editorial:editorial(el), hidden:false});
      else if (!limits.includes('heading_limit')) limits.push('heading_limit');
    }
    if (tag === 'canvas') canvases++;
    if (tag === 'video') videos++;
    if (tag === 'img') {
      visibleImages++;
      const r = el.getBoundingClientRect();
      const info = {src:(el.currentSrc || el.src || '').slice(0,4096), width:r.width, height:r.height,
        natural_width:el.naturalWidth, complete:el.complete, in_viewport:r.bottom > 0 && r.right > 0 && r.top < innerHeight && r.left < innerWidth,
        locator:'img[' + visibleImages + ']', alt:(el.alt || '').slice(0,200)};
      if (images.length < 30) images.push(info);
      else if (!limits.includes('image_limit')) limits.push('image_limit');
      if (info.complete && !info.natural_width && broken.length < 30) broken.push(info);
    }
    el = walker.nextNode();
  }
  const text = document.body ? document.body.innerText : '';
  if (text.length > 32000) limits.push('visible_text_limit');
  return {document_url:location.href.slice(0,4096), title:document.title.slice(0,400), visible_text:text.slice(0,32000), body_text_length:text.length,
    headings, element_count:elements, visible_element_count:visibleElements, visible_image_count:visibleImages,
    canvas_count:canvases, video_count:videos, background_image_count:backgrounds, svg_count:svgs, images, broken_images:broken,
    viewport_width:innerWidth, viewport_height:innerHeight, document_width:document.documentElement ? document.documentElement.scrollWidth : 0,
    document_height:document.documentElement ? document.documentElement.scrollHeight : 0, ready_state:document.readyState,
    limits_reached:limits};
}"""


def _emit(message):
    data = json.dumps(message, ensure_ascii=True, separators=(",", ":"))
    if len(data) > MAX_MESSAGE:
        raise ValueError("Message de rendu trop grand")
    sys.stdout.write(data + "\n")
    sys.stdout.flush()


def _read():
    line = sys.stdin.buffer.readline(MAX_MESSAGE + 1)
    if len(line) > MAX_MESSAGE or not line.endswith(b"\n"):
        raise ValueError("Message parent absent ou trop grand")
    return json.loads(line)


def _render(settings):
    result = {"renderer_version": RENDERER_VERSION, "state": "unavailable", "error": None,
              "browser_version": None, "isolation": {"network_namespace": False, "chromium_sandbox": False, "broker_only": True},
              "coverage": {"complete": False, "reasons": []}, "dom": {}, "console_errors": [], "page_errors": []}
    current_namespace = os.readlink("/proc/self/ns/net")
    if os.getuid() == 0 or current_namespace == settings["parent_net_namespace"]:
        result["error"] = "Namespace réseau séparé et utilisateur non root requis"
        return result
    result["isolation"]["network_namespace"] = True
    from playwright.sync_api import sync_playwright
    engine = sync_playwright().start()
    browser = context = None
    deadline = settings.get("deadline", time.monotonic() + settings["seconds"])
    collection_deadline = settings.get("collection_deadline", deadline)
    events = 0

    def left(cap=5000):
        return max(1, min(cap, int((deadline - time.monotonic()) * 1000)))

    def policy(url, kind, method="GET"):
        nonlocal events
        if events < MAX_EVENTS:
            events += 1
            _emit({"type": "event", "url": str(url)[:4096], "method": method, "resource_type": kind})
        elif "event_limit" not in result["coverage"]["reasons"]:
            result["coverage"]["reasons"].append("event_limit")

    try:
        launch = {"chromium_sandbox": True, "headless": True, "timeout": left(15000),
                  "proxy": {"server": "http://127.0.0.1:9", "bypass": "<-loopback>"},
                  "args": ["--disable-background-networking", "--disable-quic", "--force-webrtc-ip-handling-policy=disable_non_proxied_udp"]}
        if settings.get("executable_path"):
            launch["executable_path"] = settings["executable_path"]
        browser = engine.chromium.launch(**launch)
        result["browser_version"] = browser.version
        result["isolation"]["chromium_sandbox"] = True
        context = browser.new_context(viewport={"width": 1280, "height": 900}, service_workers="block", accept_downloads=False,
                                      ignore_https_errors=False, bypass_csp=False, permissions=[], reduced_motion="reduce")
        context.set_default_timeout(5000)
        context.add_init_script("""(() => {
          for (const name of ['RTCPeerConnection','webkitRTCPeerConnection','WebTransport']) {
            try { Object.defineProperty(globalThis,name,{get:() => { console.warn('__WP_POLICY__:' + name); return undefined; },configurable:false}); } catch {}
          }
          if (navigator.serviceWorker) {
            try { Object.defineProperty(navigator.serviceWorker,'register',{value:() => {
              console.warn('__WP_POLICY__:service_worker'); return Promise.reject(new Error('Service workers blocked by inspection'));
            },writable:false,configurable:false}); } catch {}
          }
          window.open = () => { console.warn('__WP_POLICY__:popup'); return null; };
        })();""")
        main = [None]

        def route_request(route, request):
            nonlocal events
            if events >= MAX_EVENTS:
                result["coverage"]["reasons"].append("event_limit")
                route.abort("blockedbyclient")
                return
            events += 1
            try:
                is_main = request.frame == main[0].main_frame
            except Exception:
                is_main = False
            _emit({"type": "request", "url": request.url[:4096], "method": request.method,
                   "resource_type": request.resource_type, "is_main_frame": is_main,
                   "origin": urlsplit(request.url).scheme + "://" + urlsplit(request.url).netloc})
            reply = _read()
            if reply.get("abort"):
                route.abort("blockedbyclient")
            else:
                body = base64.b64decode(reply["body"], validate=True)
                route.fulfill(status=reply["status"], headers=reply.get("headers", {}), body=body)

        context.route("**/*", route_request)
        def websocket(ws):
            policy(ws.url, "websocket")
            ws.close()
        context.route_web_socket("**/*", websocket)
        page = context.new_page()
        main[0] = page

        def popup(other):
            if other != page:
                policy(other.url, "popup")
                other.close()
        context.on("page", popup)

        def console(message):
            if message.text.startswith("__WP_POLICY__:"):
                policy(page.url, message.text.split(":", 1)[-1])
            elif any(token in message.text for token in ("frame-src 'none'", "child-src 'none'", "worker-src 'none'", "form-action 'none'", "object-src 'none'")):
                policy(page.url, "content_security_policy")
            elif message.type == "error" and len(result["console_errors"]) < 30:
                result["console_errors"].append({"message": message.text[:500]})
        page.on("console", console)
        page.on("pageerror", lambda error: result["page_errors"].append({"message": str(error)[:500], "stack": str(getattr(error, "stack", ""))[:1500]}) if len(result["page_errors"]) < 30 else None)
        page.on("dialog", lambda dialog: dialog.dismiss())
        page.on("download", lambda download: download.cancel())
        page.on("frameattached", lambda frame: policy(frame.url, "frame"))
        navigation_complete = False
        try:
            navigation_timeout = max(1, min(left(40000), int((collection_deadline - time.monotonic()) * 1000)))
            page.goto(settings["url"], wait_until="domcontentloaded", timeout=navigation_timeout)
            navigation_complete = True
        except Exception as error:
            result.update(state="partial", error="Navigation interrompue (%s)" % type(error).__name__)
            result["coverage"]["reasons"].append("navigation_incomplete")
        try:
            if deadline - time.monotonic() <= 2:
                raise TimeoutError("Temps insuffisant pour échantillonnage borné")
            # A short bounded stabilization, rather than an unbounded networkidle.
            page.wait_for_timeout(min(750, left(750)))
            result["dom"] = page.evaluate(_DOM_SCRIPT)
            result["dom"]["sampled_at"] = utcnow()
            result["coverage"]["reasons"].extend(result["dom"].get("limits_reached", []))
            if result["dom"].get("ready_state") != "complete":
                result["coverage"]["reasons"].append("document_not_complete")
            document = urlsplit(result["dom"].get("document_url") or "")
            if document.scheme not in {"http", "https"} or not document.hostname:
                # A failed main request may leave Chromium on about:blank or
                # its own error page. Never attribute that PNG to the target.
                result["coverage"]["reasons"].append("main_document_not_rendered")
            else:
                screenshot = page.screenshot(type="png", full_page=False, animations="disabled", timeout=left(5000))
                if len(screenshot) <= MAX_SCREENSHOT:
                    result["screenshot_data"] = base64.b64encode(screenshot).decode("ascii")
                else:
                    result["coverage"]["reasons"].append("screenshot_limit")
            result["state"] = "observed" if navigation_complete else "partial"
        except Exception as error:
            result.update(state="partial", error="Capture interrompue (%s)" % type(error).__name__)
            result["coverage"]["reasons"].append("capture_incomplete")
    except Exception as error:
        result.update(state="unavailable", error="Initialisation navigateur impossible (%s)" % type(error).__name__)
    finally:
        if context is not None:
            context.close()
        if browser is not None:
            browser.close()
        engine.stop()
    return result


WATCHDOG_GRACE_SECONDS = 2.0


def _start_watchdog(settings):
    """Bound this isolated worker even if its broker can no longer clean up.

    Only the executable entry point arms this timer. Direct calls to ``_render``
    never acquire a process-group signal, including mocked unit-test renders.
    The runtime creates this worker as its own session/process-group leader;
    a manually invoked worker in an inherited group is refused before rendering.
    """
    if not isinstance(settings, dict):
        raise ValueError("Paramètres de rendu invalides")
    seconds = settings.get("seconds")
    if (not isinstance(seconds, (int, float)) or isinstance(seconds, bool)
            or not math.isfinite(seconds) or not 0 < seconds <= MAX_RENDER_SECONDS):
        raise ValueError("Durée navigateur entre 0 et 60 secondes requise")
    started = time.monotonic()
    deadline = settings.get("deadline", started + seconds)
    if (not isinstance(deadline, (int, float)) or isinstance(deadline, bool)
            or not math.isfinite(deadline)):
        raise ValueError("Échéance navigateur invalide")
    pid = os.getpid()
    namespace = os.readlink("/proc/self/ns/net")
    parent_namespace = settings.get("parent_net_namespace")
    if (os.getuid() == 0 or pid != os.getpgrp() or pid != os.getsid(0)
            or not isinstance(parent_namespace, str) or not parent_namespace
            or namespace == parent_namespace):
        raise ValueError("Groupe, session et namespace réseau propres requis")

    def expire():
        try:
            # Never signal an inherited or subsequently changed group. Inspect
            # only our own namespace; no process enumeration or foreign PID.
            if (os.getpid() == pid == os.getpgrp() == os.getsid(0)
                    and os.readlink("/proc/self/ns/net") == namespace):
                os.killpg(pid, signal.SIGKILL)
        except OSError:
            pass

    remaining = min(float(seconds), max(0.0, float(deadline) - started))
    watchdog = threading.Timer(remaining + WATCHDOG_GRACE_SECONDS, expire)
    watchdog.daemon = True
    watchdog.start()
    return watchdog


def main():
    watchdog = None
    try:
        try:
            settings = _read()
            watchdog = _start_watchdog(settings)
            result = _render(settings)
        except Exception as error:
            result = {"state": "unavailable", "error": "Worker indisponible (%s)" % type(error).__name__}
        _emit({"type": "result", "result": result})
    finally:
        if watchdog is not None:
            watchdog.cancel()


if __name__ == "__main__":
    main()
