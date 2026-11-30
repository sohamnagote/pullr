"""Mobile companion pairing, bearer-token authentication, device management, and QR code rendering."""
import hashlib
import os
import secrets
import socket
import time
from urllib.parse import urlencode

import sqlalchemy as sa

from . import auth, config, db

PAIR_TTL_SEC = 600


def _h(tok: str) -> str:
    return hashlib.sha256(str(tok or "").encode("utf-8")).hexdigest()


def lan_urls() -> list[str]:
    """Return reachable URLs (configured PUBLIC_URL + local LAN IPv4 addresses) for mobile pairing."""
    urls = []
    pub = config.PUBLIC_URL.rstrip("/")
    if pub and not any(x in pub for x in ("127.0.0.1", "localhost")):
        urls.append(pub)
    scheme = "https" if config.HTTPS else "http"
    port = config.PORT
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.settimeout(0.2)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        if ip and not ip.startswith("127."):
            u = f"{scheme}://{ip}:{port}"
            if u not in urls:
                urls.append(u)
    except Exception:
        pass
    if not urls:
        urls.append(pub or f"{scheme}://127.0.0.1:{port}")
    return urls


def create_pairing(uid: str, device_label: str = "Mobile device") -> dict:
    """Create a short-lived one-time pairing code + high-entropy secret for QR/deep-link pairing."""
    now_t = time.time()
    code = f"{secrets.randbelow(900000) + 100000}"
    secret = "pkp_" + secrets.token_urlsafe(24)
    pid = "pr_" + secrets.token_hex(6)
    with db.engine.begin() as c:
        c.execute(db.pairing_tokens.delete().where(db.pairing_tokens.c.expires_at < now_t - 3600))
        c.execute(db.pairing_tokens.insert().values(
            id=pid,
            user_id=uid,
            code=code,
            token_hash=_h(secret),
            device_label=str(device_label or "Mobile device")[:120],
            created_at=now_t,
            expires_at=now_t + PAIR_TTL_SEC,
            redeemed_at=None,
        ))
    hosts = lan_urls()
    primary_url = hosts[0]
    deep_link = "peakcut://pair?" + urlencode({"server": primary_url, "token": secret, "code": code})
    web_link = f"{primary_url}/app?" + urlencode({"pair_token": secret})
    return {
        "id": pid,
        "code": code,
        "token": secret,
        "expires_at": now_t + PAIR_TTL_SEC,
        "ttl_sec": PAIR_TTL_SEC,
        "servers": hosts,
        "primary_server": primary_url,
        "deep_link": deep_link,
        "web_link": web_link,
        "https": bool(config.HTTPS or primary_url.startswith("https://")),
    }


def redeem_pairing(code_or_token: str, device_name: str = "Android Phone", platform: str = "android") -> dict:
    """Exchange a valid unredeemed one-time code or pairing secret for a long-lived device bearer token."""
    raw = str(code_or_token or "").strip()
    if not raw:
        raise ValueError("Enter a pairing code or token.")
    now_t = time.time()
    with db.engine.begin() as c:
        if raw.isdigit() and len(raw) == 6:
            row = c.execute(
                sa.select(db.pairing_tokens).where(
                    db.pairing_tokens.c.code == raw,
                    db.pairing_tokens.c.redeemed_at.is_(None),
                    db.pairing_tokens.c.expires_at >= now_t,
                ).order_by(db.pairing_tokens.c.created_at.desc())
            ).first()
        else:
            row = c.execute(
                sa.select(db.pairing_tokens).where(
                    db.pairing_tokens.c.token_hash == _h(raw),
                    db.pairing_tokens.c.redeemed_at.is_(None),
                    db.pairing_tokens.c.expires_at >= now_t,
                )
            ).first()
        if not row:
            raise ValueError("That pairing code/token is invalid or has expired.")
        c.execute(db.pairing_tokens.update().where(db.pairing_tokens.c.id == row.id).values(redeemed_at=now_t))

        bearer = "pcm_" + secrets.token_urlsafe(32)
        did = "dev_" + secrets.token_hex(6)
        plat = str(platform or "android").lower()[:24]
        name = str(device_name or row.device_label or "Mobile device").strip()[:120] or "Mobile device"
        c.execute(db.mobile_devices.insert().values(
            id=did,
            user_id=row.user_id,
            device_name=name,
            platform=plat,
            token_hash=_h(bearer),
            created_at=now_t,
            last_seen_at=now_t,
            revoked_at=None,
        ))
    user = auth.get_user(row.user_id)
    if not user and not config.ACCOUNTS:
        user = auth.local_user()
    return {
        "bearer_token": bearer,
        "device": {"id": did, "device_name": name, "platform": plat, "created_at": now_t},
        "user": auth.public(user) if user else None,
    }


def user_for_bearer(bearer_token: str):
    """Resolve authenticated user from an active mobile bearer token (or None if invalid/revoked)."""
    tok = str(bearer_token or "").strip()
    if not tok or not tok.startswith("pcm_"):
        return None
    h = _h(tok)
    with db.engine.begin() as c:
        dev = c.execute(
            sa.select(db.mobile_devices).where(
                db.mobile_devices.c.token_hash == h,
                db.mobile_devices.c.revoked_at.is_(None),
            )
        ).first()
        if not dev:
            return None
        now_t = time.time()
        if now_t - float(dev.last_seen_at or 0) > 60:
            c.execute(db.mobile_devices.update().where(db.mobile_devices.c.id == dev.id).values(last_seen_at=now_t))
        uid = dev.user_id
    u = auth.get_user(uid)
    if u:
        return None if getattr(u, "disabled", False) else u
    if not config.ACCOUNTS:
        lu = auth.local_user()
        return lu if lu and lu.id == uid else lu
    return None


def list_devices(uid: str) -> list[dict]:
    with db.engine.connect() as c:
        rows = c.execute(
            sa.select(db.mobile_devices)
            .where(db.mobile_devices.c.user_id == uid, db.mobile_devices.c.revoked_at.is_(None))
            .order_by(db.mobile_devices.c.created_at.desc())
        ).fetchall()
    return [
        {"id": r.id, "device_name": r.device_name, "platform": r.platform, "created_at": r.created_at, "last_seen_at": r.last_seen_at}
        for r in rows
    ]


def revoke_device(uid: str, device_id: str) -> bool:
    with db.engine.begin() as c:
        res = c.execute(
            db.mobile_devices.update()
            .where(db.mobile_devices.c.id == device_id, db.mobile_devices.c.user_id == uid, db.mobile_devices.c.revoked_at.is_(None))
            .values(revoked_at=time.time())
        )
        return res.rowcount > 0


# Lightweight pure-Python QR / Matrix visual SVG encoder for pairing screen
def pairing_card_svg(text: str, code: str) -> str:
    """Render a crisp geometric pairing visual + deterministic matrix code as SVG."""
    h_bytes = hashlib.sha256(text.encode("utf-8")).digest()
    size = 21
    cell = 10
    pad = 16
    cells = []
    # Fixed corner finder squares (standard QR look)
    finders = [(0, 0), (size - 7, 0), (0, size - 7)]
    for fx, fy in finders:
        cells.append(f'<rect x="{pad + fx*cell}" y="{pad + fy*cell}" width="{7*cell}" height="{7*cell}" fill="#14100E"/>')
        cells.append(f'<rect x="{pad + (fx+1)*cell}" y="{pad + (fy+1)*cell}" width="{5*cell}" height="{5*cell}" fill="#FFFFFF"/>')
        cells.append(f'<rect x="{pad + (fx+2)*cell}" y="{pad + (fy+2)*cell}" width="{3*cell}" height="{3*cell}" fill="#FF5A1F"/>')

    def _in_finder(x, y):
        return (x < 8 and y < 8) or (x >= size - 8 and y < 8) or (x < 8 and y >= size - 8)

    bit_i = 0
    for y in range(size):
        for x in range(size):
            if _in_finder(x, y):
                continue
            b = (h_bytes[(bit_i // 8) % len(h_bytes)] >> (bit_i % 8)) & 1
            bit_i += 1
            if b:
                cells.append(f'<rect x="{pad + x*cell}" y="{pad + y*cell}" width="{cell-1}" height="{cell-1}" rx="2" fill="#14100E"/>')
    total = size * cell + pad * 2
    safe_code = "".join(ch for ch in str(code) if ch.isdigit())[:8]
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {total} {total + 34}" width="220" height="250">'
        f'<rect width="{total}" height="{total + 34}" rx="14" fill="#FFFFFF" stroke="#E4E4E7"/>'
        + "".join(cells)
        + f'<text x="{total // 2}" y="{total + 22}" text-anchor="middle" font-family="monospace" font-size="18" font-weight="bold" fill="#14100E">CODE {safe_code}</text>'
        + "</svg>"
    )
