"""KLYP STUDIO web server. Run with:  python -m studio.server

Public pages:  /  /login  /signup          The app:  /app  (signed-in users only)
Everything under /api, /media and /oauth needs a session, except /api/auth/* and /api/public."""
import contextlib
import hashlib
import hmac
import ipaddress
import json
import math
import os
import re
import shutil
import threading
import time
import traceback
from pathlib import Path
from urllib.parse import quote, urlparse

import sqlalchemy as sa
import uvicorn
from fastapi import Body, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response

from . import admin as admins
from . import campaigns, compliance, diagnostics, discover, mobile
from . import account, load, updates
from . import (accounts, ai, alerts, auth, brain, config, creators, ctx, db, jobs, live, media, posting,
               profiles, render, safe, templates, transcribe, usage)

from . import tools as _tools  # noqa: E402


def _quiet(fn):
    try:
        fn()
    except Exception as e:  # noqa: BLE001 - said again, in plain words, when a video needs it
        print(f"  {e}", flush=True)


app = FastAPI(title="KLYP STUDIO", docs_url=None, redoc_url=None, openapi_url=None)
WEB = config.ROOT / "web"
OPEN = ("/api/auth/", "/pub/", "/api/public", "/api/mobile/pair/redeem", "/api/app/shutdown", "/auth/google/", "/auth/verify", "/brand/", "/assets/", "/webhooks/meta/", "/healthz", "/favicon.ico", "/robots.txt", "/sitemap.xml", "/manifest.json", "/manifest.webmanifest")
PAGES = {"/": "landing.html", "/login": "auth.html", "/signup": "auth.html", "/reset": "reset.html",
         "/privacy": "legal.html", "/terms": "legal.html", "/acceptable-use": "legal.html",
         "/data-deletion": "legal.html"}
VIDEO_TYPES = {".mp4", ".mov", ".mkv", ".webm", ".m4v", ".ts", ".flv"}
CSP = ("default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
       "font-src 'self' https://fonts.gstatic.com; img-src 'self' data: blob:; media-src 'self' blob:; connect-src 'self'; "
       "frame-src https://player.twitch.tv https://www.youtube-nocookie.com https://player.kick.com; "
       "frame-ancestors 'none'; base-uri 'self'; form-action 'self' https://accounts.google.com")


BOOT = f"{int(time.time()) % 100000:x}"     # part of every sync token, so pages reload their data after a restart


@app.exception_handler(Exception)
async def _unhandled_exception_handler(request: Request, exc: Exception):
    path = request.url.path if request.url else ""
    diagnostics.record_error(
        endpoint=path,
        method=request.method,
        err=exc,
        stage="http_request",
        context={"query": str(request.url.query or "")[:200] if request.url else ""},
    )
    return JSONResponse(
        status_code=500,
        content={
            "detail": f"Backend error on {request.method} {path}: {type(exc).__name__}",
            "error_type": type(exc).__name__,
            "endpoint": path,
        },
        headers={"Cache-Control": "private, no-store"},
    )


@app.on_event("startup")
async def _more_threads():
    import anyio.to_thread
    anyio.to_thread.current_default_thread_limiter().total_tokens = int(config.env("PEAKCUT_REQUEST_THREADS", "64"))


def _tell_release():
    """Every account that existed before this start gets one bell notice about the new release (once: its ref is
    the release). Pages opened before the update show it too, as their usual notice pop-up, and its link reloads
    the page onto the new version."""
    from . import notices
    time.sleep(20)
    try:
        with db.engine.connect() as c:
            ids = [r[0] for r in c.execute(sa.select(db.users.c.id).where(db.users.c.disabled == sa.false(), db.users.c.created_at < STARTED))]
        for uid in ids:
            notices.add(uid, "update", "KLYP STUDIO has been updated", "Tap to see what's new.", "/whats-new", ref="release:" + config.RELEASE)
    except Exception:  # noqa: BLE001
        traceback.print_exc()


STARTED = time.time()


@app.get("/whats-new")
def whats_new_page():
    """A full page load onto the new version, then its updates (a page from before the update follows this link)."""
    return RedirectResponse("/app/updates", 303)


@app.on_event("startup")
def _startup():
    db.init()
    if config.RELEASE_NOTICE:
        threading.Thread(target=_tell_release, daemon=True).start()
    for f in (config.TMP_DIR / "uploads").glob("*"):      # uploads cut short by a restart
        try:
            f.unlink()
        except OSError:
            pass
    render.install_fonts()
    if _tools.missing():
        print("\n  " + _tools.HELP + "\n", flush=True)
    if not transcribe.REMOTE and config.env("PEAKCUT_FETCH_MODEL", "1") != "0":     # the speech model: fetched now, in the background, if it was never downloaded
        from . import fetch_model
        threading.Thread(target=lambda: _quiet(fetch_model.ensure), daemon=True).start()
    jobs.start()
    live.start()
    posting.start()
    from . import storage as _storage
    _storage.start_scheduler()
    updates.start(idle=_nothing_running)   # looks for a newer KLYP STUDIO every minute, in the background
    import sys as _sys_mod
    if ("unittest" not in _sys_mod.modules and "pytest" not in _sys_mod.modules) or config.env("PEAKCUT_WARMUP", "0") == "1":
        discover.warm_up()
    def _warm_gpu():
        try:
            from . import engine_transcribe, performance
            caps = performance.probe_capabilities()
            print(f"  [KLYP STUDIO] GPU/CUDA: ready={caps.get('cuda_ready')} | encoder={caps.get('active_video_encoder')} | {caps.get('cuda_reason')}", flush=True)
            if config.env("PEAKCUT_FETCH_MODEL", "1") == "0":
                return
            if ("unittest" in _sys_mod.modules or "pytest" in _sys_mod.modules) and config.env("PEAKCUT_WARMUP", "0") != "1":
                return
            cfg = engine_transcribe.get_transcription_settings()
            if cfg.get("engine", "whisper").lower() == "whisper" and performance.mode() not in ("battery_saver", "efficiency"):
                eff_sz = engine_transcribe.resolve_best_model_size(cfg.get("model_size", "auto"))
                if caps.get("cuda_ready") and engine_transcribe._whisper_model_dirs(eff_sz):
                    engine_transcribe.get_whisper_model(
                        cfg.get("model_size", "auto"),
                        cfg.get("compute_type", "int8_float16"),
                    )
        except Exception as e:
            diagnostics.record_error(endpoint="startup", method="INTERNAL", err=e, stage="gpu_warmup")
    threading.Thread(target=_warm_gpu, daemon=True, name="gpu_warmup").start()
    print(f"  [KLYP STUDIO] Backend initialized | Data: {config.DATA_DIR} | Ready on {config.PUBLIC_URL}", flush=True)


# ================================================================ the gate: who is asking, and are they allowed
_MOBILE_ORIGINS = {"capacitor://localhost", "http://localhost", "https://localhost", "ionic://localhost"}


class Gate:
    """Runs before every request: finds the signed-in user (cookie or paired mobile bearer token),
    blocks what needs sign-in, blocks cross-site browser form posts, caps upload size and adds security headers."""

    def __init__(self, app):
        self.inner = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.inner(scope, receive, send)
        req = Request(scope)
        path, method = scope["path"], scope["method"]
        req_origin = (req.headers.get("origin") or "").rstrip("/")
        authz = req.headers.get("authorization") or ""
        bearer = authz[7:].strip() if authz.lower().startswith("bearer ") else ""
        mobile_origin = req_origin.lower() in _MOBILE_ORIGINS

        if method == "OPTIONS":
            allow_orig = req_origin if (mobile_origin or _own_address(req.headers.get("host", ""))) and req_origin else ""
            hdrs = {"Access-Control-Allow-Methods": "GET, POST, PUT, PATCH, DELETE, OPTIONS",
                    "Access-Control-Allow-Headers": "Authorization, Content-Type",
                    "Access-Control-Max-Age": "600",
                    "Vary": "Origin"}
            if allow_orig:
                hdrs["Access-Control-Allow-Origin"] = allow_orig
            resp = Response(status_code=204, headers=hdrs)
            return await resp(scope, receive, send)

        async def deny(status, msg, redirect=None):
            no_keep = {"Cache-Control": "private, no-store"}      # never kept by a browser or CDN
            if mobile_origin and req_origin:
                no_keep["Access-Control-Allow-Origin"] = req_origin
                no_keep["Vary"] = "Origin"
            resp = RedirectResponse(redirect, 303, headers=no_keep) if redirect else JSONResponse({"detail": msg}, status, headers=no_keep)
            await resp(scope, receive, send)

        bearer_user = await run_in_threadpool(mobile.user_for_bearer, bearer) if bearer else None
        if method not in ("GET", "HEAD", "OPTIONS"):
            allow_pair = path == "/api/mobile/pair/redeem"
            if not bearer_user and not allow_pair and not _from_here(req):
                return await deny(403, "Cross-site requests are not allowed.")
            # Only the upload may be big. Everything else is a small form, and is cut off at 256 KB whatever its
            # headers claim, so nobody can fill the server's memory by posting junk (signed in or not).
            piece = method == "PUT" and path.startswith("/api/upload/")
            cap = ((min(config.MAX_UPLOAD_MB, config.UPLOAD_PART_MB) if piece else config.MAX_UPLOAD_MB) + 8) * 1024 * 1024 \
                if path == "/api/upload" or piece else 256 * 1024
            if method == "POST" and path.endswith("/logo") and path.startswith(("/api/my-campaigns/", "/api/creators/")):
                cap = 26 * 1024 * 1024          # a campaign's logo: a picture, a GIF or a short video (MAX_LOGO_MB)
            try:
                if int(req.headers.get("content-length") or 0) > cap:
                    return await deny(413, f"That file is too big. The limit is {config.MAX_UPLOAD_MB} MB." if path == "/api/upload"
                                      else "That logo is too big. The limit is 25 MB." if path.endswith("/logo") else "That request is too large.")
            except ValueError:
                return await deny(400, "Bad request.")
            seen, inner_receive = 0, receive

            async def receive():
                nonlocal seen
                m = await inner_receive()
                if m["type"] == "http.request":
                    seen += len(m.get("body", b""))
                    if seen > cap:
                        raise HTTPException(413, "That request is too large.")
                return m

        is_open = path in PAGES or any(path.startswith(p) for p in OPEN)
        admin_area = path == "/admin" or path.startswith(("/admin/", "/api/admin/"))
        if bearer:
            user = bearer_user
        elif config.ACCOUNTS:
            cookie = req.cookies.get(auth.COOKIE, "")
            user = auth._sess.get(auth._h(cookie)) if cookie and not admin_area else None      # remembered: no database, no thread hop
            user = user[1] if user and time.time() - user[0] < auth.SESS_FOR else (
                await run_in_threadpool(auth.user_for, cookie, admin_area) if cookie else None)
        else:
            # No sign-in: whoever opens the page is the owner. Because nothing else stands in the way, the page
            # must have been asked for by its real address (a number, "localhost", or the address in settings),
            # so another website cannot reach it through a made-up name that points at this machine.
            if not _own_address(req.headers.get("host", "")):
                return await deny(403, "Open KLYP STUDIO by its own address.")
            if path == "/" or path == "/reset" or path.startswith("/auth/"):
                return await deny(303, "", redirect="/app")
            if path.startswith("/api/auth/") and path != "/api/auth/me":
                return await deny(404, "Not Found")
            user = auth._local or await run_in_threadpool(auth.local_user)
        if admin_area:
            # The admin area does not exist for anyone else: same "not found" whether signed out or a normal user.
            if not user or not user.is_admin:
                return await deny(404, "Not Found")
            if method not in ("GET", "HEAD"):
                # changes must come from our own pages: the browser has to say so, and it has to match
                if not _from_here(req, must_say=True):
                    return await deny(403, "Cross-site requests are not allowed.")
        if not user and not is_open:
            if path == "/app" or path.startswith("/app/"):
                return await deny(401, "", redirect="/login")
            return await deny(401, "Please sign in.")
        if user and not user.is_admin and not admin_area and not await run_in_threadpool(_confirmed, user.id):
            # an account whose email is not confirmed yet gets nowhere: the app sends it back to sign in, where it
            # is told to confirm; the rest answers "confirm your email first"
            if path == "/app" or path.startswith("/app/"):
                return await deny(303, "", redirect="/login?confirm=1")
            if not is_open:
                return await deny(403, "Confirm your email first. We sent you a link.")
            user = None if path in ("/login", "/signup") else user
        if user and path in ("/login", "/signup"):
            return await deny(303, "", redirect="/app")
        scope.setdefault("state", {})["user"] = user
        if user and path in ("/api/upload", "/api/upload/start") and method == "POST":
            # decided before a single byte of the file is accepted: verified, has a free slot, has disk space
            def allowed():
                with ctx.as_user(user.id):
                    _need_verified(); _job_slots(); _quota()                     # noqa: E702
            try:
                await run_in_threadpool(allowed)
            except HTTPException as e:
                return await deny(e.status_code, e.detail)
        if user and path.startswith("/api/") and not auth.seen_recently(user.id):
            await run_in_threadpool(auth.touch, user.id)

        unchanged = False

        async def send_with_headers(message):
            nonlocal unchanged
            if unchanged:                       # the browser's copy is current: send no body at all
                if message["type"] == "http.response.body" and not message.get("more_body"):
                    await send({"type": "http.response.body", "body": b""})
                return
            if message["type"] == "http.response.start":
                h = message.setdefault("headers", [])
                if method == "GET" and message.get("status") == 200:
                    tag = next((v.decode("latin-1") for k, v in h if k.lower() == b"etag"), "")
                    have = req.headers.get("if-none-match", "")
                    if tag and have and tag.removeprefix("W/") in [x.strip().removeprefix("W/") for x in have.split(",")]:
                        unchanged = True
                        message["status"] = 304
                        h[:] = [(k, v) for k, v in h if k.lower() not in (b"content-length", b"content-type", b"content-encoding")]
                h += [(b"x-content-type-options", b"nosniff"), (b"x-frame-options", b"DENY"),
                      (b"referrer-policy", b"strict-origin-when-cross-origin"), (b"content-security-policy", CSP.encode()),
                      (b"permissions-policy", b"camera=(), microphone=(), geolocation=()")]
                if mobile_origin and req_origin:
                    h += [(b"access-control-allow-origin", req_origin.encode()), (b"vary", b"Origin")]
                if config.HTTPS:
                    h.append((b"strict-transport-security", b"max-age=31536000; includeSubDomains"))
                if path.startswith("/api/"):
                    h.append((b"cache-control", b"no-store"))
                elif message.get("status", 200) >= 300 and not any(k.lower() == b"cache-control" for k, _ in h):
                    # redirects and errors are never kept by a CDN: a "not found" for a clip that is still being
                    # made, or a sign-in redirect, must not be shown to anyone later
                    h.append((b"cache-control", b"private, no-store"))
                if path.startswith(("/app", "/admin", "/api/", "/auth/", "/reset", "/media/")):
                    h.append((b"x-robots-tag", b"noindex, nofollow"))
            await send(message)

        token = ctx._uid.set(user.id if user else None)
        try:
            if user and path == "/api/sync" and method == "GET":
                # By far the most common request. When nothing of this user's changed it is answered right here:
                # no worker thread, no database, no disk. Anything else falls through to the normal route.
                quick = _sync_unchanged(req.query_params.get("v", ""))
                if quick is not None:
                    return await JSONResponse(quick)(scope, receive, send_with_headers)
            await self.inner(scope, receive, send_with_headers)
        finally:
            ctx._uid.reset(token)


app.add_middleware(Gate)


class Compress:
    """gzip for text responses. Videos and images are already compressed and need byte ranges, so they pass through."""
    def __init__(self, app):
        from starlette.middleware.gzip import GZipMiddleware
        self.plain, self.gzip = app, GZipMiddleware(app, minimum_size=800, compresslevel=6)

    async def __call__(self, scope, receive, send):
        path = scope.get("path", "") if scope["type"] == "http" else ""
        media = path.startswith(("/media/", "/api/upload")) or path.endswith((".mp4", ".jpg", ".png", ".webp", ".ico"))
        await (self.plain if scope["type"] != "http" or media else self.gzip)(scope, receive, send)


app.add_middleware(Compress)


class HeadAsGet:
    """HEAD is answered like GET without the body. Without this every page said 405 to HEAD, and site checkers
    (Google's app verification among them) read that as "the home page is unresponsive"."""
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        path = scope.get("path", "") if scope["type"] == "http" else ""
        if scope["type"] != "http" or scope.get("method") != "HEAD" or path.startswith(("/api/", "/oauth/", "/logout")):
            return await self.app(scope, receive, send)      # pages only: a HEAD never starts a sign-in or an action
        done = False

        async def headers_only(msg):
            nonlocal done
            if msg["type"] == "http.response.start":
                await send(msg)
            elif msg["type"] == "http.response.body" and not done:
                if not msg.get("more_body"):
                    done = True
                    await send({"type": "http.response.body", "body": b"", "more_body": False})
            else:
                await send(msg)
        await self.app(dict(scope, method="GET"), receive, headers_only)


app.add_middleware(HeadAsGet)


# Cloudflare's published address ranges (cloudflare.com/ips). PEAKCUT_CDN_RANGES replaces them if they ever change.
_CDN_RANGES = None


def _from_cdn(addr: str) -> bool:
    global _CDN_RANGES
    import ipaddress
    if _CDN_RANGES is None:
        ranges = config.env("PEAKCUT_CDN_RANGES") or (
            "173.245.48.0/20 103.21.244.0/22 103.22.200.0/22 103.31.4.0/22 141.101.64.0/18 108.162.192.0/18 "
            "190.93.240.0/20 188.114.96.0/20 197.234.240.0/22 198.41.128.0/17 162.158.0.0/15 104.16.0.0/13 "
            "104.24.0.0/14 172.64.0.0/13 131.0.72.0/22 2400:cb00::/32 2606:4700::/32 2803:f800::/32 2405:b500::/32 "
            "2405:8100::/32 2a06:98c0::/29 2c0f:f248::/32")
        _CDN_RANGES = [ipaddress.ip_network(r) for r in ranges.replace(",", " ").split()]
    try:
        ip = ipaddress.ip_address(addr)
    except ValueError:
        return False
    return any(ip in n for n in _CDN_RANGES)


# Private and local addresses: the only places a reverse proxy in front of KLYP STUDIO can sit.
_PROXY_CIDRS = ("127.0.0.0/8", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "100.64.0.0/10", "169.254.0.0/16",
                "::1/128", "fc00::/7", "fe80::/10")
_PROXY_RANGES = [ipaddress.ip_network(r) for r in _PROXY_CIDRS]


def _trust_proxy() -> bool:
    return (config.env("PEAKCUT_TRUST_PROXY") or "").strip().lower() not in ("", "0", "false", "no")


def _valid_ip(text: str) -> str:
    """The address as text if it really is an IP address, otherwise ""."""
    try:
        ip = ipaddress.ip_address(text)
    except ValueError:
        return ""
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return str(ip)


def _from_proxy(addr: str) -> bool:
    clean = _valid_ip(addr)
    if not clean:
        return False
    ip = ipaddress.ip_address(clean)
    return any(ip in n for n in _PROXY_RANGES)


def _ip(request: Request) -> str:
    """The visitor's address, used for rate limits. The connection's own address, or the one the proxy in front
    reports (PEAKCUT_TRUST_PROXY). If that connection comes from the CDN, the CDN's header names the real visitor
    (PEAKCUT_CLIENT_IP_HEADER). The header is believed only when the CDN really sent the request, so nobody can
    pick their own address by sending it themselves.

    The proxy adds the address it saw at the END of X-Forwarded-For. Everything before that was written by the
    visitor, so only the last entry is believed, and only when the connection came from a proxy on a private address."""
    direct = request.client.host if request.client else ""
    peer = direct
    fwd = ",".join(request.headers.getlist("x-forwarded-for"))
    if _trust_proxy() and fwd and _from_proxy(direct):
        peer = _valid_ip(fwd.rsplit(",", 1)[-1].strip()) or direct
    named = config.env("PEAKCUT_CLIENT_IP_HEADER")
    if named and request.headers.get(named) and _from_cdn(peer):
        return _valid_ip(request.headers[named].split(",")[0].strip()[:64]) or peer
    return peer


def _from_here(req, must_say=False) -> bool:
    """Did this change come from KLYP STUDIO's own page, and not from another website?

    The browser's own answer is trusted first: it marks every request "same-origin" or not, and a web page cannot
    fake that mark. Comparing the page's address with the address the request arrived at is only the fallback,
    because that comparison goes wrong when something in between rewrites either of them (a proxy, an antivirus
    web shield, a browser extension), which made every save fail with "Cross-site requests are not allowed"."""
    if (req.headers.get("sec-fetch-site") or "").lower() == "same-origin":
        return True
    origin = (req.headers.get("origin") or "").rstrip("/").lower()
    if not origin:
        return not must_say
    return urlparse(origin).netloc == (req.headers.get("host") or "").lower() or origin == config.PUBLIC_URL.lower()


def _own_address(host: str) -> bool:
    """Is this the address KLYP STUDIO is really reached by? A number (127.0.0.1, 192.168.1.20), "localhost", or the
    host in PEAKCUT_PUBLIC_URL."""
    import ipaddress
    name = host.strip().lower()
    name = name[1:name.index("]")] if name.startswith("[") and "]" in name else name.rsplit(":", 1)[0] if ":" in name else name
    if name in ("localhost", urlparse(config.PUBLIC_URL).hostname or "") or name.endswith(".localhost"):
        return True
    try:
        ipaddress.ip_address(name)
        return True
    except ValueError:
        return False


def _me(request: Request):
    return request.state.user


def _confirmed(uid: str) -> bool:
    try:
        return auth.is_verified(uid)
    except Exception:  # noqa: BLE001 - can't tell right now: let them in rather than lock everyone out
        return True


def _admin(request: Request):
    """The signed-in admin, read from the database for this very request. Anyone else gets "not found"."""
    u = getattr(request.state, "user", None)
    if not u or not u.is_admin or u.disabled:
        raise HTTPException(404)
    return u


def _need_verified():
    if not auth.is_verified(ctx.uid()):
        raise HTTPException(403, "Confirm your email first. We sent you a link when you signed up; you can send a new one from the banner at the top.")


# ================================================================ pages
def _page(name, shared=False):
    """A page. The browser keeps its copy and asks each time whether it has changed; when it has not, the answer
    is a few bytes ("not modified") instead of the whole page again. Signed-in pages are never kept by anything
    in between (a proxy or CDN), only by the person's own browser."""
    return FileResponse(WEB / name, headers={"Cache-Control": ("public" if shared else "private") + ", no-cache"})


_LANDING: dict = {}


@app.get("/")
def landing():
    f = WEB / "landing.html"
    m = f.stat().st_mtime
    if _LANDING.get("m") != m:
        html = f.read_text(encoding="utf-8").replace("{{SITE}}", config.PUBLIC_URL)
        _LANDING.update(m=m, html=html, etag='"' + hashlib.md5(html.encode()).hexdigest() + '"')
    # fresh for five minutes; after that a CDN or browser may show its copy while it quietly fetches the new one
    return HTMLResponse(_LANDING["html"], headers={"Cache-Control": "public, max-age=300, stale-while-revalidate=86400",
                                                   "ETag": _LANDING["etag"]})


@app.get("/robots.txt")
def robots():
    return Response("User-agent: *\nAllow: /\nDisallow: /app\nDisallow: /api/\nDisallow: /auth/\nDisallow: /reset\nDisallow: /media/\n"
                    f"\nSitemap: {config.PUBLIC_URL}/sitemap.xml\n", media_type="text/plain",
                    headers={"Cache-Control": "public, max-age=86400"})


@app.get("/sitemap.xml")
def sitemap():
    day = time.strftime("%Y-%m-%d")
    pages = [("/", "1.0", "weekly"), ("/signup", "0.8", "monthly"), ("/login", "0.4", "monthly"), ("/terms", "0.3", "yearly"),
             ("/privacy", "0.3", "yearly"), ("/acceptable-use", "0.2", "yearly")]
    body = "".join(f"<url><loc>{config.PUBLIC_URL}{u}</loc><lastmod>{day}</lastmod><changefreq>{c}</changefreq>"
                   f"<priority>{p}</priority></url>" for u, p, c in pages)
    return Response('<?xml version="1.0" encoding="UTF-8"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
                    + body + "</urlset>", media_type="application/xml", headers={"Cache-Control": "public, max-age=86400"})


@app.get("/login")
@app.get("/signup")
def auth_page():
    return _page("auth.html", shared=True)


@app.get("/reset")
def reset_page():
    return _page("reset.html", shared=True)


LEGAL = {
    "privacy": ("Privacy Policy", "How KLYP STUDIO collects, uses and protects your data, including Google user data, cookies and your privacy rights."),
    "terms": ("Terms of Service", "The terms for using KLYP STUDIO, the AI clipping tool for streams and videos: accounts, availability and liability."),
    "acceptable-use": ("Acceptable Use Policy", "What you may and may not do with KLYP STUDIO, the AI stream clipping tool."),
    "data-deletion": ("Data deletion", "How to remove your connected accounts and delete your KLYP STUDIO data."),
}


@app.get("/privacy")
@app.get("/terms")
@app.get("/acceptable-use")
@app.get("/data-deletion")
def legal_page(request: Request):
    """Public, so Google's app review (and anyone) can read them. Business name, law and contact come from settings."""
    import html as _h
    page = request.url.path.strip("/")
    title, desc = LEGAL[page]
    contact = config.CONTACT_EMAIL
    who = (f'<a href="mailto:{_h.escape(contact)}">{_h.escape(contact)}</a>' if contact
           else "the contact details on our website")
    name = _h.escape(config.LEGAL_NAME or "KLYP STUDIO")
    law = (f"the laws of {_h.escape(config.LEGAL_COUNTRY)}" if config.LEGAL_COUNTRY
           else "the laws of the country where KLYP STUDIO's operator is established")
    out = (_LEGAL_HTML or (WEB / "legal.html").read_text(encoding="utf-8"))
    for k, v in {"{{CONTACT}}": who, "{{PAGE}}": page, "{{PAGE_PATH}}": page, "{{SITE}}": _h.escape(config.PUBLIC_URL),
                 "{{NAME}}": name, "{{LAW}}": law, "{{TITLE}}": title, "{{DESC}}": desc, "{{EXPIRY}}": ""}.items():
        out = out.replace(k, v)
    return HTMLResponse(out, headers={"Cache-Control": "public, max-age=3600"})


_LEGAL_HTML = ""


@app.get("/app")
@app.get("/app/{rest:path}")
def app_page(rest: str = ""):
    """Every app address (/app/videos, /app/creators/<id>/setup ...) is the same page; it shows the right view."""
    return _page("index.html")


@app.get("/admin")
@app.get("/admin/{rest:path}")
def admin_page(request: Request, rest: str = ""):
    _admin(request)
    return _page("admin.html")


def _nothing_running() -> bool:
    """No recording, video, clip or upload in progress: a safe moment to restart for an update."""
    if live.active():
        return False
    for j in jobs.all_jobs():
        if j["status"] in ("queued", "running") or any(k.get("status") in ("queued", "rendering") for k in j.get("clips", [])):
            return False
    try:
        return not any(time.time() - f.stat().st_mtime < 120 for f in (config.TMP_DIR / "uploads").rglob("*"))
    except OSError:
        return True


@app.post("/api/update/install")
def update_install(request: Request):
    _admin(request)
    ok, why = updates.can_install()
    if not ok:
        raise HTTPException(409, why)
    updates.install_soon()
    return updates.state()


@app.put("/api/update/auto")
def update_auto(request: Request, body: dict = Body(...)):
    _admin(request)
    updates.set_auto(bool(body.get("on")))
    return updates.state()


@app.get("/api/update")
def update_get(request: Request):
    _admin(request)
    return {**updates.state(), "found": updates.latest()}


@app.get("/healthz")
def healthz(request: Request, after_alert: int = 0):
    with db.engine.connect() as c:
        c.execute(sa.text("select 1"))
    # From inside the server only (no proxy in between): what is running, so a restart is never done blind. Loading
    # the job files in another process can't tell: it reads every live recording as already paused.
    if request.client and request.client.host in ("127.0.0.1", "::1") and not request.headers.get("x-forwarded-for"):
        from . import notices
        busy = [j for j in jobs.all_jobs() if j["status"] in ("queued", "running")]
        alert_seq, alert_items = notices.poll_desktop(after_alert)
        return {"ok": True, "app": "klyp-studio", "state": "Running", "pid": os.getpid(), "port": config.PORT,
                "live": len(live.active()), "videos": len(busy),
                "clips_waiting": sum(1 for j in jobs.all_jobs() for k in j.get("clips", []) if k.get("status") in ("queued", "rendering")),
                "alert_seq": alert_seq, "alerts": alert_items}
    return {"ok": True, "app": "klyp-studio", "state": "Running"}


@app.get("/api/diagnostics")
def api_diagnostics():
    return diagnostics.report()


@app.get("/api/diagnostics/errors")
def api_diagnostics_errors(limit: int = 25):
    return {"errors": diagnostics.recent_errors(limit)}


@app.post("/api/app/shutdown")
def app_shutdown(request: Request):
    """Graceful localhost-only shutdown endpoint for the KLYP STUDIO Windows desktop launcher."""
    if not (request.client and request.client.host in ("127.0.0.1", "::1") and not request.headers.get("x-forwarded-for")):
        raise HTTPException(403, "Localhost only")
    expected = os.environ.get("PULLR_CONTROL_TOKEN", "").strip()
    if expected:
        got = (request.headers.get("x-pullr-token") or "").strip()
        if got != expected:
            raise HTTPException(403, "Invalid control token")
    import signal
    import threading
    def _stop():
        time.sleep(0.15)
        try:
            os.kill(os.getpid(), signal.SIGTERM)
        except Exception:
            os._exit(0)
    threading.Thread(target=_stop, daemon=True).start()
    return {"ok": True, "stopping": True, "pid": os.getpid()}


@app.get("/brand/{name}")
def brand(name: str):
    if not re.fullmatch(r"[\w\-]+\.(svg|png|ico|webp|jpg|mp4)", name) or not (WEB / "brand" / name).is_file():
        raise HTTPException(404)
    return FileResponse(WEB / "brand" / name, headers={"Cache-Control": "public, max-age=604800, stale-while-revalidate=86400"})


@app.get("/assets/{name}")
def asset(name: str):
    if not re.fullmatch(r"[\w\-]+\.(js|css)", name) or not (WEB / name).is_file():
        raise HTTPException(404)
    mt = "text/css; charset=utf-8" if name.endswith(".css") else "text/javascript; charset=utf-8"
    return FileResponse(WEB / name, media_type=mt, headers={"Cache-Control": "no-cache, must-revalidate"})


@app.get("/favicon.ico")
def favicon():
    for name in ("pullr.ico", "peakcut.ico"):
        ico_path = WEB / "brand" / name
        if ico_path.is_file():
            return FileResponse(ico_path, media_type="image/x-icon", headers={"Cache-Control": "public, max-age=604800"})
    return RedirectResponse("/brand/favicon.svg", 308)


@app.get("/manifest.json")
@app.get("/manifest.webmanifest")
def pwa_manifest():
    manifest_file = WEB / "manifest.json"
    if not manifest_file.is_file():
        raise HTTPException(404)
    return FileResponse(manifest_file, media_type="application/manifest+json", headers={"Cache-Control": "public, max-age=86400"})


# ================================================================ sign up, sign in, sign out
@app.get("/api/public")
def public_config():
    from . import mailer
    return {"google": auth.google_ready(), "mail": mailer.ready(), "verify_email": config.VERIFY_EMAIL}


def _signed_in(request: Request, user, first: bool, redirect=None):
    token = auth.start_session(user.id, _ip(request), request.headers.get("user-agent", ""))
    resp = RedirectResponse(redirect, 303) if redirect else JSONResponse({"user": auth.public(user)})
    resp.set_cookie(**auth.cookie_args(token))
    return resp


@app.post("/api/auth/signup")
def signup(request: Request, body: dict = Body(...)):
    try:
        auth.throttle("signup:" + _ip(request), 8, 3600)
        user, first = auth.signup(str(body.get("email", "")), str(body.get("password", "")), str(body.get("name", "")))
    except auth.AuthError as e:
        raise HTTPException(400, str(e))
    if not auth.is_verified(user.id):
        auth.send_verify(user)
        return {"confirm": True, "email": user.email}        # not signed in: the email has to be confirmed first
    return _signed_in(request, user, first)


@app.post("/api/auth/resend-verification")
def resend_verification(request: Request):
    u = _me(request)
    if not u:
        raise HTTPException(401, "Please sign in.")
    if auth.is_verified(u.id):
        return {"verified": True}
    try:
        auth.throttle("verify:" + u.id, 3, 900)
    except auth.AuthError:
        raise HTTPException(429, "We've sent a few already. Check your spam folder, or try again in 15 minutes.")
    from . import mailer
    return {"sent": auth.send_verify(u), "mail_ready": mailer.ready()}


@app.get("/auth/verify")
def verify_email(request: Request, t: str = ""):
    try:
        auth.verify_link(t)
    except auth.AuthError as e:
        return RedirectResponse("/login?verify_error=" + quote(str(e)), status_code=303)
    return RedirectResponse("/login?verified=1", status_code=303)


@app.post("/api/auth/forgot")
def forgot_password(request: Request, body: dict = Body(...)):
    email = str(body.get("email", "")).strip().lower()
    try:
        auth.throttle("forgot-ip:" + _ip(request), 10, 3600)
        auth.throttle("forgot:" + email, 3, 3600)
    except auth.AuthError as e:
        raise HTTPException(429, str(e))
    auth.forgot(email)
    return {"ok": True}   # the same answer whether or not the account exists


@app.post("/api/auth/reset")
def reset_password(request: Request, body: dict = Body(...)):
    try:
        auth.throttle("reset-ip:" + _ip(request), 20, 3600)
        user = auth.reset_password(str(body.get("token", "")), str(body.get("password", "")))
    except auth.AuthError as e:
        raise HTTPException(400, str(e))
    return _signed_in(request, user, False)


@app.post("/api/auth/login")
def login(request: Request, body: dict = Body(...)):
    email = str(body.get("email", ""))
    try:
        auth.throttle("login-ip:" + _ip(request), 30, 600)
        auth.throttle(f"login:{email.strip().lower()[:254]}:{_ip(request)}", 8, 600)
        auth.throttle("login:" + email.strip().lower()[:254], 60, 600)
        user = auth.login(email, str(body.get("password", "")))
    except auth.AuthError as e:
        raise HTTPException(400, str(e))
    if not user.is_admin and not _confirmed(user.id):
        try:                                            # a fresh link, a few at most
            auth.throttle("verify:" + user.id, 3, 900)
            auth.send_verify(user)
        except auth.AuthError:
            pass
        return JSONResponse({"confirm": True, "email": user.email}, status_code=403)
    return _signed_in(request, user, False)


@app.post("/api/auth/logout")
def logout(request: Request):
    auth.end_session(request.cookies.get(auth.COOKIE, ""))
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(auth.COOKIE, path="/")
    return resp


@app.get("/api/auth/me")
def me(request: Request):
    return {"user": auth.public(_me(request)) if _me(request) else None}


@app.post("/api/auth/password")
def change_password(request: Request, body: dict = Body(...)):
    if not _me(request):
        raise HTTPException(401, "Please sign in.")
    try:
        auth.throttle("pw:" + _me(request).id, 6, 600)
        auth.change_password(_me(request).id, str(body.get("current", "")), str(body.get("new", "")),
                             keep_token=request.cookies.get(auth.COOKIE, ""))
    except auth.AuthError as e:
        raise HTTPException(400, str(e))
    return {"ok": True}


@app.get("/auth/google/start")
def google_start(next: str = "/app"):
    if not auth.google_ready():
        raise HTTPException(404)
    url, state = auth.google_url(next)
    resp = RedirectResponse(url)
    # the sign-in can only be finished by the browser that started it
    resp.set_cookie("g_state", state, max_age=900, httponly=True, samesite="lax", secure=config.HTTPS, path="/auth/google")
    return resp


@app.get("/auth/google/callback")
def google_callback(request: Request, code: str = "", state: str = "", error: str = ""):
    if error or not code or not state or not hmac.compare_digest(request.cookies.get("g_state", ""), state):
        return RedirectResponse("/login?error=google", 303)
    try:
        auth.throttle("google:" + _ip(request), 30, 600)
        user, first, nxt = auth.google_finish(code, state)
    except auth.AuthError:
        return RedirectResponse("/login?error=google", 303)
    return _signed_in(request, user, first, redirect=nxt)


# ================================================================ app status
@app.get("/api/status")
def status(request: Request):
    from . import notices, performance
    me_ = _me(request)
    return {"user": auth.public(me_), "update": updates.latest() if (me_.is_admin and updates.ON) else None, "updater": updates.state() if (me_.is_admin and updates.ON and updates.latest()) else None, "accounts": config.ACCOUNTS, "disk_full": load.disk_full(), "no_ffmpeg": bool(_tools.missing()), "links": {"repo": config.REPO_URL, "follow": ""}, "ai": usage.brief(), "unread": notices.unread(),
            "tour": False, "ask_rating": False, "performance_mode": performance.mode(),
            "youtube": accounts.youtube_ready(), "connect": {p: accounts.can_connect(p) and (accounts.app_open(p) or bool(getattr(me_, "is_admin", False))) for p in accounts.PLATFORM_NAMES}, "gdrive_connect": accounts.can_connect("gdrive") and (accounts.app_open("gdrive") or bool(getattr(me_, "is_admin", False))), "open": {p: accounts.can_connect(p) and accounts.app_open(p) for p in accounts.PLATFORM_NAMES}, "max_upload_mb": config.MAX_UPLOAD_MB, "upload_part_mb": config.UPLOAD_PART_MB, "max_batch": config.MAX_ACTIVE_JOBS_PER_USER,
            "styles": {k: v["label"] for k, v in render.STYLES.items()}, "layouts": render.LAYOUTS, "speech": _speech_brief(),
            "cap_langs": brain.CAP_LANGS,
            "waiting_posts": posting.waiting(), "posted_posts": posting.posted(), "release": config.RELEASE}


def _speech_brief() -> dict:
    """Which spoken languages can be transcribed here: for the language choice when adding a video."""
    from . import fetch_model
    brief = {}
    w_check = fetch_model.check_whisper_installed()
    whisper_ready = w_check["installed"]
    whisper_size = w_check["size_bytes"]
    whisper_display = fetch_model.format_size(whisper_size)
    for k, meta in fetch_model.MODELS_META.items():
        engine = meta.get("engine")
        if engine == "whisper":
            brief[k] = {
                "label": meta["label"],
                "size_mb": round(whisper_size / (1024 * 1024), 1),
                "size_display": whisper_display,
                "state": "ready" if whisper_ready else "missing"
            }
        else:
            d = fetch_model.folder(k)
            installed = d.is_dir() and (d / "tokens.txt").is_file()
            sz = fetch_model.get_actual_size_bytes(d) if installed else 0
            brief[k] = {
                "label": meta["label"],
                "size_mb": round(sz / (1024 * 1024), 1),
                "size_display": fetch_model.format_size(sz),
                "state": "ready" if installed else "missing"
            }
    return brief


def _ask_rating() -> bool:
    """Ask for stars once, after someone's 5th finished clip. Only on a site with accounts: on your own computer
    there is nobody else to tell."""
    if not config.ACCOUNTS or accounts.settings().get("rated"):
        return False
    try:
        return sum(1 for j in jobs.list_jobs() for k in j.get("clips", []) if k.get("status") == "done") >= 5
    except Exception:  # noqa: BLE001
        return False


@app.post("/api/rating")
def send_rating(request: Request, body: dict = Body(...)):
    from . import feedback
    u = _me(request)
    try:
        auth.throttle("rating:" + u.id, 10, 3600)
        if body.get("skip"):
            accounts.save_settings({"rated": True})
            return {"ok": True}
        out = feedback.rate(u.id, body.get("stars", 0))
        accounts.save_settings({"rated": True})
        return out
    except (feedback.Refused, ValueError, TypeError) as e:
        raise HTTPException(400, str(e))
    except auth.AuthError as e:
        raise HTTPException(429, str(e))


@app.post("/api/rating/{fid}")
def send_rating_more(request: Request, fid: int, body: dict = Body(...)):
    from . import feedback
    u = _me(request)
    try:
        auth.throttle("rating:" + u.id, 10, 3600)
        return {"ok": feedback.rate_more(u.id, fid, body.get("reasons") or [], str(body.get("text", "")))}
    except feedback.Refused as e:
        raise HTTPException(400, str(e))
    except auth.AuthError as e:
        raise HTTPException(429, str(e))


# ================================================================ videos
def _job_or_404(jid: str):
    job = jobs.get(jid) if re.fullmatch(r"[\w\-]{8,60}", jid) else None
    if not job:
        raise HTTPException(404, "No such video")
    return job


def _job_slots():
    from . import tools
    if tools.missing():
        raise HTTPException(503, tools.HELP)
    if jobs.busy_count() >= config.MAX_ACTIVE_JOBS_PER_USER:
        raise HTTPException(429, f"You already have {config.MAX_ACTIVE_JOBS_PER_USER} videos in progress. Wait for one to finish.")


_create_lock = threading.Lock()      # "do I have a free slot?" and "take it" happen together, so bursts cannot slip past the limit
_lookups = threading.BoundedSemaphore(8)   # link and channel previews running at once, whole server
_disk: dict = {}


def _quota():
    """Each account has a fixed amount of disk space. Measured at most once a minute."""
    if load.disk_full():
        from . import storage
        raise HTTPException(507, storage.full_message())
    uid = ctx.uid()
    got = _disk.get(uid)
    if not got or time.time() - got[0] > 60:
        total = 0
        for root, _dirs, files in os.walk(config.user_dir(uid)):
            for f in files:
                try:
                    total += os.path.getsize(os.path.join(root, f))
                except OSError:
                    pass
        got = _disk[uid] = (time.time(), total)
    if got[1] > config.MAX_USER_GB * 1e9:
        raise HTTPException(507, "Your storage is full. Delete some older videos to make room.")


def _throttle(key, limit, window, msg="Too many requests at once. Wait a moment."):
    try:
        auth.throttle(key, limit, window)
    except auth.AuthError:
        raise HTTPException(429, msg)


def _lookup(fn, *a):
    """Run a preview lookup, unless the server is already doing as many as it should."""
    if not _lookups.acquire(blocking=False):
        raise HTTPException(429, "Lots of people are looking things up right now. Try again in a few seconds.")
    try:
        return fn(*a)
    finally:
        _lookups.release()


def _creator_rows():
    out = []
    for c in creators.all_creators():
        if profiles.needs_refresh(c):
            profiles.refresh(c["id"])
        s = live.active_for(c["id"])
        out.append({**c, "live_job": s.job["id"] if s else None, "log": creators.read_log(c["id"], 30)})
    return out


def _sync_token() -> str:
    return f"{BOOT}.{ctx.version()}.{jobs.queue_epoch() if jobs.busy_count() else 0}"


def _sync_unchanged(v: str):
    """{"v": token} if the page is up to date and this user's creators are already in memory, else None."""
    mine = creators._mem.get(ctx.uid())
    if mine is None or not v or v != _sync_token():
        return None
    for c in list(mine.values()):                      # still keep live status fresh while the page is open
        if profiles.needs_refresh(c):
            profiles.refresh(c["id"])
    return {"v": v}


@app.get("/api/sync")
def sync(v: str = ""):
    """What the page asks every couple of seconds. It sends the token it got last time; when nothing of this
    user's has changed, the answer is just that token: no files read, nothing built."""
    token = _sync_token()
    if v == token:
        return _sync_unchanged(v) or {"v": token}
    from . import notices
    return {"v": token, "jobs": [jobs.public(j) for j in jobs.list_jobs()], "creators": _creator_rows(),
            "accounts": accounts.list_accounts(), "ai": usage.brief(), "unread": notices.unread()}


@app.get("/api/jobs")
def list_jobs():
    return [jobs.public(j) for j in jobs.list_jobs()]


@app.get("/api/jobs/{jid}")
def get_job(jid: str):
    return jobs.public(_job_or_404(jid))


@app.get("/api/preview")
def link_preview(request: Request, url: str = ""):
    url = url.strip()[:500]
    if not media.site_allowed(url):
        raise HTTPException(400, "Paste a full link to a YouTube, Twitch, Kick, or Google Drive video.")
    try:
        auth.throttle(f"preview:{_me(request).id}", 12, 60)
    except auth.AuthError:
        raise HTTPException(429, "Too many links at once. Wait a moment.")
    try:
        return _lookup(media.preview, url)
    except media.YouTubeBlocked as e:
        raise HTTPException(503, str(e))
    except ValueError as e:
        raise HTTPException(422, str(e))
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(422, "Couldn't open that video. Check the link is public and complete.")


def _need_ai():
    """No working AI key, no clipping."""
    try:
        brain.require_ai()
    except ValueError as e:
        raise HTTPException(409, str(e))


@app.post("/api/jobs")
def create_from_link(body: dict = Body(...)):
    _need_verified()
    _quota()
    _need_ai()                                   # no working AI key, no clipping
    _throttle("newjob:" + ctx.uid(), 30, 600)
    url = str(body.get("url", "")).strip()[:500]
    if not media.site_allowed(url):
        raise HTTPException(400, "Paste a full link to a YouTube, Twitch, Kick, or Google Drive video.")
    # even while YouTube is refusing us the video is queued: if it can't be fetched, its row offers the one-click
    # download and upload instead of an error
    creator = str(body.get("creator") or "") or None
    if creator and not creators.get(creator):
        raise HTTPException(404, "No such streamer")
    try:
        from . import sources as _sources
        canon_url = _sources.normalize_url(url) if media.is_gdrive(url) else url
        with _create_lock:
            existing = next(
                (j for j in jobs.list_jobs()
                 if j.get("status") in ("queued", "running")
                 and (j.get("source") or {}).get("type") == "url"
                 and ((j.get("source") or {}).get("url") == url or (
                     media.is_gdrive(url) and _sources.normalize_url((j.get("source") or {}).get("url")) == canon_url
                 ))
                 and (j.get("creator") or None) == creator),
                None,
            )
            if existing:
                return jobs.public(existing)
            _job_slots()
            job = jobs.create({"type": "url", "url": canon_url if media.is_gdrive(url) else url, "name": url}, body.get("options") or {}, creator=creator)
    except (ValueError, TypeError) as e:
        raise HTTPException(400, str(e) if isinstance(e, ValueError) else "Those options aren't valid.")
    seen = media._PREVIEWS.get(url)  # already looked up while the user was typing: show it straight away
    if seen:
        job.update(title=seen["title"], uploader=seen["uploader"], duration=seen["duration"])
        jobs.save(job)
        uid, jid = ctx.uid(), job["id"]

        def thumb():                 # its picture is fetched after answering, so the page gets its card at once
            with ctx.as_user(uid):
                j = jobs.get(jid)
                if j and media.save_thumb(jobs.job_dir(jid), url=url):
                    j["thumb"] = True
                    jobs.save(j)
        threading.Thread(target=thumb, daemon=True).start()
    return jobs.public(job)


def _upload_name(raw) -> tuple:
    """A safe file name for an upload, and its type. Long names (downloaders make them long) are shortened in the
    middle, never at the end, so ".mp4" survives; a name with no ending at all is taken as mp4 (the file itself is
    checked when it is opened)."""
    name = re.sub(r"[^\w.\- ]", "_", Path(str(raw or "") or "video.mp4").name) or "video.mp4"
    stem, ext = Path(name).stem, Path(name).suffix.lower()
    if not ext or not re.fullmatch(r"\.[a-z0-9]{2,4}", ext):
        stem, ext = name, ".mp4"
    return (stem[:110].rstrip(" .") or "video") + ext, ext


@app.post("/api/upload")
def create_from_file(file: UploadFile = File(...), options: str = Form("{}"), creator: str = Form("")):
    _need_verified()
    _need_ai()
    _job_slots()
    name, ext = _upload_name(file.filename)
    if ext not in VIDEO_TYPES:
        raise HTTPException(400, "Upload a video file (mp4, mov, mkv or webm).")
    if creator and not creators.get(creator):
        raise HTTPException(404, "No such streamer")
    try:
        opts = json.loads(options)
        opts = opts if isinstance(opts, dict) else {}
    except ValueError:
        opts = {}
    updir = config.TMP_DIR / "uploads"
    updir.mkdir(exist_ok=True)
    tmp = updir / f"{os.urandom(8).hex()}{ext}"
    limit, size = config.MAX_UPLOAD_MB * 1024 * 1024, 0
    try:
        with tmp.open("wb") as f:
            while chunk := file.file.read(4 * 1024 * 1024):
                size += len(chunk)
                if size > limit:
                    raise HTTPException(413, f"That file is too big. The limit is {config.MAX_UPLOAD_MB} MB.")
                f.write(chunk)
        try:
            with _create_lock:
                _job_slots()
                job = jobs.create({"type": "file", "path": str(tmp), "name": name}, opts, enqueue=False, creator=creator or None)
        except (ValueError, TypeError):
            raise HTTPException(400, "Those options aren't valid.")
        _disk.pop(ctx.uid(), None)
        dest = jobs.job_dir(job["id"]) / ("source" + ext)
        shutil.move(str(tmp), dest)
    finally:
        tmp.unlink(missing_ok=True)
    job["source"]["path"] = str(dest)
    jobs.enqueue(job)
    return jobs.public(job)


# ---------------------------------------------------------------- big files, sent in pieces
# The page cuts a large file into pieces, sends each one, and asks for them to be joined. Each piece is small enough
# for anything standing in front of the app. Nothing is trusted from the page: the sizes are fixed when the upload
# starts, every piece must be exactly its size, and only the account that started an upload can add to it.
_UP_ID = re.compile(r"[0-9a-f]{24}")
_up_lock = threading.Lock()


def _up_root() -> Path:
    d = config.TMP_DIR / "uploads"
    d.mkdir(parents=True, exist_ok=True)
    return d


UP_IDLE_SEC = 15 * 60     # an upload of your own that hasn't moved for this long was left behind (tab closed, page reloaded)


def _up_active(d: Path) -> float:
    """When this upload last moved: its folder, or any piece in it (a piece being sent grows as it arrives)."""
    newest = d.stat().st_mtime
    for f in d.iterdir():
        try:
            newest = max(newest, f.stat().st_mtime)
        except OSError:
            pass
    return newest


def _up_sweep():
    """Forget uploads that were started and never finished: anyone's after six hours, and the asker's own once
    they have stood still for UP_IDLE_SEC. An upload cut short by closing the tab or reloading the page never
    says it stopped, and it must not keep counting against the limit of uploads at once."""
    me = ctx.uid()
    for d in _up_root().glob("up-*"):
        try:
            if not d.is_dir():
                continue
            idle = time.time() - _up_active(d)
            if idle > 6 * 3600:
                shutil.rmtree(d, ignore_errors=True)
            elif idle > UP_IDLE_SEC and json.loads((d / "meta.json").read_text(encoding="utf-8")).get("user") == me:
                shutil.rmtree(d, ignore_errors=True)
        except (OSError, ValueError):
            pass


def _up_get(upid: str) -> dict:
    """The upload, only if it belongs to whoever is asking."""
    if not _UP_ID.fullmatch(upid or ""):
        raise HTTPException(404, "No such upload")
    try:
        meta = json.loads((_up_root() / f"up-{upid}" / "meta.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise HTTPException(404, "This upload has expired. Start it again.")
    if meta.get("user") != ctx.uid():
        raise HTTPException(404, "No such upload")
    return meta


@app.post("/api/upload/start")
def upload_start(body: dict = Body(...)):
    _need_verified()
    _job_slots()
    _quota()
    _need_ai()                                   # no working AI key, no clipping
    _throttle("upstart:" + ctx.uid(), 30, 600)
    name, ext = _upload_name(body.get("name"))
    if ext not in VIDEO_TYPES:
        raise HTTPException(400, "Upload a video file (mp4, mov, mkv or webm).")
    size = body.get("size")
    if isinstance(size, bool) or not isinstance(size, int) or size <= 0:
        raise HTTPException(400, "Bad file size.")
    if size > config.MAX_UPLOAD_MB * 1024 * 1024:
        raise HTTPException(413, f"That file is too big. The limit is {config.MAX_UPLOAD_MB} MB.")
    if _disk.get(ctx.uid(), (0, 0))[1] + size > config.MAX_USER_GB * 1e9:
        raise HTTPException(507, "There isn't room for this file in your storage. Delete some older videos to make room.")
    creator = str(body.get("creator") or "")
    if creator and not creators.get(creator):
        raise HTTPException(404, "No such streamer")
    opts = body.get("options") if isinstance(body.get("options"), dict) else {}
    try:
        jobs.clean_options(opts)                 # refused now rather than after the whole file has been sent
    except (ValueError, TypeError):
        raise HTTPException(400, "Those options aren't valid.")
    _up_sweep()
    # Only uploads still moving count. One that got no piece for 15 minutes was abandoned (tab closed, page reloaded,
    # browser froze before the last step): it is dropped here, or it would block new uploads for hours.
    mine = 0
    for d in _up_root().glob("up-*"):
        try:
            if json.loads((d / "meta.json").read_text(encoding="utf-8")).get("user") != ctx.uid():
                continue
            if time.time() - max(f.stat().st_mtime for f in [d, *d.iterdir()]) > 15 * 60:
                shutil.rmtree(d, ignore_errors=True)
            else:
                mine += 1
        except (OSError, ValueError):
            pass
    if mine >= config.MAX_ACTIVE_JOBS_PER_USER:
        raise HTTPException(429, f"You already have {mine} uploads in progress. Let one finish first.")
    part = config.UPLOAD_PART_MB * 1024 * 1024
    upid = os.urandom(12).hex()
    d = _up_root() / f"up-{upid}"
    d.mkdir()
    meta = {"user": ctx.uid(), "name": name, "ext": ext, "size": size, "part": part, "parts": -(-size // part),
            "options": opts, "creator": creator, "t": time.time()}
    (d / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
    return {"id": upid, "part": part, "parts": meta["parts"]}


@app.put("/api/upload/{upid}/{n}")
async def upload_part(request: Request, upid: str, n: int):
    meta = await run_in_threadpool(_up_get, upid)
    if not 0 <= n < meta["parts"]:
        raise HTTPException(400, "No such piece.")
    want = meta["part"] if n < meta["parts"] - 1 else meta["size"] - meta["part"] * (meta["parts"] - 1)
    d = _up_root() / f"up-{upid}"
    tmp = d / f"{n:05d}.{os.urandom(4).hex()}.tmp"
    got = 0
    try:
        with tmp.open("wb") as f:
            async for chunk in request.stream():
                got += len(chunk)
                if got > want:
                    raise HTTPException(400, "That piece is the wrong size.")
                await run_in_threadpool(f.write, chunk)
        if got != want:
            raise HTTPException(400, "That piece is the wrong size.")
        tmp.replace(d / f"{n:05d}.part")           # sending a piece again simply replaces it
    finally:
        tmp.unlink(missing_ok=True)
    return {"ok": True, "n": n}


@app.post("/api/upload/{upid}/finish")
def upload_finish(upid: str):
    meta = _up_get(upid)
    _need_verified()
    d = _up_root() / f"up-{upid}"
    with _up_lock:                                    # two "finish" calls for one upload make one video, not two
        if not (d / "meta.json").is_file():
            raise HTTPException(404, "This upload has expired. Start it again.")
        parts = [d / f"{i:05d}.part" for i in range(meta["parts"])]
        missing = [i for i, p in enumerate(parts) if not p.is_file()]
        if missing:
            raise HTTPException(409, f"Piece {missing[0] + 1} of {meta['parts']} has not arrived yet.")
        if sum(p.stat().st_size for p in parts) != meta["size"]:
            raise HTTPException(400, "The pieces do not add up to the file.")
        try:
            with _create_lock:
                _job_slots()
                job = jobs.create({"type": "file", "path": "", "name": meta["name"]}, meta["options"], enqueue=False,
                                  creator=meta["creator"] or None)
        except (ValueError, TypeError):
            raise HTTPException(400, "Those options aren't valid.")
        dest = jobs.job_dir(job["id"]) / ("source" + meta["ext"])
        try:
            with dest.open("wb") as out:
                for p in parts:
                    with p.open("rb") as src:
                        shutil.copyfileobj(src, out, 4 * 1024 * 1024)
        except OSError:
            jobs.delete(job["id"])
            raise HTTPException(507, "There wasn't room to save this file. Delete some older videos and try again.")
        shutil.rmtree(d, ignore_errors=True)
    _disk.pop(ctx.uid(), None)
    job["source"]["path"] = str(dest)
    jobs.enqueue(job)
    return jobs.public(job)


@app.delete("/api/upload/{upid}")
def upload_cancel(upid: str):
    _up_get(upid)
    shutil.rmtree(_up_root() / f"up-{upid}", ignore_errors=True)
    return {"ok": True}


@app.post("/api/jobs/{jid}/cancel")
def cancel_job(jid: str):
    job = _job_or_404(jid)
    if job["status"] in ("queued", "running"):
        jobs.cancel(jid)
        return {"ok": True, "status": "cancelled", "job": jobs.public(jobs.get(jid) or job)}
    if job["status"] == "live" or jid in live.SESSIONS:
        live.stop_session(jid)
        return {"ok": True, "status": "stopped", "job": jobs.public(jobs.get(jid) or job)}
    return {"ok": True, "status": job["status"], "job": jobs.public(job)}


@app.post("/api/jobs/{jid}/clip-anyway")
def clip_anyway(jid: str):
    """The AI found nothing clip-worthy: look again, and this time take the best moments there are. The transcript
    is reused; only the AI looks again."""
    job = jobs.get(jid)
    if not job:
        raise HTTPException(404, "No such video")
    if job.get("kind") == "live":
        raise HTTPException(400, "For live recordings, use Clip now while it is recording.")
    if job["status"] in ("queued", "running", "live"):
        raise HTTPException(400, "This video is still being worked on.")
    if any(c.get("status") == "done" for c in job.get("clips", [])):
        raise HTTPException(400, "This video already has clips.")
    if not (jobs.job_dir(jid) / "words.json").is_file():
        raise HTTPException(400, "This video has no transcript to look at again. Add it again to make clips.")
    if (job.get("source") or {}).get("type") != "url" and not jobs._source_files(job):
        raise HTTPException(400, "The original upload is no longer on our server. Upload the video again to clip it.")
    _job_slots()
    _need_ai()
    job["options"]["force"] = True
    job.update(status="queued", stage="Waiting to look again", progress=0.0, error=None)
    jobs.enqueue(job)
    creators.log(job["creator"], f"Clip anyway asked for: {job.get('title') or 'a video'}") if job.get("creator") else None
    return jobs.public(job)


@app.post("/api/jobs/{jid}/clips/{cid}/render")
def rerender(jid: str, cid: str, body: dict = Body(...)):
    job = _job_or_404(jid)
    clip = next((c for c in job["clips"] if c["id"] == cid), None)
    if not clip:
        raise HTTPException(404, "No such clip")
    if job["status"] in ("queued", "running") or clip.get("status") in ("queued", "rendering"):
        raise HTTPException(409, "This clip is still being made. Try again when it has finished.")
    _throttle("render:" + ctx.uid(), 20, 600, "That's a lot of re-makes in a short time. Wait a few minutes.")
    try:
        jobs.request_render(jid, cid, body)
    except (ValueError, TypeError) as e:
        raise HTTPException(400, str(e))
    return jobs.public(job)


def _clip_or_404(jid: str, cid: str):
    job = _job_or_404(jid)
    clip = next((c for c in job["clips"] if c["id"] == cid), None)
    if not clip:
        raise HTTPException(404, "No such clip")
    return job, clip


@app.put("/api/jobs/{jid}/clips/{cid}/text")
def clip_text(jid: str, cid: str, body: dict = Body(...)):
    """Save a clip's title, description and hashtags. The video is not made again."""
    job, clip = _clip_or_404(jid, cid)
    _throttle("cliptext:" + ctx.uid(), 120, 600)
    try:
        jobs.save_post_text(job, clip, body)
    except (ValueError, TypeError) as e:
        raise HTTPException(400, str(e))
    return jobs.public(job)


@app.post("/api/jobs/{jid}/clips/{cid}/write")
def clip_write(jid: str, cid: str):
    """Ask the AI for a new title, description and hashtags for one clip. Returned to the page, not saved."""
    job, clip = _clip_or_404(jid, cid)
    _throttle("clipwrite:" + ctx.uid(), 20, 600, "That's a lot of rewrites in a short time. Wait a few minutes.")
    usage.set_context(job.get("creator"), job.get("title") or "")
    try:
        return brain.post_text(jobs.spoken_in(job, clip), job.get("title") or "", job.get("uploader") or "",
                               game=job.get("game") or None)
    except ValueError as e:
        raise HTTPException(400, str(e))
    except RuntimeError as e:
        raise HTTPException(503, str(e))


@app.post("/api/jobs/{jid}/retry")
def retry_job(jid: str):
    _job_or_404(jid)
    try:
        updated = jobs.retry_job(jid)
        return {"ok": True, "job": jobs.public(updated)}
    except Exception as e:
        raise HTTPException(400, str(e))


@app.post("/api/jobs/{jid}/clips/{cid}/retry")
def retry_clip(jid: str, cid: str):
    _clip_or_404(jid, cid)
    try:
        jobs.request_render(jid, cid, {})
        job = _job_or_404(jid)
        return {"ok": True, "job": jobs.public(job)}
    except Exception as e:
        raise HTTPException(400, str(e))


@app.patch("/api/jobs/{jid}/clips/{cid}")
def edit_clip_text(jid: str, cid: str, body: dict = Body(...)):
    job = _job_or_404(jid)
    if not any(c["id"] == cid for c in job["clips"]):
        raise HTTPException(404, "No such clip")
    jobs.update_text(jid, cid, body)
    return jobs.public(job)


@app.post("/api/jobs/{jid}/clips/{cid}/copy")
def copy_clip(jid: str, cid: str, body: dict = Body(...)):
    job = _job_or_404(jid)
    clip = next((c for c in job["clips"] if c["id"] == cid), None)
    if not clip:
        raise HTTPException(404, "No such clip")
    if job["status"] in ("queued", "running") or clip.get("status") in ("queued", "rendering"):
        raise HTTPException(409, "This clip is still being made. Try again when it has finished.")
    _throttle("render:" + ctx.uid(), 20, 600, "That's a lot of re-makes in a short time. Wait a few minutes.")
    try:
        new = jobs.copy_clip(jid, cid, body)
    except (ValueError, TypeError) as e:
        raise HTTPException(400, str(e))
    return {"job": jobs.public(job), "clip": new}


@app.delete("/api/jobs/{jid}")
def delete_job(jid: str, keep_clips: int = 0):
    job = _job_or_404(jid)
    if job["status"] in ("queued", "running", "live") or jid in live.SESSIONS:
        if keep_clips:
            raise HTTPException(409, "This is still being worked on. Stop it or wait for it to finish first.")
        if job["status"] in ("queued", "running"):
            jobs.cancel(jid)
        elif job["status"] == "live" or jid in live.SESSIONS:
            live.stop_session(jid)
    if keep_clips:
        account.drop_video(jid)              # the video goes, the clips made from it stay
    else:
        jobs.delete(jid)
    return {"ok": True, "kept": bool(keep_clips)}


def _pairs(v, limit=300) -> list:
    """[[video id, clip id], ...] from the page, checked."""
    out = []
    for x in (v if isinstance(v, list) else [])[:limit]:
        if isinstance(x, (list, tuple)) and len(x) == 2 and all(isinstance(y, str) and re.fullmatch(r"[\w\-]{1,60}", y) for y in x):
            out.append((x[0], x[1]))
    return out


@app.delete("/api/jobs/{jid}/clips/{cid}")
def delete_clip(jid: str, cid: str):
    _job_or_404(jid)
    try:
        if not account.delete_clip(jid, cid):
            raise HTTPException(404, "No such clip")
    except account.Busy as e:
        raise HTTPException(409, str(e))
    return {"ok": True}


@app.post("/api/bulk/delete")
def bulk_delete(body: dict = Body(...)):
    _throttle("bulkdel:" + ctx.uid(), 30, 600)
    vids = [x for x in (body.get("videos") if isinstance(body.get("videos"), list) else [])[:300]
            if isinstance(x, str) and re.fullmatch(r"[\w\-]{8,60}", x)]
    return account.delete_many(vids, _pairs(body.get("clips")), keep_clips=bool(body.get("keep_clips")))


@app.get("/api/clips.zip")
def clips_zip(ids: str = ""):
    """Many clips as one download. `ids` is video.clip pairs separated by commas."""
    _throttle("zip:" + ctx.uid(), 12, 600, "Give it a moment: you just downloaded several groups of clips.")
    pairs = _pairs([p.split(".", 1) for p in ids.split(",") if "." in p][:300])
    try:
        f = account.zip_clips(pairs)
    except ValueError as e:
        raise HTTPException(400, str(e))
    from starlette.background import BackgroundTask
    return FileResponse(f, filename=f"peakcut-clips-{len(pairs)}.zip", media_type="application/zip",
                        headers={"Cache-Control": "private, no-store"}, background=BackgroundTask(lambda: f.unlink(missing_ok=True)))


@app.delete("/api/creators/{cid}")
def delete_creator(cid: str, keep_videos: int = 0):
    _throttle("cdel:" + ctx.uid(), 30, 600)
    try:
        r = account.delete_creator(cid, keep_videos=bool(keep_videos))
    except account.Busy as e:
        raise HTTPException(409, str(e))
    if not r.get("ok"):
        raise HTTPException(404, "No such streamer")
    return r


@app.post("/api/account/delete")
def delete_my_account(request: Request, body: dict = Body(...)):
    """Deletes the signed-in account and everything in it. The page asks for the email to be typed, so it cannot
    happen by a stray click or a request the person did not mean to make."""
    me_ = _me(request)
    if str(body.get("confirm") or "").strip().lower() != me_.email.lower():
        raise HTTPException(400, "Type your email address exactly to confirm.")
    try:
        account.delete_account(me_.id)
    except account.Busy as e:
        raise HTTPException(409, str(e))
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(auth.cookie_args("x")["key"], path="/")
    return resp


@app.get("/api/jobs/{jid}/thumb")
def api_job_thumb(jid: str):
    job = _job_or_404(jid)
    f = Path(job["dir"]) / "clips" / "thumb.jpg"
    if not f.is_file():
        raise HTTPException(404)
    return FileResponse(f, headers={"Cache-Control": "private, max-age=300"})


@app.get("/media/{jid}/{name}")
def media_file(jid: str, name: str, download: int = 0):
    if not re.fullmatch(r"[\w\-]+\.(mp4|jpg)", name):
        raise HTTPException(404)
    job = _job_or_404(jid)
    f = Path(job["dir"]) / "clips" / name
    if not f.is_file() and name.endswith(".jpg"):
        alt = Path(job["dir"]) / name
        if alt.is_file():
            f = alt
    if not f.is_file():
        raise HTTPException(404)
    save_as = name
    if download and name.endswith(".mp4"):
        # a clip is saved under its title, not "clip01.mp4", the same as when several are downloaded as a zip
        clip = next((c for c in job.get("clips", []) if Path(str(c.get("file") or "")).name == name), None)
        if clip:
            save_as = account.clip_title_name(clip, Path(name).stem) + ".mp4"
    return FileResponse(f, filename=save_as if download else None, headers={"Cache-Control": "private, max-age=300"})


# ================================================================ creators and live recording
def _channel_ok(body: dict):
    links = [str(body.get("channel") or "").strip()]
    chs = body.get("channels")
    if chs is not None and not isinstance(chs, dict):
        raise HTTPException(400, "Bad channel list.")
    for plat, url in (chs or {}).items():
        url = str(url or "").strip()
        if url and creators.platform_key(url) != plat:
            raise HTTPException(400, f"That link isn't a {plat.title()} channel.")
        links.append(url)
    for ch in links:
        if ch and not media.site_allowed(live.normalize(ch), allow_gdrive=False):
            raise HTTPException(400, "Channel links must be from YouTube, Twitch or Kick.")


@app.get("/api/admin/email-preview")
def email_preview(request: Request, kind: str = "verify"):
    """What account emails look like, for admins."""
    from . import mailer
    _admin(request)
    if kind == "reset":
        page = mailer.preview("Reset your password", "Someone asked to reset the password for this KLYP STUDIO account. If that was you, choose a new one below.",
                              "Choose a new password", config.PUBLIC_URL + "/reset?t=example",
                              "The link works for one hour. If you didn't ask for this, ignore this email and your password stays the same.")
    else:
        page = mailer.preview()
    return HTMLResponse(page, headers={"Cache-Control": "no-store"})


@app.post("/api/admin/test-email")
def test_email(request: Request):
    """Send the confirm-email template to the admin, to check the email service works."""
    from . import mailer
    me_ = _admin(request)
    if not mailer.ready():
        raise HTTPException(400, "No email service is set up yet. Add the PEAKCUT_SMTP settings to .env first.")
    mailer.send(me_.email, "KLYP STUDIO test email", "Your emails are working",
                "This is a test from your KLYP STUDIO server. Account emails like this one will now reach people.",
                "Open KLYP STUDIO", config.PUBLIC_URL + "/app", "You can ignore this message.")
    return {"sent_to": me_.email}


@app.post("/api/feedback")
def send_feedback(request: Request, body: dict = Body(...)):
    from . import feedback
    u = _me(request)
    try:
        auth.throttle("feedback:" + u.id, 10, 3600)
        return feedback.submit(u.id, str(body.get("kind", "")), str(body.get("message", "")),
                               str(body.get("page", "")), str(body.get("context", "")))
    except auth.AuthError:
        raise HTTPException(429, "You've sent a lot of messages in the last hour. Try again a bit later.")
    except feedback.Refused as e:
        raise HTTPException(400, str(e))


@app.get("/api/admin/feedback")
def admin_feedback(request: Request, status: str = ""):
    from . import feedback
    _admin(request)
    return feedback.listing(status)


@app.post("/api/admin/feedback/seen")
def admin_feedback_seen(request: Request, body: dict = Body(...)):
    """The admin has these messages on screen, so they stop counting as new."""
    from . import feedback
    _admin(request)
    try:
        return {"seen": feedback.mark_seen(body.get("ids"))}
    except feedback.Refused as e:
        raise HTTPException(400, str(e))


@app.post("/api/admin/feedback/remove")
def admin_feedback_remove(request: Request, body: dict = Body(...)):
    from . import feedback
    me_ = _admin(request)
    try:
        return {"removed": feedback.remove(body.get("ids"), me_.id)}
    except feedback.Refused as e:
        raise HTTPException(400, str(e))


@app.post("/api/admin/feedback/{fid}")
def admin_feedback_status(request: Request, fid: int, body: dict = Body(...)):
    from . import feedback
    _admin(request)
    try:
        feedback.set_status(fid, str(body.get("status", "")))
    except feedback.Refused as e:
        raise HTTPException(400, str(e))
    return {"ok": True}


@app.get("/api/notifications")
def notifications_list():
    from . import notices
    return notices.mine()


@app.post("/api/notifications/read")
def notifications_read():
    from . import notices
    notices.read_all()
    return {"ok": True}


@app.get("/api/me/photo")
def my_photo(request: Request):
    u = _me(request)
    got = auth.photo(u.id) if u else None
    if not got:
        raise HTTPException(404)
    return FileResponse(got[0], media_type=got[1], headers={"Cache-Control": "private, max-age=86400"})


@app.get("/api/channel-preview")
def channel_preview(request: Request, url: str = ""):
    url = url.strip()[:300]
    if not url or not media.site_allowed(live.normalize(url), allow_gdrive=False):
        raise HTTPException(400, "Paste a YouTube, Twitch or Kick channel link.")
    try:
        auth.throttle(f"chanprev:{_me(request).id}", 12, 60)
    except auth.AuthError:
        raise HTTPException(429, "Too many lookups at once. Wait a moment.")
    try:
        return _lookup(profiles.preview, url)
    except ValueError as e:
        raise HTTPException(422, str(e))
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(422, "Couldn't open that channel. Check the link.")


# ================================================================ Live now: find a streamer, clip them 24/7
@app.get("/api/discover/img")
def discover_img(u: str = "", w: int = 160):
    """Streamers' and campaigns' pictures, fetched from the platforms' own image servers only (discover.IMG_HOSTS)."""
    try:
        got = discover.image(u[:600], w)
    except Exception:  # noqa: BLE001
        got = None
    if not got:
        raise HTTPException(404)
    return Response(got[0], media_type=got[1], headers={"Cache-Control": "private, max-age=" + ("240" if "previews-ttv" in u else "3600")})


@app.get("/api/discover/live")
def discover_live(lang: str = "en", kind: str = "gaming"):
    _throttle("disc:" + ctx.uid(), 40, 60)
    try:
        return {"streams": discover.top_live(lang, kind), "langs": discover.LANGS}
    except Exception:  # noqa: BLE001
        raise HTTPException(503, "Couldn't reach Twitch just now. Try again in a minute.")


@app.get("/api/discover/gta")
def discover_gta():
    _throttle("disc:" + ctx.uid(), 40, 60)
    try:
        return {"streams": discover.game_live()}
    except Exception:  # noqa: BLE001
        raise HTTPException(503, "Couldn't reach Twitch just now. Try again in a minute.")


@app.get("/api/discover/famous")
def discover_famous():
    _throttle("disc:" + ctx.uid(), 40, 60)
    try:
        return {"streamers": discover.famous(), "groups": discover.GROUPS, "max_live": config.MAX_LIVE_PER_USER}
    except Exception:  # noqa: BLE001
        raise HTTPException(503, "Couldn't load the streamers just now. Try again in a minute.")


@app.get("/api/discover/search")
def discover_search(q: str = ""):
    _throttle("dsearch:" + ctx.uid(), 30, 60, "Searching too fast. Wait a moment.")
    try:
        return {"results": _lookup(discover.search, q)}
    except HTTPException:
        raise
    except Exception:  # noqa: BLE001
        raise HTTPException(503, "Search isn't working just now. Try again in a minute.")


@app.get("/api/campaigns")
def campaign_list():
    """Clipping campaigns to earn from (read from Content Rewards' public page, kept 30 minutes)."""
    _throttle("camp:" + ctx.uid(), 30, 60)
    try:
        return {"campaigns": campaigns.listing(), "source": campaigns.SOURCE}
    except Exception:  # noqa: BLE001
        raise HTTPException(503, "Couldn't load the campaigns just now. Try again in a few minutes.")


@app.get("/api/campaigns/{camp}")
def campaign_one(camp: str):
    """One campaign's brief: the full description, pay on each platform, and how much more there is after joining."""
    _throttle("camp1:" + ctx.uid(), 60, 60)
    try:
        return campaigns.detail(camp)
    except LookupError:
        raise HTTPException(404, "That campaign isn't listed any more.")
    except Exception:
        raise HTTPException(503, "Couldn't load that campaign just now. Try again in a few minutes.")


def _campaign_done(cid: str, c: dict, e: dict, added: list, what: str) -> dict:
    if cid:
        creators.log(cid, f"{what}: {e['name']}")
    for x in creators.all_creators():          # running recordings follow from their next clip on
        if x.get("campaign_use") == e["key"] or x["id"] == cid:
            live.follow_campaign(x)
    return {"creator": c, "campaign": e, "tags": added, "campaigns": creators.lib_all()}


def _campaign_or_404(cid: str, key: str):
    c = creators.get(cid) if cid else None
    e = creators.campaign(c, key)
    if not e:
        raise HTTPException(404, "That campaign isn't in your campaigns any more.")
    return c, e


# ---- My campaigns: set up once, used by any streamer, video or recording
def _usage() -> dict:
    out = {}
    for e in creators.lib_all():
        out[e["key"]] = {"streamers": [], "videos": 0, "clips": 0, "posted": 0, "planned": 0}
    for c in creators.all_creators():
        for k in c.get("campaign_keys", []):
            if k in out:
                out[k]["streamers"].append({"id": c["id"], "name": c["name"], "use": c.get("campaign_use") == k})
    for j in jobs.list_jobs():
        u = out.get(j.get("campaign") or "")
        if not u:
            continue
        u["videos"] += 1
        for cl in j.get("clips", []):
            if cl.get("status") != "done":
                continue
            u["clips"] += 1
            st = [p.get("status") for p in (cl.get("posts") or {}).values()]
            u["posted"] += "posted" in st
            u["planned"] += any(x in ("scheduled", "posting") for x in st)
    return out


@app.get("/api/templates")
def list_templates():
    return templates.all_templates()


def _tpl_err(fn, *a):
    try:
        return fn(*a)
    except KeyError:
        raise HTTPException(404, "That style isn't there any more.")
    except ValueError as er:
        raise HTTPException(400, str(er))


@app.post("/api/templates")
def add_template(body: dict = Body(...)):
    _throttle("tpl:" + ctx.uid(), 60, 600)
    t = _tpl_err(templates.add, body)
    return {**templates.all_templates(), "saved": t["id"]}


def _restyle():
    """A style changed: running recordings make their next clips with it straight away, and clips still waiting
    to be made in any video take it too."""
    for c in creators.all_creators():
        if live.active_for(c["id"]):
            live.follow_campaign(creators.get(c["id"]))
    jobs.restyle()


@app.put("/api/templates/{tid}")
def edit_template(tid: str, body: dict = Body(...)):
    _throttle("tpl:" + ctx.uid(), 120, 600)
    _tpl_err(templates.edit, tid, body)
    _restyle()
    return {**templates.all_templates(), "saved": tid}


@app.delete("/api/templates/{tid}")
def drop_template(tid: str):
    _tpl_err(templates.drop, tid)
    for c in creators.all_creators():          # streamers that used it go back to the default template
        if c.get("template") == tid:
            creators.update(c["id"], {"template": ""})
    _restyle()
    return templates.all_templates()


@app.post("/api/templates/{tid}/default")
def default_template(tid: str):
    _tpl_err(templates.set_default, tid)
    _restyle()
    return templates.all_templates()


@app.get("/api/templates/sample.{ext}")
def style_sample(ext: str):
    """The ten seconds of video (its first picture, and a blurred one) that style previews play."""
    if ext not in ("mp4", "jpg", "blur.jpg"):
        raise HTTPException(404)
    try:
        mp4, jpg = templates.sample()
        if ext == "jpg":
            templates.sample_cam()
    except Exception:  # noqa: BLE001
        raise HTTPException(404, "No sample yet")
    f = mp4 if ext == "mp4" else jpg if ext == "jpg" else jpg.with_name("style-sample-blur.jpg")
    return FileResponse(f, media_type="video/mp4" if ext == "mp4" else "image/jpeg", headers={"Cache-Control": "private, max-age=86400"})


@app.post("/api/templates/sample/cam")
def style_sample_cam():
    """Find the streamer's cam in the preview video again, now (to try the AI on it)."""
    _throttle("tplcam:" + ctx.uid(), 20, 600)
    try:
        templates.sample()
        (config.user_dir(ctx.uid()) / "style-sample-cam.json").unlink(missing_ok=True)
        cam = templates.sample_cam()
    except Exception:  # noqa: BLE001
        raise HTTPException(400, "Couldn't read your preview video. Pick another one in Preview video.")
    return {**templates.all_templates(), "found": bool(cam)}


@app.get("/api/templates/videos")
def style_videos():
    """Your videos and recordings that style previews can play."""
    return {"videos": templates.sample_videos()}


@app.get("/api/templates/videos/{jid}/thumb.jpg")
def style_video_thumb(jid: str):
    f = templates.video_thumb(jid)
    if not f:
        raise HTTPException(404)
    return FileResponse(f, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=86400"})


@app.post("/api/templates/videos/{jid}")
def style_video_pick(jid: str):
    """Style previews play this video from now on."""
    _throttle("tplvid:" + ctx.uid(), 20, 600)
    try:
        cam = templates.pick_sample(jid)
    except KeyError as e:
        raise HTTPException(404, str(e.args[0]))
    except Exception:  # noqa: BLE001
        raise HTTPException(400, "Couldn't read that video. Try another one.")
    return {**templates.all_templates()}


def _creator_or_404(cid):
    try:
        c = creators.get(cid)
    except ValueError:
        c = None
    if not c:
        raise HTTPException(404, "No such streamer")
    return c


@app.get("/api/creators/{cid}/cam-frame.jpg")
def creator_cam_frame(cid: str):
    """A recent picture of the streamer's stream, to see and set where their cam is."""
    c = _creator_or_404(cid)
    srcs = jobs.sources_of(c["id"], 3)
    if not srcs:
        raise HTTPException(404, "No video of this streamer yet.")
    out = creators.root(c["id"]) / "cam-frame.jpg"
    if not out.is_file() or time.time() - out.stat().st_mtime > 6 * 3600:
        try:
            media.run(["ffmpeg", "-y", "-v", "error", "-ss", "2", "-i", srcs[0], "-frames:v", "1", "-vf", "scale=1280:720", "-q:v", "4", str(out)], timeout=60)
        except Exception:  # noqa: BLE001
            raise HTTPException(404, "Couldn't read a picture from this streamer's video.")
    return FileResponse(out, media_type="image/jpeg", headers={"Cache-Control": "no-store"})


@app.post("/api/creators/{cid}/cam/find")
def creator_cam_find(cid: str):
    """Look for the streamer's cam in their newest videos again."""
    from . import facecam
    c = _creator_or_404(cid)
    _throttle("camfind:" + ctx.uid(), 20, 600)
    srcs = jobs.sources_of(c["id"], 6)
    if not srcs:
        raise HTTPException(400, "Clip a video or a live stream of this streamer first, then their cam can be found.")
    box = facecam.find(srcs, 12)
    c = creators.update(c["id"], {"cam": box, "cam_auto": bool(box), "cam_none": not box})
    return {"creator": c, "found": bool(box)}


@app.get("/fonts/{name}")
def caption_font(name: str):
    """The caption fonts, so the template preview draws with the same letters as the clips."""
    if name not in templates.FONTS.values():
        raise HTTPException(404, "No such font")
    return FileResponse(Path(render.__file__).resolve().parent / "fonts" / name, media_type="font/ttf",
                        headers={"Cache-Control": "public, max-age=604800"})


@app.get("/api/my-campaigns")
def my_campaigns():
    return {"campaigns": creators.lib_all(), "usage": _usage()}


@app.post("/api/my-campaigns")
def my_campaign_add(body: dict = Body(...)):
    """A campaign joins My campaigns: a listed one by "id" (its name, link, pay and brief filled in), or one set up
    by hand. It waits to be set up (logo, hashtags) before anything uses it."""
    _throttle("ccamp:" + ctx.uid(), 60, 600)
    entry = _listed_or_hand(body)
    try:
        e, tags = creators.lib_add(entry)
    except ValueError as er:
        raise HTTPException(400, str(er))
    return _campaign_done("", None, e, tags, "Campaign added")


@app.put("/api/my-campaigns/{key}")
def my_campaign_edit(key: str, body: dict = Body(...)):
    _throttle("ccamp:" + ctx.uid(), 60, 600)
    try:
        e, added = creators.lib_edit(key, body)
    except KeyError:
        raise HTTPException(404, "That campaign isn't in your campaigns any more.")
    except ValueError as er:
        raise HTTPException(400, str(er))
    return _campaign_done("", None, e, added, "Campaign changed")


@app.delete("/api/my-campaigns/{key}")
def my_campaign_drop(key: str):
    try:
        e = creators.lib_drop(key)
    except KeyError:
        raise HTTPException(404, "That campaign isn't in your campaigns any more.")
    return {"campaign": e, "campaigns": creators.lib_all()}


def _listed_or_hand(body: dict) -> dict:
    camp = str(body.get("id") or "")
    if not camp:
        return {k: body.get(k) for k in ("name", "url", "rate", "brief")}
    try:
        return campaigns.for_creator(camp)
    except LookupError:
        raise HTTPException(404, "That campaign isn't listed any more.")
    except Exception:
        raise HTTPException(503, "Couldn't load that campaign just now. Try again in a few minutes.")


@app.post("/api/creators/{cid}/campaigns")
def creator_campaign_add(cid: str, body: dict = Body(...)):
    """Add a campaign to a creator; a creator can be clipped for several. With "id" it is a listed campaign and its
    name, link, pay and brief are filled in; without, it is set up by hand (name, url, rate, brief). The hashtags
    in the brief go onto every post."""
    _throttle("ccamp:" + ctx.uid(), 60, 600)
    if not creators.get(cid):
        raise HTTPException(404, "No such streamer")
    entry = _listed_or_hand(body)
    try:
        return _campaign_done(cid, *creators.add_campaign(cid, entry), "Campaign added")
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.put("/api/creators/{cid}/campaigns/{key}")
def creator_campaign_edit(cid: str, key: str, body: dict = Body(...)):
    _throttle("ccamp:" + ctx.uid(), 60, 600)
    try:
        return _campaign_done(cid, *creators.edit_campaign(cid, key, body), "Campaign changed")
    except KeyError:
        raise HTTPException(404, "That campaign isn't on this streamer any more.")
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.delete("/api/creators/{cid}/campaigns/{key}")
def creator_campaign_drop(cid: str, key: str):
    try:
        c, e = creators.drop_campaign(cid, key)
    except KeyError:
        raise HTTPException(404, "That campaign isn't on this streamer any more.")
    return _campaign_done(cid, c, e, [], "Campaign removed")


@app.post("/api/my-campaigns/{key}/logo/brand")
def my_campaign_logo_brand(key: str):
    campaign_logo_brand("", key)
    return creators.campaign(None, key)


@app.post("/api/creators/{cid}/campaigns/{key}/logo/brand")
def campaign_logo_brand(cid: str, key: str):
    """Use the picture a listed campaign's brand shows on its page as that campaign's clip logo."""
    _throttle("logo:" + ctx.uid(), 20, 600)
    c, e = _campaign_or_404(cid, key)
    try:
        got = campaigns.brand_logo(e["id"]) if e["id"] else None
    except Exception:
        got = None
    ext = {"image/webp": ".webp", "image/png": ".png", "image/jpeg": ".jpg", "image/gif": ".gif"}.get(got[1]) if got else None
    if not ext or len(got[0]) > MAX_LOGO_MB * 1024 * 1024:
        raise HTTPException(404, "This campaign has no brand picture to use. Upload the logo from its brief instead.")
    name = f"logo-{key}{ext}"
    (creators.lib_logo_dir() / name).write_bytes(got[0])
    return creators.set_logo(cid, key, name)


@app.post("/api/discover/follow")
def discover_follow(body: dict = Body(...)):
    """Clip this streamer 24/7: add them as a creator (or use the one already added) with auto-record on, and if
    they are live right now, start recording straight away. With "record": false they are only added: nothing is
    recorded and auto-record stays as it is, until the person says so."""
    only_add = body.get("record") is False
    _throttle("dfollow:" + ctx.uid(), 20, 600)
    name = re.sub(r"\s+", " ", str(body.get("name") or "")).strip()[:60]
    raw = body.get("channels")
    if not name or not isinstance(raw, dict):
        raise HTTPException(400, "Pick a streamer first.")
    chs = {k: creators.channel_link(str(v).strip()[:300]) for k, v in raw.items() if k in creators.PLATFORMS and str(v or "").strip()}
    if not chs:
        raise HTTPException(400, "Pick a streamer first.")
    _channel_ok({"channels": chs})
    want = {u.rstrip("/").lower() for u in chs.values()}
    mine = next((c for c in creators.all_creators() if want & {u.rstrip("/").lower() for u in c["channels"].values()}), None)
    try:
        if mine:
            c = creators.update(mine["id"], {"channels": {**chs, **mine["channels"]}, **({} if only_add else {"auto_watch": True})})
        else:
            if len(creators.all_creators()) >= config.MAX_CREATORS:
                raise HTTPException(400, f"This server allows {config.MAX_CREATORS} creators per account.")
            first = chs.get(str(body.get("live_on") or "")) or next(iter(chs.values()))
            c = creators.create({"name": name, "channels": chs, "channel": first, "auto_watch": not only_add})
            creators.log(c["id"], "Added from the suggestions" if only_add else "Added from Live now: clipping 24/7 whenever they go live")
    except ValueError as e:
        raise HTTPException(400, str(e))
    profiles.refresh(c["id"], force=True)
    s = live.active_for(c["id"])
    if s:
        s.settings = c
    if only_add:
        return {"creator": c, "existed": bool(mine), "recording": bool(s), "waiting_for": ""}
    others = [x["name"] for x in creators.all_creators() if x["id"] != c["id"] and live.active_for(x["id"])]
    waiting = others[0] if not s and len(others) >= config.MAX_LIVE_PER_USER else ""
    if not s and not waiting:
        live.check_now(c["id"])
    return {"creator": c, "existed": bool(mine), "recording": bool(s), "waiting_for": waiting}


@app.get("/api/creators/{cid}/avatar")
def creator_avatar(cid: str, p: str = ""):
    c = creators.get(cid)
    if not c:
        raise HTTPException(404)
    key = p if p in creators.PLATFORMS else creators.platform_key(c["channel"])
    prof = (c.get("profiles") or {}).get(key) or {}
    f = creators.root(cid) / f"avatar-{key}.img"
    if not f.is_file() or prof.get("pic") not in ("image/jpeg", "image/png", "image/webp"):
        raise HTTPException(404)
    return FileResponse(f, media_type=prof["pic"], headers={"Cache-Control": "private, max-age=86400"})


MAX_LOGO_MB = 25


@app.post("/api/my-campaigns/{key}/logo")
async def my_campaign_logo(key: str, file: UploadFile = File(...)):
    await campaign_logo("", key, file)
    return creators.campaign(None, key)


@app.post("/api/creators/{cid}/campaigns/{key}/logo")
async def campaign_logo(cid: str, key: str, file: UploadFile = File(...)):
    """A campaign's logo: a picture, an animated GIF or a short video, put on every clip made for that campaign."""
    _throttle("logo:" + ctx.uid(), 20, 600)
    _campaign_or_404(cid, key)
    ext = Path(file.filename or "").suffix.lower()
    if ext not in creators.LOGO_TYPES:
        raise HTTPException(400, "Upload a PNG, JPG, WebP or GIF picture, or an MP4, MOV or WebM video.")
    dest = creators.lib_logo_dir() / f"logo-{key}{ext}"
    tmp = dest.with_suffix(ext + ".part")
    size = 0
    try:
        with tmp.open("wb") as f:
            while chunk := await file.read(1 << 20):
                size += len(chunk)
                if size > MAX_LOGO_MB * 1024 * 1024:
                    raise HTTPException(413, f"That logo is too big. The limit is {MAX_LOGO_MB} MB.")
                f.write(chunk)
        def picture(path):          # a logo has no sound: only ask whether ffmpeg can read a picture out of it
            out = media.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height",
                             "-of", "json", str(path)])
            st = (json.loads(out).get("streams") or [{}])[0]
            return {"width": int(st.get("width") or 0), "height": int(st.get("height") or 0)}
        try:
            meta = await run_in_threadpool(picture, tmp)
        except Exception:  # noqa: BLE001
            meta = {}
        if not meta.get("width") or not meta.get("height"):
            raise HTTPException(400, "That file couldn't be read as a picture or video. Try a PNG with a see-through background.")
        tmp.replace(dest)
    finally:
        tmp.unlink(missing_ok=True)
    c = creators.set_logo(cid, key, dest.name)
    if cid:
        creators.log(cid, f"Logo added to {creators.campaign(c, key)['name']}: it goes on that campaign's new clips")
    return c


@app.delete("/api/my-campaigns/{key}/logo")
def my_campaign_logo_remove(key: str):
    _campaign_or_404("", key)
    creators.set_logo("", key, "")
    return creators.campaign(None, key)


@app.get("/api/my-campaigns/{key}/logo")
def my_campaign_logo_file(key: str):
    return campaign_logo_file("", key)


@app.delete("/api/creators/{cid}/campaigns/{key}/logo")
def campaign_logo_remove(cid: str, key: str):
    _campaign_or_404(cid, key)
    return creators.set_logo(cid, key, "")


@app.get("/api/creators/{cid}/campaigns/{key}/logo")
def campaign_logo_file(cid: str, key: str):
    f = creators.logo_path(None, key)
    if not f:
        raise HTTPException(404)
    kinds = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp", ".gif": "image/gif",
             ".mp4": "video/mp4", ".mov": "video/quicktime", ".webm": "video/webm"}
    return FileResponse(f, media_type=kinds.get(f.suffix.lower(), "application/octet-stream"), headers={"Cache-Control": "private, no-cache"})


@app.get("/api/creators")
def list_creators():
    return _creator_rows()


@app.post("/api/creators")
def new_creator(body: dict = Body(...)):
    _channel_ok(body)
    if len(creators.all_creators()) >= config.MAX_CREATORS:
        raise HTTPException(400, f"This server allows {config.MAX_CREATORS} creators per account.")
    try:
        c = creators.create(body)
    except ValueError as e:
        raise HTTPException(400, str(e))
    if c.get("channels"):
        profiles.refresh(c["id"], force=True)
    return c


@app.put("/api/creators/{cid}")
def edit_creator(cid: str, body: dict = Body(...)):
    _throttle("cedit:" + ctx.uid(), 60, 600)
    _channel_ok(body)
    try:
        c = creators.update(cid, body)
    except KeyError:
        raise HTTPException(404, "No such streamer")
    except ValueError as e:
        raise HTTPException(400, str(e))
    live.follow_campaign(c)     # new settings and the campaign in use apply to the running recording straight away
    if "channels" in body or "channel" in body:
        profiles.refresh(cid, force=True)
    if body.get("auto_watch") and c.get("auto_watch") and not live.active_for(cid):
        live.check_now(cid)    # if they are live right now, recording starts within seconds
    return c


@app.post("/api/creators/{cid}/live")
def go_live(cid: str, body: dict = Body(default={})):
    _need_verified()
    _need_ai()
    try:
        c = creators.get(cid)
    except ValueError:
        c = None
    if not c:
        raise HTTPException(404, "No such streamer")
    # the stream the user is watching, else where they are live right now, else the channel chosen in Setup
    on_air = [p["channel"] for k, p in (c.get("profiles") or {}).items() if p.get("live") and c["channels"].get(k) == p.get("channel")]
    asked = str((body or {}).get("channel") or "")
    url = asked if asked in c["channels"].values() else c["channel"] if c["channel"] in on_air or not on_air else on_air[0]
    if c.get("skip_stream"):                     # recording by hand again: auto-record is back to normal too
        c.pop("skip_stream", None)
        creators._write(c)
    try:
        return jobs.public(live.start_session(c, url))
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.post("/api/live/{jid}/stop")
def stop_live(jid: str, body: dict = Body(default={})):
    """Stop a recording. `auto` says what auto-record does next: "skip" waits for their next stream (it doesn't
    start this one again), "off" turns auto-record off, anything else leaves it as it is."""
    s = live.mine(jid)
    if not s:
        raise HTTPException(404, "This recording has already ended")
    cid, auto = s.job.get("creator"), str((body or {}).get("auto") or "")
    s.stop()
    if cid and auto in ("skip", "off"):
        c = creators.get(cid)
        if c:
            if auto == "off":
                creators.update(cid, {"auto_watch": False})
            else:
                c["skip_stream"] = True          # cleared by the watcher once they are seen offline
                creators._write(c)
    return {"ok": True}


@app.post("/api/live/{jid}/clip")
def clip_now(jid: str, body: dict = Body(...)):
    s = live.mine(jid)
    if not s or s.ended:
        raise HTTPException(404, "This recording has already ended")
    _throttle("clipnow:" + ctx.uid(), 6, 60, "Give it a moment: your last clips are still being made.")
    if len(s.manual) >= 3:
        raise HTTPException(429, "Give it a moment: your last clips are still being made.")
    try:
        s.clip_last(max(5, min(180, float(body.get("seconds", 30)))))
    except (ValueError, TypeError) as e:
        raise HTTPException(400, str(e))
    return {"ok": True}


# ================================================================ AI usage
@app.get("/api/usage")
def ai_usage():
    return usage.summary({c["id"]: c["name"] for c in creators.all_creators()})


# ---------------------------------------------------------------- the AI key and model, set from the dashboard
# Only the owner (or an admin, when accounts are on) reaches these. The key is never sent back to the page.
def _ai_error(e) -> str:
    return safe.friendly(e, 300).replace(ai.key() or "\0", "<key>")


@app.get("/api/ai")
def ai_get(request: Request):
    _admin(request)
    return ai.public()


@app.put("/api/ai")
def ai_put(request: Request, body: dict = Body(...)):
    _admin(request)
    k = body.get("key")
    try:
        out = ai.save(body.get("provider"), body.get("models"), body.get("base_url") or "",
                      None if k is None or (isinstance(k, str) and not k.strip() and not body.get("remove_key")) else str(k))
    except (ValueError, TypeError) as e:
        raise HTTPException(400, str(e))
    usage.forget_all()
    ctx.bump()
    return out


@app.delete("/api/ai/key")
def ai_remove_key(request: Request):
    _admin(request)
    out = ai.remove_key()
    usage.forget_all()
    ctx.bump()
    return out


@app.post("/api/ai/models")
def ai_models(request: Request, body: dict = Body(default={})):
    _admin(request)
    _throttle("aimodels:" + ctx.uid(), 30, 600)
    try:
        return {"models": ai.list_models(body.get("provider"), body.get("base_url"), body.get("key"))}
    except ValueError as e:
        raise HTTPException(400, str(e))
    except Exception as e:  # noqa: BLE001
        reason = ai.explain(e, str(body.get("provider") or ""))
        raise HTTPException(502, f"The service did not give its list of models. {reason}" if reason else
                            "The service did not give its list of models. Check the key, or type the model yourself.")


@app.post("/api/ai/test")
def ai_test(request: Request):
    _admin(request)
    _throttle("aitest:" + ctx.uid(), 20, 600)
    try:
        return ai.test()
    except ValueError as e:
        raise HTTPException(400, str(e))
    except Exception as e:  # noqa: BLE001
        raise HTTPException(502, ai.explain(e) or "The AI did not answer. Check the key and the model, then try again.")


@app.get("/api/ai/caption-quality")
def ai_caption_quality_get():
    return ai.caption_quality_info()


@app.put("/api/ai/caption-quality")
def ai_caption_quality_put(body: dict = Body(...)):
    try:
        out = ai.set_caption_quality(body.get("tier") or body.get("quality") or "")
        ctx.bump()
        return {"ok": True, **out}
    except ValueError as e:
        raise HTTPException(400, str(e))


# ---------------------------------------------------------------- Gemini Multi-Key Vault & Health Monitor (Unlimited)
@app.get("/api/gemini/keys")
def gemini_keys_list(request: Request, search: str = "", status: str = "", page: int = 1, per_page: int = 0):
    _admin(request)
    from . import gemini_store
    return gemini_store.get_vault().list_keys(search=search, status_filter=status, page=page, per_page=per_page)


@app.post("/api/gemini/keys")
def gemini_keys_add(request: Request, body: dict = Body(...)):
    _admin(request)
    from . import gemini_store
    try:
        k = gemini_store.get_vault().add_key(
            name=body.get("name", ""),
            raw_key=body.get("key", ""),
            priority=body.get("priority", "backup"),
            project_id=body.get("project_id", ""),
            model=body.get("model", "gemini-3.5-flash"),
            enabled=body.get("enabled", True),
        )
        ctx.bump()
        return {"ok": True, "key": k}
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.post("/api/gemini/keys/bulk-import")
def gemini_keys_bulk_import(request: Request, body: dict = Body(...)):
    _admin(request)
    from . import gemini_store
    text = body.get("text", "")
    model = body.get("model", "gemini-3.5-flash")
    project_id = body.get("project_id", "")
    auto_test = body.get("auto_test", True)
    res = gemini_store.get_vault().bulk_add_keys(
        raw_text=text, default_model=model, project_id=project_id, auto_test=auto_test
    )
    ctx.bump()
    return {"ok": True, **res}


@app.post("/api/gemini/keys/bulk-delete")
def gemini_keys_bulk_delete(request: Request, body: dict = Body(...)):
    _admin(request)
    from . import gemini_store
    kids = body.get("kids", [])
    if not isinstance(kids, list):
        raise HTTPException(400, "kids must be a list of key IDs.")
    count = gemini_store.get_vault().bulk_delete_keys(kids)
    ctx.bump()
    return {"ok": True, "deleted_count": count}


@app.post("/api/gemini/keys/reorder")
def gemini_keys_reorder(request: Request, body: dict = Body(...)):
    _admin(request)
    from . import gemini_store
    order = body.get("order", [])
    if isinstance(order, list):
        gemini_store.get_vault().reorder_keys(order)
        ctx.bump()
    return {"ok": True}


@app.put("/api/gemini/keys/{kid}")
def gemini_keys_update(kid: str, request: Request, body: dict = Body(...)):
    _admin(request)
    from . import gemini_store
    try:
        k = gemini_store.get_vault().update_key(
            kid=kid,
            name=body.get("name"),
            priority=body.get("priority"),
            enabled=body.get("enabled"),
            project_id=body.get("project_id"),
            model=body.get("model"),
            raw_key=body.get("key"),
            order=body.get("order"),
        )
        ctx.bump()
        return {"ok": True, "key": k}
    except KeyError as e:
        raise HTTPException(404, str(e))
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.delete("/api/gemini/keys/{kid}")
def gemini_keys_delete(kid: str, request: Request):
    _admin(request)
    from . import gemini_store
    try:
        gemini_store.get_vault().delete_key(kid)
        ctx.bump()
        return {"ok": True}
    except KeyError as e:
        raise HTTPException(404, str(e))


@app.api_route("/api/gemini/keys/{kid}/test", methods=["GET", "POST"])
def gemini_keys_test_one(kid: str, request: Request):
    _admin(request)
    from . import gemini_store
    try:
        res = gemini_store.get_vault().test_key(kid)
        return {"ok": True, "result": res}
    except KeyError as e:
        raise HTTPException(404, str(e))


@app.api_route("/api/gemini/keys/test-all", methods=["GET", "POST"])
def gemini_keys_test_all(request: Request):
    _admin(request)
    from . import gemini_store
    progress = gemini_store.get_vault().start_test_all_keys()
    return {"ok": True, "progress": progress}


@app.api_route("/api/gemini/keys/test-progress", methods=["GET"])
def gemini_keys_test_progress(request: Request):
    _admin(request)
    from . import gemini_store
    return {"ok": True, "progress": gemini_store.get_vault().get_test_progress()}


@app.api_route("/api/gemini/keys/test-cancel", methods=["POST"])
def gemini_keys_test_cancel(request: Request):
    _admin(request)
    from . import gemini_store
    prog = gemini_store.get_vault().cancel_test_all()
    return {"ok": True, "progress": prog}


@app.api_route("/api/gemini/keys/{kid}/primary", methods=["GET", "POST"])
def gemini_keys_set_primary(kid: str, request: Request):
    _admin(request)
    from . import gemini_store
    try:
        gemini_store.get_vault().set_primary(kid)
        ctx.bump()
        return {"ok": True}
    except KeyError as e:
        raise HTTPException(404, str(e))


@app.get("/api/gemini/monitor")
def gemini_monitor_get(request: Request):
    _admin(request)
    from . import gemini_store
    return gemini_store.get_vault().get_monitor_config()


@app.post("/api/gemini/monitor")
def gemini_monitor_set(request: Request, body: dict = Body(...)):
    _admin(request)
    from . import gemini_store
    cfg = gemini_store.get_vault().set_monitor_config(
        enabled=body.get("enabled"),
        interval_min=body.get("interval_min"),
        auto_select=body.get("auto_select"),
        project_failover=body.get("project_failover"),
        retry_policy=body.get("retry_policy"),
        preferred_model=body.get("preferred_model"),
    )
    return {"ok": True, "monitor": cfg}


@app.get("/api/gemini/history")
def gemini_history_get(request: Request):
    _admin(request)
    from . import gemini_store
    return {"history": gemini_store.get_vault().get_history()}


@app.get("/api/gemini/dashboard")
def gemini_dashboard_get(request: Request):
    _admin(request)
    from . import gemini_store
    return gemini_store.get_vault().get_dashboard_summary()


# ---------------------------------------------------------------- speech models, one per spoken language
# Only the owner (or an admin, when accounts are on) can download or delete them: they are shared by everyone here.
def _speech_lang(lang: str) -> str:
    from . import fetch_model
    if not fetch_model.known(lang):
        raise HTTPException(400, "KLYP STUDIO has no speech model for that language.")
    return lang


@app.get("/api/speech")
def speech_list(request: Request):
    _admin(request)
    from . import fetch_model
    items = []
    for k, meta in fetch_model.MODELS_META.items():
        v = fetch_model.verify_model(k)
        items.append({
            "lang": k,
            "label": meta["label"],
            "engine": v.get("engine") or meta.get("engine", "whisper"),
            "type": meta.get("type", "standalone"),
            "shared": meta.get("shared_with") is not None,
            "shared_with": meta.get("shared_with"),
            "supported_langs": meta.get("supported_langs", []),
            "credit": meta.get("credit", ""),
            "path": v.get("path", ""),
            "size_bytes": v.get("size_bytes", 0),
            "size_mb": round(v.get("size_bytes", 0) / (1024 * 1024), 1),
            "size_display": v.get("size_display", "0 MB"),
            "state": v.get("state", "missing"),
            "error": v.get("error", "") or fetch_model.state[k]["error"],
            "percent": fetch_model.state[k]["percent"],
            "default": k == fetch_model.DEFAULT
        })
    return {"models": items}


@app.post("/api/speech/{lang}")
def speech_download(request: Request, lang: str):
    _admin(request)
    from . import fetch_model
    fetch_model.start(_speech_lang(lang))
    ctx.bump()
    return speech_list(request)


@app.post("/api/speech/{lang}/verify")
def speech_verify(request: Request, lang: str):
    """Deep verification of model files and loading capabilities."""
    _admin(request)
    from . import fetch_model
    res = fetch_model.verify_model(_speech_lang(lang), force=True)
    ctx.bump()
    return {"ok": res.get("state") == "ready", "result": res}


@app.post("/api/speech/{lang}/repair")
def speech_repair(request: Request, lang: str):
    """Repairs missing or corrupted model assets."""
    _admin(request)
    from . import fetch_model
    res = fetch_model.repair_model(_speech_lang(lang))
    ctx.bump()
    return {"ok": True, "result": res}


@app.delete("/api/speech/{lang}")
def speech_remove(request: Request, lang: str):
    _admin(request)
    from . import fetch_model
    try:
        fetch_model.remove(_speech_lang(lang))
    except ValueError as e:
        raise HTTPException(400, str(e))
    except RuntimeError as e:
        raise HTTPException(409, str(e))
    ctx.bump()
    return speech_list(request)


@app.post("/webhooks/meta/deauthorize")
@app.post("/webhooks/meta/data-deletion")
async def meta_removal(request: Request):
    """Meta calls this when someone removes KLYP STUDIO in Facebook, or asks for their data to be deleted: their
    connected Instagram accounts are removed here, and a page tells them it was done."""
    form = await request.form()
    try:
        fb_user = await run_in_threadpool(accounts.meta_user, str(form.get("signed_request", "")))
    except ValueError:
        return Response(status_code=400)
    n = await run_in_threadpool(accounts.forget_facebook_user, fb_user)
    code = hashlib.sha256(f"{fb_user}:{time.time()}".encode()).hexdigest()[:16]
    print(f"meta removal: {n} Instagram account(s) removed, code {code}", flush=True)
    return JSONResponse({"url": f"{config.PUBLIC_URL}/data-deletion?code={code}", "confirmation_code": code})


# ================================================================ posting, accounts, settings
@app.get("/api/overview")
def overview():
    return posting.overview()


@app.get("/api/settings")
def get_settings():
    return accounts.public_settings()


@app.put("/api/settings")
def put_settings(body: dict = Body(...)):
    try:
        accounts.save_settings(body)
    except (ValueError, TypeError) as e:
        raise HTTPException(400, str(e))
    return accounts.public_settings()


@app.get("/api/accounts")
def list_accounts():
    return accounts.list_accounts()


@app.delete("/api/accounts/{aid}")
def remove_account(aid: str):
    accounts.remove(aid)
    return {"ok": True}


# ---------------------------------------------------------------- connecting YouTube, Instagram and TikTok
# Connect sends the browser to the platform's own sign-in page; the platform sends it back here, and the person lands
# on Settings, Connected apps, with the account added (or a message saying what went wrong).
def _back(**q):
    from urllib.parse import urlencode as _ue
    return RedirectResponse("/app/settings/apps?" + _ue(q), 303)


@app.get("/api/gdrive/status")
def gdrive_connect_status():
    return accounts.gdrive_status()


@app.get("/oauth/{platform}/start")
def connect_start(request: Request, platform: str):
    if platform not in accounts.ALL_PLATFORM_NAMES:
        raise HTTPException(404)
    if not accounts.app_open(platform) and not getattr(_me(request), "is_admin", False):
        return _back(connect_error=f"Connecting {accounts.ALL_PLATFORM_NAMES[platform]} isn't open to everyone here yet. An admin can open it in Settings, Connected apps.")
    try:
        return RedirectResponse(accounts.connect_url(platform), 303)
    except ValueError as e:
        return _back(connect_error=str(e))


@app.get("/oauth/{platform}/callback")
def connect_callback(platform: str, code: str = "", state: str = "", error: str = "", error_description: str = "",
                     error_reason: str = ""):
    if platform not in accounts.ALL_PLATFORM_NAMES:
        raise HTTPException(404)
    name = accounts.ALL_PLATFORM_NAMES[platform]
    if error or not code:
        why = "you cancelled" if error in ("access_denied",) or error_reason == "user_denied" else (error_description or error or "no sign-in code came back")
        return _back(connect_error=f"{name} was not connected: {why[:160]}.")
    try:
        _throttle("connect:" + ctx.uid(), 30, 600)
        acc = accounts.connect_finish(platform, code, state)
    except HTTPException:
        raise
    except Exception as e:  # noqa: BLE001
        raw = str(e)
        if "has not been used in project" in raw or "SERVICE_DISABLED" in raw or "accessNotConfigured" in raw:
            # a setting of the server's own app (the platform's API is switched off for it), not something the user can fix
            print(f"{name} connect refused, its API is off for this app: {raw[:300]}", flush=True)
            return _back(connect_error=f"{name} posting isn't switched on for this server's {name} app yet. "
                                       "Whoever runs KLYP STUDIO needs to turn its API on in the platform's developer console.")
        return _back(connect_error=f"{name} was not connected: {safe.friendly(e, 420)}")
    return _back(connected=platform, name=acc["name"])


@app.get("/pub/{token}.mp4")
def public_clip(token: str):
    """A clip for a platform to fetch while posting it: one clip, one hour, signed (see accounts.clip_link)."""
    got = accounts.read_clip_link(token)
    if not got:
        raise HTTPException(404)
    uid, job_id, name = got
    with ctx.as_user(uid):
        job = jobs.get(job_id) if re.fullmatch(r"[\w\-]{8,60}", job_id) else None
        f = Path(job["dir"]) / "clips" / name if job else None
    if not f or not f.is_file():
        raise HTTPException(404)
    return FileResponse(f, media_type="video/mp4", headers={"Cache-Control": "private, no-store"})


# ---------------------------------------------------------------- where KLYP STUDIO keeps everything (Settings, Storage)
def _on_this_computer(request: Request) -> bool:
    """Is the person sitting at the computer KLYP STUDIO runs on? Only then can a folder window be opened for them."""
    host = request.client.host if request.client else ""
    return host in ("127.0.0.1", "::1", "localhost") and not config.env("PEAKCUT_TRUST_PROXY")


@app.get("/api/storage")
def storage_get(request: Request):
    from . import storage
    _admin(request)
    return storage.info(_on_this_computer(request))


@app.post("/api/storage/clean")
def clean_storage_temp(request: Request):
    from . import storage
    _admin(request)
    return storage.clean_temp()


@app.post("/api/storage/open")
def storage_open(request: Request):
    from . import storage
    _admin(request)
    if not _on_this_computer(request):
        raise HTTPException(400, "The folder can only be opened on the computer KLYP STUDIO runs on.")
    try:
        storage.open_folder()
    except OSError as e:
        raise HTTPException(500, "Couldn't open the folder: " + safe.friendly(e, 200))
    return {"ok": True}


@app.post("/api/storage/pick")
def storage_pick(request: Request):
    from . import storage
    _admin(request)
    if not _on_this_computer(request):
        raise HTTPException(400, "Type the folder's path instead: a folder window can only be shown on the computer KLYP STUDIO runs on.")
    return {"path": storage.pick_folder()}


@app.get("/api/storage/dashboard")
def storage_dashboard_endpoint(request: Request):
    from . import storage
    return storage.dashboard(ctx.uid(), local=_on_this_computer(request))


@app.put("/api/storage/retention")
def storage_retention_put(body: dict = Body(...)):
    from . import storage
    try:
        saved = storage.save_retention_settings(body or {})
        return {"ok": True, "retention": saved}
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.post("/api/storage/run-cleanup")
def storage_run_cleanup_endpoint(body: dict = Body(default={})):
    from . import storage
    force = bool((body or {}).get("force", True))
    res = storage.run_cleanup_once(uid=ctx.uid(), force=force)
    ctx.bump()
    return res


@app.post("/api/storage/bulk-delete")
def storage_bulk_delete_endpoint(body: dict = Body(...)):
    from . import storage
    sids = [str(x) for x in ((body or {}).get("source_ids") or []) if x]
    mode = str((body or {}).get("mode") or "delete_original")
    delete_clips = bool((body or {}).get("delete_clips", False))
    confirmed = bool((body or {}).get("confirmed", False))
    if not sids:
        raise HTTPException(400, "Select at least one source video.")
    if mode == "remove_completely" and not confirmed:
        raise HTTPException(400, "Explicit confirmation is required to remove sources completely.")
    results, reclaimed = [], 0
    for sid in sids:
        try:
            if mode == "remove_completely":
                r = storage.remove_source_completely(ctx.uid(), sid, delete_clips=delete_clips, confirmed=True)
            else:
                r = storage.delete_source_original(ctx.uid(), sid, mode="manual", policy_used="bulk_manual")
            reclaimed += int(r.get("reclaimed_bytes") or 0)
            results.append({"id": sid, "ok": True, **r})
        except Exception as e:
            results.append({"id": sid, "ok": False, "error": str(e)})
    ctx.bump()
    return {"ok": True, "reclaimed_bytes": reclaimed, "results": results}


@app.put("/api/storage")
def storage_put(request: Request, body: dict = Body(...)):
    from . import storage
    _admin(request)
    try:
        if body.get("cancel"):
            storage.cancel_change()
            return storage.info(_on_this_computer(request))
        storage.change(str(body.get("path") or ""), bool(body.get("move", True)))
    except ValueError as e:
        raise HTTPException(400, str(e))
    return storage.info(_on_this_computer(request))


@app.get("/api/apps")
def apps_get(request: Request):
    _admin(request)
    return accounts.apps_public()


@app.put("/api/apps")
def apps_put(request: Request, body: dict = Body(...)):
    _admin(request)
    try:
        return accounts.save_app(str(body.get("platform", "")), body.get("client_id"), body.get("client_secret"),
                                 body.get("config_id"), body.get("open"))
    except ValueError as e:
        raise HTTPException(400, str(e))


# ---------------------------------------------------------------- YouTube cookies, for servers YouTube refuses
# A secret like a password: it is saved to a file only this server reads, and never sent back to the page.
def _yt_cookie_count(f: Path) -> int:
    if not f.is_file():
        return 0
    try:
        rows = [l.split("\t") for l in f.read_text(encoding="utf-8", errors="replace").splitlines()
                if l.strip() and not l.startswith("#")]
        return sum(1 for r in rows if len(r) == 7 and "youtube.com" in r[0])
    except OSError:
        return 0


@app.get("/api/youtube-cookies")
def yt_cookies_get(request: Request):
    _admin(request)
    f = config.YT_COOKIES
    saved = f.is_file()
    return {
        "saved": saved,
        "enabled": media.cookies_enabled() if saved else False,
        "updated": int(f.stat().st_mtime) if saved else 0,
        "count": _yt_cookie_count(f),
    }


@app.put("/api/youtube-cookies")
def yt_cookies_put(request: Request, body: dict = Body(...)):
    _admin(request)
    f = config.YT_COOKIES
    if body.get("remove"):
        f.unlink(missing_ok=True)
        media._cookie_meta_path().unlink(missing_ok=True)
    elif "enabled" in body and "text" not in body:
        if not f.is_file():
            raise HTTPException(400, "No YouTube cookies are saved yet.")
        media.set_cookies_enabled(bool(body["enabled"]))
    else:
        text = str(body.get("text") or "")
        rows = [l.split("\t") for l in text.splitlines() if l.strip() and not l.startswith("#")]
        yt_rows = [r for r in rows if len(r) == 7 and "youtube.com" in r[0]]
        if len(text) > 1_000_000 or not yt_rows:
            raise HTTPException(400, "That doesn't look like a cookies.txt file with YouTube cookies in it. Export it "
                                     "from a browser signed in to YouTube, with an extension such as \"Get cookies.txt LOCALLY\".")
        now = int(time.time())
        active = [r for r in yt_rows if not (r[4].isdigit() and 0 < int(r[4]) < now)]
        if not active:
            raise HTTPException(400, "All YouTube cookies in that file are already expired. Export a fresh cookies.txt.")
        text = text if text.startswith("# Netscape") else "# Netscape HTTP Cookie File\n" + text
        f.write_text(text, encoding="utf-8")
        with contextlib.suppress(OSError):
            f.chmod(0o600)
        media.set_cookies_enabled(True)
    media._yt_refused_until = 0.0        # try YouTube again straight away
    media._ROUTE_REFUSED.clear()
    return yt_cookies_get(request)


@app.post("/api/posts")
def add_posts(body: dict = Body(...)):
    job = jobs.get(str(body.get("job")))
    clip = next((c for c in job["clips"] if c["id"] == body.get("clip")), None) if job else None
    if not clip or clip.get("status") != "done":
        raise HTTPException(404, "That clip is not ready")
    try:
        made = posting.enqueue(job, clip, [str(a) for a in body.get("accounts", [])][:20], now=bool(body.get("now")), at=body.get("at"), day=body.get("day"))
    except ValueError as e:
        raise HTTPException(400, str(e))
    if not made:
        raise HTTPException(400, "Nothing was queued. Pick at least one account this clip has not already gone to.")
    return {"queued": len(made), "paused": accounts.settings()["paused"]}


@app.get("/api/schedule")
def get_schedule(start: float, end: float):
    try:
        return posting.schedule(start, end)
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.post("/api/posts/{pid}/move")
def move_post(pid: str, body: dict = Body(...)):
    try:
        return posting.move(pid, body.get("at"))
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.post("/api/posts/{pid}/{action}")
def post_action(pid: str, action: str):
    try:
        {"cancel": posting.cancel, "retry": posting.retry, "now": posting.post_now}[action](pid)
    except KeyError:
        raise HTTPException(404)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"ok": True}


@app.post("/api/alerts/test")
def test_alert():
    if not alerts.configured():
        raise HTTPException(400, "Save a Discord webhook or Telegram details first.")
    auth_problem = None
    try:
        auth.throttle("alert:" + ctx.uid(), 10, 600)
    except auth.AuthError as e:
        auth_problem = str(e)
    if auth_problem:
        raise HTTPException(429, auth_problem)
    problems = alerts.send("KLYP STUDIO: test message. Alerts are working.")
    if problems:
        raise HTTPException(400, "; ".join(problems))
    return {"ok": True}


# ================================================================ admin (only accounts marked as admin in the database)
# The gate above already answers "not found" to everyone else; each route checks again so neither can be forgotten.
def _uid_ok(uid: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9_]{6,40}", uid):
        raise HTTPException(404)
    return uid


@app.get("/api/admin/overview")
def admin_overview(request: Request):
    _admin(request)
    return admins.overview()


@app.get("/api/admin/users")
def admin_users(request: Request, q: str = "", show: str = "all", sort: str = "created_at", page: int = 1):
    _admin(request)
    return admins.user_list(q, show, sort, page)


@app.get("/api/admin/users/{uid}")
def admin_user(request: Request, uid: str):
    _admin(request)
    try:
        return admins.user_detail(_uid_ok(uid))
    except admins.Refused as e:
        raise HTTPException(e.status, str(e))


@app.post("/api/admin/users/{uid}/disabled")
def admin_disable(request: Request, uid: str, body: dict = Body(...)):
    me_ = _admin(request)
    try:
        return admins.set_disabled(me_, _uid_ok(uid), body.get("disabled"))
    except admins.Refused as e:
        raise HTTPException(e.status, str(e))


@app.post("/api/admin/users/{uid}/delete")
def admin_delete_user(request: Request, uid: str, body: dict = Body(...)):
    me_ = _admin(request)
    target = auth.get_user(_uid_ok(uid))
    if not target:
        raise HTTPException(404, "No such account")
    if target.id == me_.id:
        raise HTTPException(400, "You can't delete your own account from here.")
    if str(body.get("confirm") or "").strip().lower() != target.email.lower():
        raise HTTPException(400, "Type the account's email address exactly to confirm.")
    try:
        account.delete_account(target.id)
    except account.Busy as e:
        raise HTTPException(409, str(e))
    with db.engine.begin() as c:
        admins._log(c, me_.id, "delete", target.id, "account deleted")
    return {"ok": True}


# ---------------------------------------------------------------- Extended Transcription & Subtitles API
@app.get("/api/caption-templates")
def list_caption_templates():
    from . import templates
    return {
        "templates": templates.get_templates(),
        "favorites": templates.get_favorites()
    }


@app.post("/api/caption-templates")
def save_caption_template(body: dict = Body(...)):
    from . import templates
    saved = templates.save_custom_template(body)
    return {"ok": True, "template": saved}


@app.delete("/api/caption-templates/{tid}")
def delete_caption_template(tid: str):
    from . import templates
    ok = templates.delete_custom_template(tid)
    return {"ok": ok}


@app.post("/api/templates/{tid}/favorite")
def toggle_favorite_template(tid: str, body: dict = Body(...)):
    from . import templates
    favs = templates.save_favorite(tid, bool(body.get("favorite", True)))
    return {"ok": True, "favorites": favs}


@app.get("/api/performance")
def get_performance():
    from . import performance
    return performance.dashboard()


@app.put("/api/performance")
def put_performance(body: dict = Body(...)):
    from . import engine_transcribe, performance
    try:
        saved = performance.save_settings(body)
    except (ValueError, TypeError) as e:
        raise HTTPException(400, str(e))
    if saved.get("mode") == "battery_saver":
        engine_transcribe.unload_all_models()
    ctx.bump()
    return performance.dashboard()


@app.post("/api/performance/unload")
def unload_performance_models():
    from . import engine_transcribe, performance
    removed = engine_transcribe.unload_all_models()
    performance.set_runtime(current_task="", active_ai_model="", inference_device="idle")
    return {"ok": True, "unloaded": removed, "dashboard": performance.dashboard()}


@app.get("/api/transcription/settings")
def get_transcription_config():
    from . import engine_transcribe
    return engine_transcribe.get_transcription_settings()


@app.put("/api/transcription/settings")
def update_transcription_config(body: dict = Body(...)):
    from . import engine_transcribe
    saved = engine_transcribe.save_transcription_settings(body)
    return {"ok": True, "settings": saved}


@app.get("/api/transcription/models")
def get_transcription_models():
    from . import engine_transcribe
    return engine_transcribe.model_inventory()


@app.post("/api/transcription/test")
def test_transcription_pipeline(body: dict = Body(default={})):
    """Run a live transcription test on an existing source/clip or synthesized speech check."""
    import re as _re
    import subprocess
    import tempfile
    import soundfile as sf
    from . import engine_transcribe
    ref = str((body or {}).get("sample_text") or "KLYP STUDIO transcribes every single word cleanly.").strip()[:200]
    src_path = str((body or {}).get("source_path") or "").strip()
    aud_f32 = None
    with tempfile.TemporaryDirectory(prefix="pc_speech_test_") as td:
        wav_p = Path(td) / "sample.wav"
        if src_path and Path(src_path).is_file():
            media.run(["ffmpeg", "-y", "-v", "error", "-t", "12", "-i", src_path, "-vn", "-ac", "1", "-ar", "16000", str(wav_p)], timeout=30)
            aud_f32, _ = sf.read(str(wav_p), dtype="float32")
            ref = ""
        else:
            # Generate real spoken English WAV via Windows System.Speech if available
            try:
                safe_ref = _re.sub(r"[^A-Za-z0-9 ,.?!-]", " ", ref)
                ps = f"Add-Type -AssemblyName System.Speech; $s = New-Object System.Speech.Synthesis.SpeechSynthesizer; $s.SetOutputToWaveFile('{str(wav_p)}'); $s.Speak('{safe_ref}'); $s.Dispose()"
                subprocess.run(["powershell", "-NoProfile", "-Command", ps], check=True, timeout=20, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                wav_16 = Path(td) / "sample_16k.wav"
                media.run(["ffmpeg", "-y", "-v", "error", "-i", str(wav_p), "-ac", "1", "-ar", "16000", str(wav_16)], timeout=15)
                aud_f32, _ = sf.read(str(wav_16), dtype="float32")
            except Exception as e:
                raise HTTPException(500, f"Could not run sample speech synthesis: {e}")
    t0 = time.perf_counter()
    words = engine_transcribe.transcribe_whisper(aud_f32, lang=str((body or {}).get("lang") or "auto"))
    took = round(time.perf_counter() - t0, 3)
    metrics = engine_transcribe.calculate_wer_cer(ref, " ".join(w["w"] for w in words)) if ref else {}
    return {
        "ok": True,
        "took_sec": took,
        "duration_sec": round(len(aud_f32) / 16000.0, 2),
        "word_count": len(words),
        "transcript": " ".join(w["w"] for w in words),
        "words": words[:40],
        "metrics": metrics,
        "inventory": engine_transcribe.model_inventory(),
    }


@app.get("/api/jobs/{jid}/clips/{cid}/subtitles/{fmt}")
def export_clip_subtitles(jid: str, cid: str, fmt: str):
    from . import templates
    job = _job_or_404(jid)
    clip = next((c for c in job.get("clips", []) if c["id"] == cid), None)
    if not clip:
        raise HTTPException(404, "Clip not found")
    
    # Retrieve words
    words_file = Path(job["dir"]) / "words.json"
    words = []
    if words_file.is_file():
        try:
            all_w = json.loads(words_file.read_text(encoding="utf-8"))
            words = [w for w in all_w if clip["start"] - 0.2 <= w["s"] <= clip["end"] + 0.2]
        except Exception:
            pass
    if clip.get("custom_words"):
        words = clip["custom_words"]

    fmt = fmt.lower()
    if fmt == "srt":
        content = templates.export_srt(words)
        return Response(content, media_type="text/plain; charset=utf-8", headers={"Content-Disposition": f'attachment; filename="{cid}.srt"'})
    elif fmt == "vtt":
        content = templates.export_vtt(words)
        return Response(content, media_type="text/vtt; charset=utf-8", headers={"Content-Disposition": f'attachment; filename="{cid}.vtt"'})
    elif fmt == "ass":
        ass_path = Path(job["dir"]) / "clips" / f"{cid}.ass"
        if ass_path.is_file():
            return FileResponse(ass_path, media_type="text/plain; charset=utf-8", filename=f"{cid}.ass")
        raise HTTPException(404, "ASS file not found")
    else:
        raise HTTPException(400, "Supported formats: srt, vtt, ass")


@app.get("/api/jobs/{jid}/clips/{cid}/transcript")
def get_clip_transcript(jid: str, cid: str):
    """Return the words actually burned into the clip (custom, translated, fixed, heard, or words.json) as clip-relative times."""
    job = _job_or_404(jid)
    clip = next((c for c in job.get("clips", []) if c["id"] == cid), None)
    if not clip:
        raise HTTPException(404, "Clip not found")
    c_start = float(clip.get("start") or 0.0)
    c_end = float(clip.get("end") or c_start)
    raw = []
    source_kind = "words.json"
    if isinstance(clip.get("custom_words"), list) and clip["custom_words"]:
        raw = [dict(w) for w in clip["custom_words"] if isinstance(w, dict)]
        source_kind = "custom"
    elif isinstance(clip.get("trans_words"), list) and clip["trans_words"]:
        raw = [dict(w) for w in clip["trans_words"] if isinstance(w, dict)]
        source_kind = "translated"
    elif isinstance(clip.get("fixed_words"), list) and clip["fixed_words"]:
        raw = [dict(w) for w in clip["fixed_words"] if isinstance(w, dict)]
        source_kind = "fixed"
    elif isinstance((clip.get("heard") or {}).get("words"), list) and clip["heard"]["words"]:
        raw = [dict(w) for w in clip["heard"]["words"]
               if isinstance(w, dict) and c_start - 0.3 <= float(w.get("s") or 0.0) < c_end]
        source_kind = "heard"
    else:
        wfile = Path(job.get("dir") or "") / "words.json"
        if wfile.is_file():
            try:
                all_w = json.loads(wfile.read_text(encoding="utf-8"))
                raw = [dict(w) for w in all_w
                       if isinstance(w, dict)
                       and float(w.get("e", float(w.get("s") or 0.0) + 0.05)) > c_start - 0.5
                       and float(w.get("s") or 0.0) <= c_end + 0.5]
            except Exception:
                raw = []

    rel_words = []
    for w in raw:
        ws = float(w.get("s") or 0.0) - c_start
        we = float(w.get("e") or (float(w.get("s") or 0.0) + 0.06)) - c_start
        if we <= 0.0:
            continue
        rs = round(max(0.0, ws), 3)
        re_ = round(max(rs + 0.02, we), 3)
        item = {"w": str(w.get("w") or ""), "s": rs, "e": re_}
        if "conf" in w:
            item["conf"] = w["conf"]
        if "uncertain" in w:
            item["uncertain"] = w["uncertain"]
        rel_words.append(item)
    return {
        "ok": True,
        "words": rel_words,
        "source": source_kind,
        "clip_start": c_start,
        "clip_end": c_end,
        "duration": round(max(0.0, c_end - c_start), 3),
    }


@app.put("/api/jobs/{jid}/clips/{cid}/transcript")
def update_clip_transcript(jid: str, cid: str, body: dict = Body(...)):
    job = _job_or_404(jid)
    clip = next((c for c in job.get("clips", []) if c["id"] == cid), None)
    if not clip:
        raise HTTPException(404, "Clip not found")
    custom_words = body.get("words", [])
    if not isinstance(custom_words, list):
        raise HTTPException(400, "Words must be a list")
    c_start = float(clip.get("start") or 0.0)
    src_words = []
    for w in custom_words:
        if not isinstance(w, dict):
            continue
        txt = str(w.get("w") or "").strip()
        if not txt:
            continue
        rs = max(0.0, float(w.get("s") or 0.0))
        re_ = max(rs + 0.02, float(w.get("e") or (rs + 0.06)))
        item = dict(w, w=txt, s=round(c_start + rs, 3), e=round(c_start + re_, 3))
        src_words.append(item)
    clip["custom_words"] = src_words
    jobs.save(job)
    queued = False
    if body.get("apply"):
        jobs.request_render(jid, cid, {})
        queued = True
    ctx.bump()
    return {"ok": True, "clip": clip, "queued": queued}


@app.post("/api/jobs/{jid}/clips/{cid}/titles")
def generate_clip_titles(jid: str, cid: str, body: dict = Body(default={})):
    """Generates 5 AI-curated viral hook titles grounded in the clip opening speech."""
    job = _job_or_404(jid)
    clip = next((c for c in job.get("clips", []) if c["id"] == cid), None)
    if not clip:
        raise HTTPException(404, "Clip not found")

    words = []
    if (Path(job["dir"]) / "words.json").is_file():
        try:
            all_w = json.loads((Path(job["dir"]) / "words.json").read_text(encoding="utf-8"))
            words = [w for w in all_w if clip["start"] - 0.2 <= w["s"] <= clip["end"] + 0.2]
        except Exception:
            pass
    if clip.get("custom_words"):
        words = clip["custom_words"]

    clip_text = " ".join(w.get("w", "") for w in words)
    # First 3-10 seconds of speech
    opening_words = [w.get("w", "") for w in words if w.get("s", 0) <= clip["start"] + 8.0]
    opening_text = " ".join(opening_words) if opening_words else clip_text[:120]

    lang = body.get("lang") or job.get("language") or "hinglish"
    res = brain.generate_hook_titles(
        clip_text=clip_text,
        first_seconds_text=opening_text,
        lang=lang,
        context_title=job.get("title", "")
    )
    return res


@app.put("/api/jobs/{jid}/clips/{cid}/title-overlay")
def update_clip_title_overlay(jid: str, cid: str, body: dict = Body(...)):
    """Updates the opening title overlay parameters (duration 1-3s, font, styling, enabled)."""
    job = _job_or_404(jid)
    clip = next((c for c in job.get("clips", []) if c["id"] == cid), None)
    if not clip:
        raise HTTPException(404, "Clip not found")
        
    overlay = clip.get("title_overlay") or {}
    for k in ("enabled", "duration", "font", "size", "ink", "box", "max_w"):
        if k in body:
            overlay[k] = body[k]
    clip["title_overlay"] = overlay
    jobs.save(job)
    ctx.bump()
    return {"ok": True, "title_overlay": overlay}


@app.post("/api/jobs/{jid}/campaign-captions")
def generate_campaign_captions_for_job(jid: str, body: dict = Body(default={})):
    """Generate high-reach viral captions tailored to campaign requirements for every clip in a video."""
    _job_or_404(jid)
    _throttle("campcap:" + ctx.uid(), 20, 600, "Wait a moment before generating another batch of campaign captions.")
    req = str((body or {}).get("campaign_req") or "").strip()[:2000]
    try:
        res = jobs.apply_campaign_captions(jid, req)
    except (ValueError, RuntimeError) as e:
        raise HTTPException(400, str(e))
    return {"ok": True, **res}


@app.post("/api/jobs/{jid}/clips/{cid}/quick-caption")
def regenerate_quick_caption(jid: str, cid: str, body: dict = Body(default={})):
    """Regenerate a ready-to-paste Instagram Reel caption (hook + caption + 5-8 hashtags) with Gemini."""
    job = _job_or_404(jid)
    clip = next((c for c in job.get("clips", []) if c["id"] == cid), None)
    if not clip:
        raise HTTPException(404, "Clip not found")
    words = clip.get("custom_words") or []
    if not words and (Path(job["dir"]) / "words.json").is_file():
        try:
            all_w = json.loads((Path(job["dir"]) / "words.json").read_text(encoding="utf-8"))
            words = [w for w in all_w if clip["start"] - 0.5 <= w["s"] <= clip["end"] + 0.5]
        except Exception:
            words = []
    txt = " ".join(w.get("w", "") for w in words if w.get("w"))
    who = creators.get(job["creator"]) if job.get("creator") else None
    camp_obj = creators.campaign(who, job.get("campaign") or "") if (who or job.get("campaign")) else None
    req = str((body or {}).get("campaign_req") or job.get("campaign_req")
              or (job.get("options") or {}).get("campaign_req")
              or (camp_obj or {}).get("brief") or "").strip()
    caption = brain.generate_quick_instagram_caption(
        transcript=txt,
        title=clip.get("title") or job.get("title") or "",
        hook=clip.get("hook") or "",
        lang=job.get("lang") or (job.get("options") or {}).get("lang") or "en",
        hashtags_hint=clip.get("hashtags"),
        campaign_req=req,
    )
    jobs.update_text(jid, cid, {"social_caption": caption})
    return {"ok": True, "social_caption": caption}


@app.post("/api/jobs/{jid}/clips/{cid}/reveal")
def reveal_clip_in_explorer(jid: str, cid: str):
    """Open Windows File Explorer with the rendered .mp4 clip selected for instant drag-and-drop."""
    import subprocess
    import sys
    job = _job_or_404(jid)
    clip = next((c for c in job.get("clips", []) if c["id"] == cid), None)
    if not clip or not clip.get("file"):
        raise HTTPException(404, "Rendered clip not found")
    clip_path = (Path(job["dir"]) / "clips" / clip["file"]).resolve()
    if not clip_path.is_file():
        raise HTTPException(404, "Clip video file is missing on disk")
    if os.name == "nt":
        subprocess.Popen(["explorer.exe", f"/select,{clip_path}"])
    elif sys.platform == "darwin":
        subprocess.Popen(["open", "-R", str(clip_path)])
    else:
        subprocess.Popen(["xdg-open", str(clip_path.parent)])
    return {"ok": True, "path": str(clip_path)}


# ---------------------------------------------------------------- AI Publishing Captions (Part 7)
@app.get("/api/jobs/{jid}/clips/{cid}/social-captions")
def get_clip_social_captions_endpoint(jid: str, cid: str):
    job = _job_or_404(jid)
    clip = next((c for c in job.get("clips", []) if c["id"] == cid), None)
    if not clip:
        raise HTTPException(404, "Clip not found")
    captions = jobs.get_clip_social_captions(job, clip)
    return {"ok": True, "captions": captions}


@app.post("/api/jobs/{jid}/clips/{cid}/social-captions")
def generate_clip_social_captions_endpoint(jid: str, cid: str, body: dict = Body(default={})):
    job = _job_or_404(jid)
    clip = next((c for c in job.get("clips", []) if c["id"] == cid), None)
    if not clip:
        raise HTTPException(404, "Clip not found")

    words = []
    if (Path(job["dir"]) / "words.json").is_file():
        try:
            all_w = json.loads((Path(job["dir"]) / "words.json").read_text(encoding="utf-8"))
            words = [w for w in all_w if clip["start"] - 0.2 <= w["s"] <= clip["end"] + 0.2]
        except Exception:
            pass
    if clip.get("custom_words"):
        words = clip["custom_words"]

    clip_text = " ".join(w.get("w", "") for w in words)
    hook_words = [w.get("w", "") for w in words if w.get("s", 0) <= clip["start"] + 8.0]
    hook_text = " ".join(hook_words) if hook_words else clip.get("hook", "") or clip_text[:120]

    count = int(body.get("count") or 7)
    platform = body.get("platform") or "reels"
    lang = body.get("language") or job.get("language") or "hinglish"
    tone = body.get("tone") or "natural"
    quality = body.get("quality") or None

    from . import caption_profiles
    custom_instructions = body.get("custom_instructions")
    profile_id = str(body.get("profile_id") or "").strip()
    if profile_id and not isinstance(custom_instructions, dict):
        prof = caption_profiles.get_profile(ctx.uid(), profile_id)
        if prof:
            custom_instructions = prof

    data = brain.generate_social_publishing_captions(
        transcript=clip_text,
        title=clip.get("title", ""),
        hook=hook_text,
        platform=platform,
        language=lang,
        count=count,
        tone=tone,
        custom_instructions=custom_instructions if isinstance(custom_instructions, dict) else None,
        quality=quality,
    )
    jobs.save_clip_social_captions(job, clip, data)
    ctx.bump()
    return {"ok": True, "data": data}


# ---------------------------------------------------------------- Custom Caption Instruction Profiles
@app.get("/api/caption-profiles")
def list_caption_profiles():
    from . import caption_profiles
    return {"profiles": caption_profiles.list_profiles(ctx.uid())}


@app.post("/api/caption-profiles")
def create_caption_profile(body: dict = Body(...)):
    from . import caption_profiles
    prof = caption_profiles.create_profile(ctx.uid(), body)
    return {"ok": True, "profile": prof}


@app.put("/api/caption-profiles/{pid}")
def update_caption_profile(pid: str, body: dict = Body(...)):
    from . import caption_profiles
    try:
        prof = caption_profiles.update_profile(ctx.uid(), pid, body)
        return {"ok": True, "profile": prof}
    except KeyError:
        raise HTTPException(404, "Profile not found")


@app.post("/api/caption-profiles/{pid}/duplicate")
def duplicate_caption_profile(pid: str):
    from . import caption_profiles
    try:
        prof = caption_profiles.duplicate_profile(ctx.uid(), pid)
        return {"ok": True, "profile": prof}
    except KeyError:
        raise HTTPException(404, "Profile not found")


@app.delete("/api/caption-profiles/{pid}")
def delete_caption_profile(pid: str):
    from . import caption_profiles
    if not caption_profiles.delete_profile(ctx.uid(), pid):
        raise HTTPException(404, "Profile not found")
    return {"ok": True}


# ---------------------------------------------------------------- Video Source Library
@app.get("/api/sources")
def list_video_sources():
    from . import sources
    return {"sources": sources.list_sources(ctx.uid())}


@app.get("/api/sources/{sid}")
def get_video_source(sid: str):
    from . import sources
    src = sources.get_source(ctx.uid(), sid)
    if not src:
        raise HTTPException(404, "Source not found")
    return {"source": src}


@app.post("/api/sources/{sid}/more-clips")
def generate_more_clips_from_source_endpoint(sid: str, body: dict = Body(default={})):
    _need_verified()
    _need_ai()
    raw_opts = dict(body.get("options") if isinstance(body.get("options"), dict) else body)
    if "count" in raw_opts and "max_clips" not in raw_opts:
        raw_opts["max_clips"] = raw_opts.pop("count")
    if "custom_instructions" in raw_opts and "focus" not in raw_opts:
        raw_opts["focus"] = raw_opts["custom_instructions"]
    try:
        job = jobs.create_more_clips_from_source(
            ctx.uid(),
            sid,
            options=raw_opts,
            creator=str(body.get("creator") or ""),
        )
        ctx.bump()
        return {"ok": True, "job": jobs.public(job)}
    except ValueError as e:
        raise HTTPException(404 if "not found" in str(e).lower() else 400, str(e))


@app.post("/api/sources/{sid}/delete-original")
def delete_source_original_endpoint(sid: str):
    from . import storage
    try:
        res = storage.delete_source_original(ctx.uid(), sid, mode="manual", policy_used="manual")
        ctx.bump()
        return res
    except ValueError as e:
        raise HTTPException(404, str(e))
    except RuntimeError as e:
        raise HTTPException(409, str(e))


@app.post("/api/sources/{sid}/protection")
def update_source_protection_endpoint(sid: str, body: dict = Body(default={})):
    from . import storage
    try:
        updated = storage.set_source_protection(ctx.uid(), sid, body or {})
        ctx.bump()
        return {"ok": True, "source": updated}
    except ValueError as e:
        raise HTTPException(404 if "not found" in str(e).lower() else 400, str(e))


@app.delete("/api/sources/{sid}")
def delete_video_source(sid: str, delete_files: bool = False, delete_clips: bool = False, confirmed: bool = True):
    from . import storage
    try:
        if delete_clips or delete_files:
            res = storage.remove_source_completely(ctx.uid(), sid, delete_clips=delete_clips, confirmed=confirmed)
            ctx.bump()
            return {"ok": True, **res}
        from . import sources
        if not sources.delete_source(ctx.uid(), sid, delete_files=False):
            raise HTTPException(404, "Source not found")
        ctx.bump()
        return {"ok": True}
    except ValueError as e:
        raise HTTPException(404 if "not found" in str(e).lower() else 400, str(e))
    except RuntimeError as e:
        raise HTTPException(409, str(e))


# ---------------------------------------------------------------- Google Drive Folder Import
@app.post("/api/gdrive/folder/preview")
def gdrive_folder_preview_endpoint(body: dict = Body(default={})):
    from . import gdrive
    url = str((body or {}).get("url") or "").strip()[:600]
    recursive = bool((body or {}).get("recursive", True))
    if not url:
        raise HTTPException(400, "Paste a Google Drive folder link.")
    try:
        return gdrive.list_folder(url, recursive=recursive, uid=ctx.uid())
    except gdrive.GDriveError as e:
        msg = str(e)
        code = 403 if ("private" in msg.lower() or "restricted" in msg.lower() or "permission" in msg.lower()) else (
            404 if "not found" in msg.lower() else 422
        )
        raise HTTPException(code, msg)


@app.post("/api/gdrive/folder/import")
def gdrive_folder_import_endpoint(body: dict = Body(default={})):
    _need_verified()
    from . import bulk
    mode = str((body or {}).get("mode") or "import_and_clip").strip().lower()
    if mode != "import_only":
        _need_ai()
    videos = (body or {}).get("videos") or (body or {}).get("items") or []
    folder_name = str((body or {}).get("folder_name") or "Google Drive Folder")[:120]
    raw_opts = dict((body or {}).get("options") or {})
    if mode == "import_only":
        raw_opts["import_only"] = True
    if "count" in raw_opts and "max_clips" not in raw_opts:
        raw_opts["max_clips"] = raw_opts.pop("count")

    items = []
    for v in videos:
        act = str(v.get("action") or "import")
        if act == "skip":
            continue
        items.append({
            "raw_url": v.get("canonical_url") or v.get("url") or "",
            "canonical_url": v.get("canonical_url") or v.get("url") or "",
            "platform": "gdrive",
            "title": v.get("name") or v.get("title") or "Drive Video",
            "action": "import" if (mode == "import_only" or v.get("force_reimport") or v.get("import_state") == "modified") else act,
            "validation_status": "Modified (Re-import)" if v.get("import_state") == "modified" else ("Already Imported" if v.get("import_state") == "already_imported" else "Ready to Import"),
            "source_id": v.get("source_id") or "",
            "drive_file_id": v.get("file_id") or "",
            "modified_time": v.get("modified_time") or "",
            "size_bytes": int(v.get("size_bytes") or 0),
            "force_reimport": bool(v.get("force_reimport") or v.get("import_state") == "modified"),
        })
    try:
        batch = bulk.create_bulk_batch(
            ctx.uid(),
            items=items,
            options=raw_opts,
            name=f"Drive: {folder_name}",
            creator=str((body or {}).get("creator") or ""),
            client_token=str((body or {}).get("client_token") or ""),
        )
        ctx.bump()
        return {"ok": True, "batch": batch}
    except ValueError as e:
        raise HTTPException(400, str(e))


# ---------------------------------------------------------------- Bulk Link Import & Batch Queue
@app.post("/api/bulk/validate")
def bulk_validate_endpoint(body: dict = Body(default={})):
    from . import bulk
    text = str((body or {}).get("text") or (body or {}).get("urls") or "")
    check_acc = bool((body or {}).get("check_accessibility", False))
    return {"ok": True, **bulk.validate_links(ctx.uid(), text, check_accessibility=check_acc)}


@app.post("/api/bulk/batches")
def bulk_create_batch_endpoint(body: dict = Body(default={})):
    _need_verified()
    _need_ai()
    from . import bulk
    items = (body or {}).get("items") or []
    raw_opts = dict((body or {}).get("options") or {})
    if "count" in raw_opts and "max_clips" not in raw_opts:
        raw_opts["max_clips"] = raw_opts.pop("count")
    try:
        batch = bulk.create_bulk_batch(
            ctx.uid(),
            items=items,
            options=raw_opts,
            name=str((body or {}).get("name") or ""),
            creator=str((body or {}).get("creator") or ""),
            client_token=str((body or {}).get("client_token") or ""),
        )
        ctx.bump()
        return {"ok": True, "batch": batch}
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.get("/api/bulk/batches")
def bulk_list_batches_endpoint():
    from . import bulk
    return {"ok": True, "batches": bulk.list_batches(ctx.uid())}


@app.get("/api/bulk/batches/{bid}")
def bulk_get_batch_endpoint(bid: str):
    from . import bulk
    b = bulk.get_batch(ctx.uid(), bid)
    if not b:
        raise HTTPException(404, "Bulk batch not found")
    return {"ok": True, "batch": b}


@app.post("/api/bulk/batches/{bid}/pause")
def bulk_pause_batch_endpoint(bid: str):
    from . import bulk
    b = bulk.pause_batch(ctx.uid(), bid)
    if not b:
        raise HTTPException(404, "Bulk batch not found")
    ctx.bump()
    return {"ok": True, "batch": b}


@app.post("/api/bulk/batches/{bid}/resume")
def bulk_resume_batch_endpoint(bid: str):
    from . import bulk
    b = bulk.resume_batch(ctx.uid(), bid)
    if not b:
        raise HTTPException(404, "Bulk batch not found")
    ctx.bump()
    return {"ok": True, "batch": b}


@app.post("/api/bulk/batches/{bid}/cancel")
def bulk_cancel_batch_endpoint(bid: str):
    from . import bulk
    b = bulk.cancel_batch(ctx.uid(), bid)
    if not b:
        raise HTTPException(404, "Bulk batch not found")
    ctx.bump()
    return {"ok": True, "batch": b}


@app.post("/api/bulk/batches/{bid}/retry")
def bulk_retry_batch_endpoint(bid: str):
    _need_ai()
    from . import bulk
    b = bulk.retry_batch(ctx.uid(), bid)
    if not b:
        raise HTTPException(404, "Bulk batch not found")
    ctx.bump()
    return {"ok": True, "batch": b}


@app.delete("/api/bulk/batches/{bid}")
def bulk_delete_batch_endpoint(bid: str, delete_jobs: int = 0):
    from . import bulk
    if not bulk.delete_batch(ctx.uid(), bid, delete_jobs=bool(delete_jobs)):
        raise HTTPException(404, "Bulk batch not found")
    ctx.bump()
    return {"ok": True}


@app.post("/api/bulk/batches/{bid}/items/{item_id}/retry")
def bulk_retry_item_endpoint(bid: str, item_id: str):
    from . import bulk
    b = bulk.retry_item(ctx.uid(), bid, item_id)
    if not b:
        raise HTTPException(404, "Batch item not found")
    ctx.bump()
    return {"ok": True, "batch": b}


@app.post("/api/bulk/batches/{bid}/items/{item_id}/cancel")
def bulk_cancel_item_endpoint(bid: str, item_id: str):
    from . import bulk
    b = bulk.cancel_item(ctx.uid(), bid, item_id)
    if not b:
        raise HTTPException(404, "Batch item not found")
    ctx.bump()
    return {"ok": True, "batch": b}


@app.put("/api/jobs/{jid}/clips/{cid}/social-captions")
def save_clip_social_captions_endpoint(jid: str, cid: str, body: dict = Body(...)):
    job = _job_or_404(jid)
    clip = next((c for c in job.get("clips", []) if c["id"] == cid), None)
    if not clip:
        raise HTTPException(404, "Clip not found")

    captions_data = body.get("captions_data") or body
    jobs.save_clip_social_captions(job, clip, captions_data)
    ctx.bump()
    return {"ok": True, "captions": captions_data}


@app.post("/api/transcription/benchmark")
def run_transcription_benchmark(body: dict = Body(...)):
    """Runs accuracy benchmark comparing models against reference ground truth (WER, CER, Speed)."""
    from . import engine_transcribe
    audio_path = body.get("audio_path")
    ref_transcript = body.get("reference_transcript", "")
    lang = body.get("lang", "en")
    
    if not audio_path or not Path(audio_path).is_file():
        # Fallback to test tone or error
        raise HTTPException(400, "Valid audio_path required on server")
        
    try:
        results = engine_transcribe.run_benchmark(Path(audio_path), ref_transcript, lang=lang)
        return {"ok": True, "results": results}
    except Exception as e:
        raise HTTPException(500, f"Benchmark error: {e}")

def _clip_words(job: dict, clip: dict) -> list:
    if isinstance(clip.get("custom_words"), list) and clip["custom_words"]:
        return clip["custom_words"]
    wf = Path(job["dir"]) / "words.json"
    if wf.is_file():
        try:
            all_w = json.loads(wf.read_text(encoding="utf-8"))
            return [w for w in all_w if isinstance(w, dict) and float(clip["start"]) - 0.3 <= float(w.get("s", 0)) <= float(clip["end"]) + 0.3]
        except Exception:
            pass
    return []


# ================================================================ Subtitles, Audio/SFX & Clip Editor (Parts 2, 4, 5)
@app.post("/api/jobs/{jid}/clips/{cid}/subtitles/regenerate")
def regenerate_subtitles_route(jid: str, cid: str, body: dict = Body(default={})):
    _clip_or_404(jid, cid)
    try:
        words = jobs.regenerate_clip_subtitles(jid, cid, lang=str((body or {}).get("lang") or ""), script=str((body or {}).get("script") or ""))
        return {"ok": True, "words": words}
    except Exception as e:
        raise HTTPException(400, str(e))


@app.get("/api/effects/catalog")
def get_effects_catalog():
    from . import effects, export_quality
    return {
        **effects.catalog(),
        "quality_tiers": export_quality.QUALITY_TIERS,
        "resolutions": list(export_quality.RESOLUTIONS),
        "aspects": list(export_quality.ASPECTS.keys()),
        "codecs": list(export_quality.CODECS),
    }


@app.get("/api/effects/presets")
def list_effect_presets():
    from . import effects
    return {"presets": effects.list_custom_presets()}


@app.post("/api/effects/presets")
def save_effect_preset(body: dict = Body(...)):
    from . import effects
    p = effects.save_custom_preset(
        name=str((body or {}).get("name") or "My Preset"),
        effects_cfg=(body or {}).get("effects") or {},
        category=str((body or {}).get("category") or "Custom"),
        preset_id=str((body or {}).get("id") or ""),
    )
    return {"ok": True, "preset": p}


@app.delete("/api/effects/presets/{pid}")
def delete_effect_preset(pid: str):
    from . import effects
    if not effects.delete_custom_preset(pid):
        raise HTTPException(404, "Preset not found")
    return {"ok": True}


@app.post("/api/effects/lut/upload")
async def upload_cube_lut(file: UploadFile = File(...)):
    from . import effects
    if not file.filename or not file.filename.lower().endswith(".cube"):
        raise HTTPException(400, "Only .cube 3D LUT files are supported.")
    lut_dir = config.user_dir(ctx.uid()) / "luts"
    lut_dir.mkdir(parents=True, exist_ok=True)
    safe_name = re.sub(r"[^A-Za-z0-9._-]+", "_", Path(file.filename).name)[:64]
    dst = lut_dir / safe_name
    raw = await file.read()
    if len(raw) > 12 * 1024 * 1024:
        raise HTTPException(413, "LUT file exceeds 12 MB limit.")
    dst.write_bytes(raw)
    try:
        info = effects.validate_cube_lut(dst)
    except ValueError as e:
        dst.unlink(missing_ok=True)
        raise HTTPException(400, str(e))
    return {"ok": True, **info}


@app.post("/api/jobs/{jid}/clips/{cid}/preview")
def preview_clip_effects(jid: str, cid: str, body: dict = Body(default={})):
    from . import effects
    job, clip = _clip_or_404(jid, cid)
    src = clip.get("src") or job.get("source_path") or ""
    if not src or not Path(src).is_file():
        raise HTTPException(404, "Source video is not available for preview.")
    at = float((body or {}).get("at") if (body or {}).get("at") is not None else ((clip["start"] + clip["end"]) / 2.0))
    if clip.get("src") and clip.get("src_offset") is not None:
        at = max(0.0, at - float(clip["src_offset"]))
    try:
        jpg = effects.render_preview_frame(
            src, at, (body or {}).get("effects") or clip.get("effects") or {},
            out_w=int((body or {}).get("w") or 540),
            out_h=int((body or {}).get("h") or 960),
            before=bool((body or {}).get("before")),
        )
        return Response(jpg, media_type="image/jpeg", headers={"Cache-Control": "no-store"})
    except Exception as e:
        raise HTTPException(400, str(e))


@app.put("/api/jobs/{jid}/clips/{cid}/effects")
def update_clip_effects_route(jid: str, cid: str, body: dict = Body(...)):
    job, _ = _clip_or_404(jid, cid)
    try:
        updated = jobs.update_clip_effects(jid, cid, body or {}, render_now=bool((body or {}).get("apply")))
        return {"ok": True, "clip": updated, "job": jobs.public(job)}
    except Exception as e:
        raise HTTPException(400, str(e))


@app.get("/api/jobs/{jid}/clips/{cid}/quality-estimate")
def clip_quality_estimate(jid: str, cid: str, tier: str = "high", resolution: str = "1080p", aspect: str = "9:16", codec: str = "auto", fps: str = "original"):
    from . import export_quality
    job, clip = _clip_or_404(jid, cid)
    src = clip.get("src") or job.get("source_path") or ""
    dur = max(1.0, float(clip["end"]) - float(clip["start"]))
    return export_quality.estimate_export(src, {"tier": tier, "resolution": resolution, "aspect": aspect, "codec": codec, "fps": fps}, dur)


@app.put("/api/jobs/{jid}/clips/{cid}/audio")
def update_clip_audio_route(jid: str, cid: str, body: dict = Body(...)):
    job, clip = _clip_or_404(jid, cid)
    try:
        updated = jobs.update_clip_audio(jid, cid, body or {}, render_now=bool((body or {}).get("apply")))
        return {"ok": True, "clip": updated, "job": jobs.public(job)}
    except Exception as e:
        raise HTTPException(400, str(e))


@app.post("/api/jobs/{jid}/clips/{cid}/undo")
def undo_clip_route(jid: str, cid: str):
    job, _ = _clip_or_404(jid, cid)
    try:
        clip = jobs.undo_clip(jid, cid)
        return {"ok": True, "clip": clip, "job": jobs.public(job)}
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.post("/api/jobs/{jid}/clips/{cid}/redo")
def redo_clip_route(jid: str, cid: str):
    job, _ = _clip_or_404(jid, cid)
    try:
        clip = jobs.redo_clip(jid, cid)
        return {"ok": True, "clip": clip, "job": jobs.public(job)}
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.post("/api/jobs/{jid}/clips/{cid}/split")
def split_clip_route(jid: str, cid: str, body: dict = Body(...)):
    job, clip = _clip_or_404(jid, cid)
    if job["status"] in ("queued", "running") or clip.get("status") in ("queued", "rendering"):
        raise HTTPException(409, "Clip is still processing.")
    try:
        c1, c2 = jobs.split_clip(jid, cid, float((body or {}).get("split_at", 0)))
        return {"ok": True, "clip": c1, "part2": c2, "job": jobs.public(job)}
    except (ValueError, TypeError) as e:
        raise HTTPException(400, str(e))


@app.get("/api/dedup")
def list_dedup_fingerprints():
    from . import dedup
    return {"items": dedup.list_fingerprints(ctx.uid())}


@app.delete("/api/dedup/{fid}")
def delete_dedup_fingerprint(fid: str):
    from . import dedup
    if not dedup.delete_fingerprint(ctx.uid(), fid):
        raise HTTPException(404, "Fingerprint not found")
    return {"ok": True}


# ================================================================ Structured Campaign Requirements & Compliance (Part 3)
@app.get("/api/compliance/types")
def get_compliance_types():
    return {"types": [{"id": k, "label": lbl, "default_method": meth} for k, lbl, meth in compliance.REQ_TYPES]}


@app.get("/api/requirements/{scope_type}/{scope_id}")
def list_requirements_route(scope_type: str, scope_id: str):
    return {"ok": True, "requirements": compliance.list_requirements(ctx.uid(), scope_type, scope_id)}


@app.post("/api/requirements/{scope_type}/{scope_id}")
def add_requirement_route(scope_type: str, scope_id: str, body: dict = Body(...)):
    try:
        req = compliance.upsert_requirement(ctx.uid(), scope_type, scope_id, body or {})
        ctx.bump()
        return {"ok": True, "requirement": req}
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.put("/api/requirements/{scope_type}/{scope_id}/reorder")
def reorder_requirements_route(scope_type: str, scope_id: str, body: dict = Body(...)):
    reqs = compliance.reorder_requirements(ctx.uid(), scope_type, scope_id, (body or {}).get("ids") or [])
    ctx.bump()
    return {"ok": True, "requirements": reqs}


@app.put("/api/requirements/{scope_type}/{scope_id}/{req_id}")
def edit_requirement_route(scope_type: str, scope_id: str, req_id: str, body: dict = Body(...)):
    try:
        req = compliance.upsert_requirement(ctx.uid(), scope_type, scope_id, body or {}, req_id=req_id)
        ctx.bump()
        return {"ok": True, "requirement": req}
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.delete("/api/requirements/{scope_type}/{scope_id}/{req_id}")
def delete_requirement_route(scope_type: str, scope_id: str, req_id: str):
    if not compliance.delete_requirement(ctx.uid(), req_id):
        raise HTTPException(404, "Requirement not found")
    ctx.bump()
    return {"ok": True}


@app.get("/api/jobs/{jid}/clips/{cid}/compliance")
def get_compliance_route(jid: str, cid: str):
    job, clip = _clip_or_404(jid, cid)
    reqs = compliance.effective_requirements(job)
    results = compliance.get_clip_compliance(jid, cid)
    return {"ok": True, "requirements": reqs, "results": results}


@app.post("/api/jobs/{jid}/clips/{cid}/compliance/check")
def check_compliance_route(jid: str, cid: str):
    job, clip = _clip_or_404(jid, cid)
    words = _clip_words(job, clip)
    who = creators.get(job["creator"]) if job.get("creator") else None
    camp_obj = creators.campaign(who, job.get("campaign") or "") if (who or job.get("campaign")) else None
    res = compliance.evaluate_clip_compliance(job, clip, words, campaign_obj=camp_obj)
    ctx.bump()
    return {"ok": True, **res}


@app.put("/api/jobs/{jid}/clips/{cid}/compliance/{req_id}")
def manual_compliance_override_route(jid: str, cid: str, req_id: str, body: dict = Body(...)):
    _clip_or_404(jid, cid)
    st = str((body or {}).get("status") or "needs_manual_review")
    if st not in ("passed", "failed", "needs_manual_review", "not_applicable"):
        raise HTTPException(400, "Invalid compliance status")
    ev = str((body or {}).get("evidence") or "Updated manually by reviewer")[:500]
    row_id = f"{jid}:{cid}:{req_id}"
    with db.engine.begin() as c:
        row = c.execute(sa.select(db.campaign_compliance.c.id).where(db.campaign_compliance.c.id == row_id)).first()
        if row:
            c.execute(db.campaign_compliance.update().where(db.campaign_compliance.c.id == row_id).values(
                status=st, evidence=ev, checked_method="manual", checked_at=time.time()
            ))
        else:
            c.execute(db.campaign_compliance.insert().values(
                id=row_id, job_id=jid, clip_id=cid, user_id=ctx.uid(), req_id=req_id,
                req_type="custom", title="", status=st, evidence=ev, checked_method="manual", checked_at=time.time()
            ))
    ctx.bump()
    return {"ok": True}


# ================================================================ Mobile Pairing & Devices (Part 6)
@app.post("/api/mobile/pair/create")
def create_mobile_pairing_route(body: dict = Body(default={})):
    info = mobile.create_pairing(ctx.uid(), device_label=str((body or {}).get("device_label") or "Mobile device"))
    return {"ok": True, **info, "qr_url": f"/api/mobile/pair/qr.svg?code={quote(info['code'])}&text={quote(info['deep_link'])}"}


@app.get("/api/mobile/pair/qr.svg")
def pairing_qr_svg_route(code: str = "", text: str = ""):
    svg = mobile.pairing_card_svg(text or code or "peakcut", code)
    return Response(svg, media_type="image/svg+xml", headers={"Cache-Control": "no-store"})


@app.post("/api/mobile/pair/redeem")
def redeem_mobile_pairing_route(request: Request, body: dict = Body(...)):
    try:
        auth.throttle("pair:" + _ip(request), 12, 300)
        res = mobile.redeem_pairing(
            code_or_token=str((body or {}).get("code") or (body or {}).get("token") or ""),
            device_name=str((body or {}).get("device_name") or "KLYP STUDIO Mobile"),
            platform=str((body or {}).get("platform") or "android"),
        )
        return {"ok": True, **res}
    except auth.AuthError:
        raise HTTPException(429, "Too many pairing attempts. Wait a few minutes.")
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.get("/api/mobile/devices")
def list_mobile_devices_route():
    return {"ok": True, "devices": mobile.list_devices(ctx.uid())}


@app.delete("/api/mobile/devices/{device_id}")
def revoke_mobile_device_route(device_id: str):
    if not mobile.revoke_device(ctx.uid(), device_id):
        raise HTTPException(404, "Mobile device not found")
    return {"ok": True}


def _wait_for_port(seconds: int = 40):
    """After an update the old KLYP STUDIO is still closing: wait until its address is free."""
    import socket
    until = time.time() + seconds
    while time.time() < until:
        s = socket.socket(socket.AF_INET6 if ":" in config.HOST else socket.AF_INET, socket.SOCK_STREAM)
        try:
            if os.name != "nt":
                s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            s.bind((config.HOST, config.PORT))
            return
        except OSError:
            time.sleep(1)
        finally:
            s.close()


# ================================================================ Offline 140+ Font Library & Editorial Social Posts API
@app.get("/api/fonts")
def list_font_library(category: str = "all", q: str = "", sort: str = "popular"):
    from . import font_library
    return font_library.list_fonts(category=category, q=q, sort=sort, uid=ctx.uid())


@app.get("/api/fonts/pairings")
def list_font_pairings():
    from . import font_library
    return {"pairings": font_library.TYPOGRAPHY_PAIRINGS}


@app.get("/api/fonts/file/{family_id}/{filename}")
def serve_font_file(family_id: str, filename: str):
    from . import font_library
    p = font_library.get_font_file_path(family_id, filename, uid=ctx.uid())
    if not p:
        raise HTTPException(404, "Font file not found.")
    mt = "font/otf" if p.suffix.lower() == ".otf" else "font/ttf"
    return FileResponse(p, media_type=mt, headers={"Cache-Control": "public, max-age=604800"})


@app.post("/api/fonts/favorite")
def favorite_font(body: dict = Body(...)):
    from . import font_library
    fam = str((body or {}).get("family") or "").strip()
    if not fam:
        raise HTTPException(400, "Font family is required.")
    favs = font_library.toggle_favorite(fam, bool((body or {}).get("favorite", True)), uid=ctx.uid())
    return {"ok": True, "favorites": favs}


@app.post("/api/fonts/recent")
def recent_font(body: dict = Body(...)):
    from . import font_library
    fam = str((body or {}).get("family") or "").strip()
    if not fam:
        raise HTTPException(400, "Font family is required.")
    rec = font_library.record_recent(fam, uid=ctx.uid())
    return {"ok": True, "recent": rec}


@app.post("/api/fonts/upload")
async def upload_custom_font(file: UploadFile = File(...)):
    from . import font_library
    if not file.filename:
        raise HTTPException(400, "Filename required.")
    raw = await file.read()
    try:
        entry = font_library.import_custom_font(file.filename, raw, uid=ctx.uid())
        return {"ok": True, "font": entry}
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.get("/api/editorial/presets")
def get_editorial_presets():
    from . import editorial, font_library
    return {
        "presets": editorial.EDITORIAL_PRESETS,
        "bg_presets": editorial.BG_PRESETS,
        "bg_swatches": editorial.BG_SWATCHES,
        "canvas_aspects": editorial.CANVAS_ASPECTS,
        "media_aspects": list(editorial.MEDIA_ASPECTS.keys()),
        "pairings": font_library.TYPOGRAPHY_PAIRINGS,
    }


@app.get("/api/editorial/thumb/{pid}.png")
def editorial_template_thumb(pid: str):
    from . import editorial, editorial_render
    preset = editorial.EDITORIAL_BY_ID.get(pid)
    if not preset:
        raise HTTPException(404, "Editorial preset not found.")
    ed = dict(preset["editorial"])
    # Render crisp 360px-wide thumbnail fast
    w0, h0 = ed["canvas"]["width"], ed["canvas"]["height"]
    scale = 360 / max(1, w0)
    from PIL import Image
    import io
    img, _ = editorial_render.compose_editorial(ed, uid=ctx.uid())
    th = img.convert("RGB").resize((360, max(200, int(round(h0 * scale)))), Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    th.save(buf, format="PNG")
    return Response(buf.getvalue(), media_type="image/png", headers={"Cache-Control": "public, max-age=3600"})


def _resolve_editorial_media(body: dict) -> tuple[Path | None, float, float]:
    jid = str((body or {}).get("job_id") or "").strip()
    cid = str((body or {}).get("clip_id") or "").strip()
    mpath_raw = str((body or {}).get("media_path") or "").strip()
    if jid and cid:
        job, clip = _clip_or_404(jid, cid)
        src = clip.get("src") or job.get("source_path") or ""
        if src and Path(src).is_file():
            return Path(src), float(clip.get("start", 0.0)), float(clip.get("end", 5.0))
    if mpath_raw and Path(mpath_raw).is_file():
        return Path(mpath_raw), float((body or {}).get("start", 0.0)), float((body or {}).get("end", 5.0))
    return None, 0.0, 5.0


@app.post("/api/editorial/preview")
def preview_editorial_post(body: dict = Body(...)):
    from . import editorial_render
    ed_cfg = (body or {}).get("editorial") or body or {}
    media_p, s0, e0 = _resolve_editorial_media(body or {})
    at_sec = float((body or {}).get("at") if (body or {}).get("at") is not None else ((s0 + e0) / 2.0))
    fmt = str((body or {}).get("format") or "png").lower()
    try:
        raw, meta = editorial_render.render_editorial_image(ed_cfg, media_path=media_p, at_sec=at_sec, uid=ctx.uid(), fmt=fmt)
        mt = "image/jpeg" if fmt in ("jpg", "jpeg") else "image/png"
        headers = {"Cache-Control": "no-store"}
        if meta.get("font_warnings"):
            headers["X-Font-Warnings"] = "; ".join(meta["font_warnings"])[:400]
        return Response(raw, media_type=mt, headers=headers)
    except Exception as e:
        raise HTTPException(400, str(e))


@app.post("/api/editorial/export-image")
def export_editorial_image(body: dict = Body(...)):
    from . import editorial_render
    ed_cfg = (body or {}).get("editorial") or body or {}
    media_p, s0, e0 = _resolve_editorial_media(body or {})
    at_sec = float((body or {}).get("at") if (body or {}).get("at") is not None else ((s0 + e0) / 2.0))
    fmt = "jpg" if str((body or {}).get("format") or "png").lower() in ("jpg", "jpeg") else "png"
    try:
        raw, _ = editorial_render.render_editorial_image(ed_cfg, media_path=media_p, at_sec=at_sec, uid=ctx.uid(), fmt=fmt)
        return Response(
            raw,
            media_type="image/jpeg" if fmt == "jpg" else "image/png",
            headers={"Content-Disposition": f'attachment; filename="pullr-editorial.{fmt}"'},
        )
    except Exception as e:
        raise HTTPException(400, str(e))


@app.post("/api/editorial/export-video")
def export_editorial_video(body: dict = Body(...)):
    from . import editorial_render
    ed_cfg = (body or {}).get("editorial") or body or {}
    media_p, s0, e0 = _resolve_editorial_media(body or {})
    if media_p is None or not media_p.is_file():
        raise HTTPException(400, "A video clip or source video is required for video export.")
    out_dir = config.user_dir(ctx.uid()) / "exports"
    out_dir.mkdir(parents=True, exist_ok=True)
    out_mp4 = out_dir / f"editorial_{int(time.time())}.mp4"
    try:
        res = editorial_render.render_editorial_video(
            ed_cfg, media_p, s0, e0, out_mp4, uid=ctx.uid(),
            export_cfg=(body or {}).get("export_quality"),
        )
        return FileResponse(out_mp4, media_type="video/mp4", filename="pullr-editorial.mp4", headers={"X-Export-Width": str(res["width"]), "X-Export-Height": str(res["height"])})
    except Exception as e:
        raise HTTPException(400, str(e))


def _enable_console_file_tee():
    """Mirror stdout/stderr to backend.log & backend_error.log while keeping the CMD window readable."""
    import sys
    log_dir = diagnostics.log_dir()
    class _Tee:
        def __init__(self, stream, path):
            self.stream = stream
            self.path = path
            self._lock = threading.Lock()
        def write(self, data):
            if not data:
                return 0
            try:
                if self.stream:
                    self.stream.write(data)
            except Exception:
                pass
            try:
                with self._lock:
                    with open(self.path, "a", encoding="utf-8", errors="replace") as f:
                        f.write(data)
            except Exception:
                pass
            return len(data)
        def flush(self):
            try:
                if self.stream:
                    self.stream.flush()
            except Exception:
                pass
        def isatty(self):
            return bool(self.stream and hasattr(self.stream, "isatty") and self.stream.isatty())
        def fileno(self):
            return self.stream.fileno()
    if os.environ.get("PULLR_CONSOLE_TEE") == "1":
        sys.stdout = _Tee(sys.stdout, log_dir / "backend.log")
        sys.stderr = _Tee(sys.stderr, log_dir / "backend_error.log")


def main():
    _enable_console_file_tee()
    if os.environ.pop("PEAKCUT_RESTARTING", ""):
        _wait_for_port()
    print("============================================================", flush=True)
    print(f"  KLYP STUDIO Backend Engine | http://{config.HOST}:{config.PORT}", flush=True)
    print(f"  Data Directory:      {config.DATA_DIR}", flush=True)
    print(f"  Log Directory:       {diagnostics.log_dir()}", flush=True)
    print("  Press Ctrl+C or close KLYP STUDIO window to stop safely.", flush=True)
    print("============================================================", flush=True)
    print(f"\n  KLYP STUDIO is running:  {config.PUBLIC_URL}\n", flush=True)
    if not config.ACCOUNTS and (config.HTTPS or config.HOST not in ("127.0.0.1", "localhost", "::1")):
        print("  Sign-in is off, so anyone who can reach this address can use KLYP STUDIO and its AI key.\n"
              "  On a server other people can reach, set PEAKCUT_ACCOUNTS=1 in .env.\n", flush=True)
    # https served by KLYP STUDIO itself (PEAKCUT_SSL_CERT and PEAKCUT_SSL_KEY): Meta only accepts https sign-in return
    # addresses, so a copy without a web server in front needs it to connect Instagram. Servers usually get https
    # from the web server in front instead.
    tls = {"ssl_certfile": config.SSL_CERT, "ssl_keyfile": config.SSL_KEY} if config.SSL_CERT and config.SSL_KEY else {}
    if config.env("PEAKCUT_AUTO_RELOAD") == "1":
        # restart by itself whenever the server code changes (pages in web/ never need a restart)
        uvicorn.run("studio.server:app", host=config.HOST, port=config.PORT, log_level="warning", backlog=4096, reload=True,
                    reload_dirs=[str(config.ROOT / "studio")], reload_includes=["*.py"],
                    proxy_headers=_trust_proxy(), forwarded_allow_ips=list(_PROXY_CIDRS), **tls)
        return
    uvicorn.run(app, host=config.HOST, port=config.PORT, log_level="warning", backlog=4096,
                proxy_headers=_trust_proxy(), forwarded_allow_ips=list(_PROXY_CIDRS), **tls)


if __name__ == "__main__":
    main()

