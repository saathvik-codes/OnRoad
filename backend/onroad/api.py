"""
OnRoad API (FastAPI).   uvicorn onroad.api:app --port 8100   (from backend/)

Public: catalogue, prices, offers, dealers, on-road breakdowns, search, compare.
Buyers: saved cars (price alerts), quote requests and ranked dealer quotes.
Dealers: claim a showroom (admin approves), answer quote requests, post showroom offers.
Admin: approve dealer claims; review dealer-onboarding invitations (nothing is ever sent without approval).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import math
import logging
import os
import re
import secrets
import time
from collections import defaultdict
from contextlib import closing
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from . import db, onroad_calc, ingest

ENABLE_DOCS = os.getenv("ENABLE_DOCS", "0") == "1"          # API docs only when explicitly enabled (local dev)
app = FastAPI(
    title="OnRoad API", 
    docs_url="/api/docs" if ENABLE_DOCS else None, 
    openapi_url="/api/openapi.json" if ENABLE_DOCS else None,
    redoc_url=None
)

# ── Cross-Origin Resource Sharing (CORS) ──────────────────────────────────────────────
_raw_cors = os.getenv("CORS_ORIGINS", "")
_configured_origins = [o.strip() for o in _raw_cors.split(",") if o.strip()]
_default_origins = ["https://onroad-frontend.onrender.com"] + (
    ["http://localhost:3000", "http://127.0.0.1:3000"] if os.getenv("DEV_CORS") == "1" else [])
_allowed_origins = list(dict.fromkeys(_configured_origins + _default_origins))

# CORS is added at the end of this file so it wraps every other middleware (including the response cache)

@app.middleware("http")
async def add_security_headers(request: Request, call_next):
    response = await call_next(request)
    if request.method in ("POST", "PUT", "PATCH", "DELETE") and response.status_code < 400:
        from . import firestore_sync
        firestore_sync.mark_dirty()
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["X-XSS-Protection"] = "1; mode=block"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=(self)"
    return response

_RESP_CACHE: dict[str, tuple[float, int, bytes, dict]] = {}
_RESP_BYTES = 0


def _cache_reset() -> None:
    global _RESP_BYTES
    _RESP_CACHE.clear(); _RESP_BYTES = 0
_CACHEABLE = ("/api/brands", "/api/explore", "/api/offers", "/api/campaigns", "/api/models/", "/api/bands", "/api/cities",
              "/api/meta", "/api/variant-specs", "/api/updates", "/api/resale", "/api/ownership", "/api/news", "/api/loan-rates", "/api/states", "/api/model-features")
# catalogue data only changes on a refresh / snapshot, and both clear this cache (_cache_reset), so an hour is safe
_CACHE_TTL = float(os.getenv("RESPONSE_CACHE_SECONDS", "3600"))


def _log_activity(request: Request) -> None:
    """One row per car page view / search by a signed-in buyer. Anonymous visits are not recorded."""
    try:
        path = request.url.path
        if request.method != "GET" or not (path.startswith("/api/models/") or path == "/api/search"):
            return
        uid = _uid(request.cookies.get(COOKIE))
        if not uid:
            return
        qp = request.query_params
        if path == "/api/search":
            kind, ref = "search", (qp.get("q") or "").strip()[:80]
            if len(ref) < 2:
                return
        else:
            kind, ref = "view", path[len("/api/models/"):].strip("/")[:120]
        with closing(db.connect()) as conn, conn:
            conn.execute("""CREATE TABLE IF NOT EXISTS activity (id INTEGER PRIMARY KEY AUTOINCREMENT, account_id INTEGER, kind TEXT,
                            ref TEXT, city TEXT, created TEXT DEFAULT (datetime('now')))""")
            last = conn.execute("SELECT kind, ref FROM activity WHERE account_id = ? ORDER BY id DESC LIMIT 1", (uid,)).fetchone()
            if last and tuple(last) == (kind, ref):
                return                                   # the same page again: one row is enough
            conn.execute("INSERT INTO activity (account_id, kind, ref, city) VALUES (?, ?, ?, ?)", (uid, kind, ref, qp.get("city")))
        from . import firestore_sync
        firestore_sync.mark_dirty()
    except Exception:
        pass


@app.middleware("http")
async def cache_public_reads(request: Request, call_next):
    """Public catalogue reads are identical for everyone until the next data refresh, so keep them for a few minutes."""
    import time as _time
    from fastapi.responses import Response as _Resp
    path = request.url.path
    _log_activity(request)                         # signed-in buyers' views and searches (Recently viewed, follow-ups)
    if request.method != "GET" or not path.startswith(_CACHEABLE) or _CACHE_TTL <= 0:
        return await call_next(request)
    key = str(request.url.path) + "?" + str(request.url.query)
    hit = _RESP_CACHE.get(key)
    if hit and hit[0] > _time.time():
        return _Resp(content=hit[2], status_code=hit[1], headers=hit[3])
    response = await call_next(request)
    if response.status_code != 200:
        return response
    body = b"".join([chunk async for chunk in response.body_iterator])
    headers = {k: v for k, v in response.headers.items()
               if k.lower() not in ("content-length", "set-cookie", "vary") and not k.lower().startswith("access-control-")}
    headers["Cache-Control"] = f"public, max-age={int(_CACHE_TTL)}, stale-while-revalidate=86400"
    # bounded: at most ~300 responses / 40 MB (the server has 512 MB), and very large ones aren't kept
    if len(body) < 1_500_000:
        global _RESP_BYTES
        if len(_RESP_CACHE) >= 300 or _RESP_BYTES + len(body) > 40_000_000:
            _RESP_CACHE.clear(); _RESP_BYTES = 0
        _RESP_CACHE[key] = (_time.time() + _CACHE_TTL, 200, body, headers)
        _RESP_BYTES += len(body)
    return _Resp(content=body, status_code=200, headers=headers)


db.init()
LOGOS = db.ROOT / "data" / "logos"
COOKIE = "or_session"
SESSION_DAYS = 60     # renewed every time the app or site checks the account, so active users stay signed in
SECURE = os.getenv("COOKIE_SECURE", "0") == "1"


def q(sql: str, params: tuple = ()) -> list[dict]:
    with closing(db.connect()) as conn:
        return [dict(r) for r in conn.execute(sql, params)]


def one(sql: str, params: tuple = ()) -> dict | None:
    rows = q(sql, params)
    return rows[0] if rows else None


# ── Auth (salted PBKDF2 passwords, signed httpOnly cookie) ──────────────────────────────────────────────
def _secret() -> bytes:
    if os.getenv("API_SECRET"):
        return os.getenv("API_SECRET").encode()
    f = db.ROOT / "data" / ".api_secret"
    if not f.exists():
        f.write_text(secrets.token_hex(32))
    return f.read_text().strip().encode()


def _hash(pw: str, salt: str | None = None) -> str:
    salt = salt or secrets.token_hex(16)
    return f"pbkdf2${salt}${hashlib.pbkdf2_hmac('sha256', pw.encode(), bytes.fromhex(salt), 310_000).hex()}"


def _check(pw: str, stored: str) -> bool:
    _, salt, digest = stored.split("$")
    return secrets.compare_digest(hashlib.pbkdf2_hmac("sha256", pw.encode(), bytes.fromhex(salt), 310_000).hex(), digest)


def _sign(uid: int) -> str:
    payload = f"{uid}.{int(time.time()) + SESSION_DAYS * 86400}"
    sig = base64.urlsafe_b64encode(hmac.new(_secret(), payload.encode(), hashlib.sha256).digest()).decode().rstrip("=")
    return f"{payload}.{sig}"


def _uid(token: str | None) -> int | None:
    try:
        uid, exp, sig = (token or "").split(".")
        good = base64.urlsafe_b64encode(hmac.new(_secret(), f"{uid}.{exp}".encode(), hashlib.sha256).digest()).decode().rstrip("=")
        return int(uid) if hmac.compare_digest(sig, good) and int(exp) > time.time() else None
    except (ValueError, TypeError):
        return None


def _ensure_phone_columns() -> None:
    with closing(db.connect()) as conn, conn:
        cols = {r[1] for r in conn.execute("PRAGMA table_info(accounts)")}
        if "phone_verified_at" not in cols:      # set when the buyer confirms the number with an SMS code
            conn.execute("ALTER TABLE accounts ADD COLUMN phone_verified_at TEXT")


try:
    _ensure_phone_columns()
except Exception:
    pass


def account(request: Request) -> dict:
    uid = _uid(request.cookies.get(COOKIE))
    acc = one("""SELECT id, email, name, phone, role, phone_verified_at IS NOT NULL AS phone_verified
                 FROM accounts WHERE id = ?""", (uid,)) if uid else None
    if not acc:
        raise HTTPException(401, "Please log in")
    return acc


def role(*allowed: str):
    def dep(acc: dict = Depends(account)) -> dict:
        if acc["role"] not in allowed:
            raise HTTPException(403, "Not allowed for this account")
        return acc
    return dep


_tries: dict[str, list[float]] = defaultdict(list)


class SignupIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    email: str = Field(max_length=120)
    phone: str | None = Field(default=None, max_length=20)
    password: str = Field(min_length=8, max_length=200)
    role: str = "buyer"


class LoginIn(BaseModel):
    email: str
    password: str


@app.post("/api/auth/signup")
def signup(body: SignupIn, response: Response):
    email = body.email.strip().lower()
    if not re.match(r"^[^@\s]+@[^@\s]+\.[a-z]{2,}$", email, re.I):
        raise HTTPException(400, "Enter a valid email address.")
    if body.role not in ("buyer", "dealer"):
        raise HTTPException(400, "Unknown account type.")
    if one("SELECT 1 AS x FROM accounts WHERE email = ?", (email,)):
        raise HTTPException(400, "An account with this email already exists.")
    with closing(db.connect()) as conn, conn:
        uid = conn.execute("INSERT INTO accounts (email, name, phone, pw_hash, role) VALUES (?, ?, ?, ?, ?)",
                           (email, body.name.strip(), body.phone, _hash(body.password), body.role)).lastrowid
    response.set_cookie(COOKIE, _sign(uid), max_age=SESSION_DAYS * 86400, httponly=True, samesite="lax", secure=SECURE, path="/")
    return {"id": uid, "email": email, "name": body.name, "role": body.role}


@app.post("/api/auth/login")
def login(body: LoginIn, request: Request, response: Response):
    key = f"{body.email.lower()}|{request.client.host if request.client else ''}"
    _tries[key] = [t for t in _tries[key] if time.time() - t < 900]
    if len(_tries[key]) >= 8:
        raise HTTPException(429, "Too many attempts. Try again in 15 minutes.")
    _tries[key].append(time.time())
    acc = one("SELECT * FROM accounts WHERE email = ?", (body.email.strip().lower(),))
    if not acc or not _check(body.password, acc["pw_hash"]):
        raise HTTPException(401, "Email or password is wrong.")
    response.set_cookie(COOKIE, _sign(acc["id"]), max_age=SESSION_DAYS * 86400, httponly=True, samesite="lax", secure=SECURE, path="/")
    return {k: acc[k] for k in ("id", "email", "name", "role")}


class GoogleIn(BaseModel):
    id_token: str


# Google OAuth client IDs whose sign-in tokens we accept (web client first; the Android app asks Google for a token
# issued to the web client too). GOOGLE_CLIENT_IDS="id1,id2" overrides.
GOOGLE_CLIENT_IDS = [x.strip() for x in os.getenv("GOOGLE_CLIENT_IDS",
                     "1072418446057-pmhgl0qj23soqt5vmg2huhprejc14p4o.apps.googleusercontent.com,"
                     "1072418446057-hc9bck9eis4v6fgf5nmcieggrfbbqf04.apps.googleusercontent.com").split(",") if x.strip()]


@app.get("/api/auth/google/config")
def google_config():
    return {"client_id": GOOGLE_CLIENT_IDS[0] if GOOGLE_CLIENT_IDS else None}


@app.post("/api/auth/google")
def google_login(body: GoogleIn, response: Response):
    """Sign in with Google: the ID token is checked by Google itself (signature, expiry), and must be issued to one of
    our client IDs for a verified email. An existing OnRoad account with that email is signed in; otherwise one is made."""
    import secrets
    import httpx
    try:
        r = httpx.get("https://oauth2.googleapis.com/tokeninfo", params={"id_token": body.id_token}, timeout=15)
    except Exception:
        raise HTTPException(503, "Couldn't reach Google. Try again.")
    t = r.json() if r.status_code == 200 else {}
    if not t or t.get("aud") not in GOOGLE_CLIENT_IDS or t.get("iss") not in ("accounts.google.com", "https://accounts.google.com"):
        raise HTTPException(401, "Google sign-in couldn't be verified.")
    if str(t.get("email_verified")).lower() != "true" or not t.get("email"):
        raise HTTPException(401, "Your Google account's email isn't verified.")
    email = t["email"].strip().lower()
    acc = one("SELECT * FROM accounts WHERE email = ?", (email,))
    if not acc:
        with closing(db.connect()) as conn, conn:
            uid = conn.execute("INSERT INTO accounts (email, name, phone, pw_hash, role) VALUES (?, ?, ?, ?, ?)",
                               (email, (t.get("name") or email.split("@")[0]).strip(), None,
                                _hash(secrets.token_urlsafe(24)), "buyer")).lastrowid      # no password: Google signs them in
        acc = one("SELECT * FROM accounts WHERE id = ?", (uid,))
    response.set_cookie(COOKIE, _sign(acc["id"]), max_age=SESSION_DAYS * 86400, httponly=True, samesite="lax", secure=SECURE, path="/")
    return {k: acc[k] for k in ("id", "email", "name", "role")}


@app.post("/api/auth/logout")
def logout(response: Response):
    response.delete_cookie(COOKIE, path="/")
    return {"ok": True}


class PhoneSendIn(BaseModel):
    phone: str = Field(min_length=10, max_length=20)


class PhoneCheckIn(BaseModel):
    phone: str = Field(min_length=10, max_length=20)
    code: str = Field(min_length=4, max_length=8)


@app.get("/api/auth/phone-config")
def phone_config():
    """Whether OnRoad verifies mobile numbers by SMS code, and whether it's needed (to ask showrooms for quotes)."""
    from . import phone_otp
    m = phone_otp.mode()
    return {"enabled": m != "off", "required": m == "required", "length": 6, "country": "+91"}


@app.post("/api/phone/send")
def phone_send(body: PhoneSendIn, request: Request, acc: dict = Depends(account)):
    """Texts a 6-digit code (Message Central). Limits: 1 per 30 s and 5 per hour per buyer, 5 per day per number."""
    from . import phone_otp
    try:
        return phone_otp.send(acc["id"], body.phone)
    except phone_otp.OtpError as e:
        raise HTTPException(e.status, str(e))


@app.post("/api/phone/verify")
def phone_verify(body: PhoneCheckIn, acc: dict = Depends(account)):
    from . import phone_otp
    try:
        phone = phone_otp.verify(acc["id"], body.phone, body.code)
    except phone_otp.OtpError as e:
        raise HTTPException(e.status, str(e))
    with closing(db.connect()) as conn, conn:
        conn.execute("UPDATE accounts SET phone = ?, phone_verified_at = datetime('now') WHERE id = ?", (phone, acc["id"]))
    return {"phone": phone, "phone_verified": True}


@app.get("/api/auth/me")
def me(response: Response, acc: dict = Depends(account)):
    # sliding session: each check pushes the expiry 60 days out, so only people inactive for 60 days sign in again
    response.set_cookie(COOKIE, _sign(acc["id"]), max_age=SESSION_DAYS * 86400, httponly=True, samesite="lax", secure=SECURE, path="/")
    return acc


# ── Catalogue ───────────────────────────────────────────────────────────────────────────────────────────
LATEST_PRICE = """SELECT p.ex_showroom_inr, p.fetched_at, p.source_url FROM prices p
                  WHERE p.variant_id = v.id AND p.city = ? ORDER BY p.fetched_at DESC LIMIT 1"""


LIVE = ("o.active = 1 AND (o.valid_until IS NULL OR o.valid_until = '' OR o.valid_until >= date('now', 'localtime')) "
        "AND (o.city IS NULL OR o.city = '' OR lower(o.city) = lower(?))")


def _offers(where: str, params: tuple, city: str) -> list[dict]:
    """Current offers (expired ones hidden), one row per distinct offer, biggest first."""
    rows = q(f"""SELECT o.* FROM offers o WHERE {LIVE} AND {where}
                 GROUP BY o.brand_slug, ifnull(o.model_name, ''), o.title, ifnull(o.amount_inr, 0), ifnull(o.kind, ''), ifnull(o.variant, ''),
                          ifnull(o.dealer_id, '')
                 ORDER BY o.amount_inr IS NULL, o.amount_inr DESC""", (city, *params))
    _link_offer_models(rows)
    today = __import__("datetime").date.today()
    for r in rows:
        r["days_left"] = ((__import__("datetime").date.fromisoformat(r["valid_until"]) - today).days
                          if r.get("valid_until") else None)
    return rows


CRASH_TESTS = db.ROOT / "data" / "research" / "crash_tests.json"


def _crash_tests(brand_name: str, model_name: str) -> list[dict]:
    """Official Bharat NCAP / Global NCAP results for this model (data/research/crash_tests.json, every record sourced).
    Empty list = no verified official result; the UI says so instead of showing a rating."""
    if not CRASH_TESTS.exists():
        return []
    import json as _json
    norm = lambda t: re.sub(r"[^a-z0-9]", "", (t or "").lower())
    b, m = norm(brand_name), norm(model_name)
    out = [r for r in _json.loads(CRASH_TESTS.read_text(encoding="utf-8"))
           if norm(r.get("brand"))[:4] == b[:4] and norm(r.get("model")) and
           (norm(r.get("model")) == m or (len(norm(r.get("model"))) >= 4 and (m.startswith(norm(r.get("model"))) or norm(r.get("model")).startswith(m))))]
    return sorted(out, key=lambda r: r.get("test_date") or "", reverse=True)


def _gallery(m: dict, variants: list[dict]) -> list[dict]:
    """Model image, then each distinct variant / colour image, then the manufacturer's feature photos (official only)."""
    out, seen = [], set()
    def add(url, label, kind):
        if url and url not in seen:
            seen.add(url); out.append({"url": url, "label": label, "kind": kind})
    img = m.get("image_url")
    if not img:
        alt = one("SELECT image_url FROM models WHERE brand_slug = ? AND (name = ? OR slug = ?) AND image_url IS NOT NULL AND image_url != '' LIMIT 1",
                  (m.get("brand_slug"), m.get("name"), m.get("slug")))
        if alt and alt.get("image_url"):
            img = alt["image_url"]
            m["image_url"] = img
    if not img:
        for v in variants:
            if v.get("image_url"):
                img = v["image_url"]
                m["image_url"] = img
                break
    add(img, m.get("name"), "model")
    for v in variants:
        add(v.get("image_url"), v.get("name"), "variant")
    try:                                   # model photo galleries (onroad/gallery_sync.py): exterior first, then interior
        for r in q("SELECT url, label, kind FROM model_gallery WHERE model_id = ? ORDER BY kind = 'Interior', rowid", (m["id"],)):
            add(r["url"], r["label"], (r["kind"] or "photo").lower())
    except Exception:
        pass
    try:
        alt_id1 = m["id"].replace('-', '_')
        alt_id2 = m["id"].replace('_', '-')
        rows = q("SELECT key, image_url FROM feature_images WHERE model_id = ? OR model_id = ? OR model_id = ?", (m["id"], alt_id1, alt_id2))
        have = {r["key"] for r in rows}
        # no maker feature photo for a key: use a gallery shot whose caption names that feature ("Sunroof", "Instrument cluster")
        from . import feature_images as _fi
        for g in q("SELECT url, label FROM model_gallery WHERE model_id = ?", (m["id"],)):
            k = _fi.classify(g["label"] or "")
            if k and k not in have:
                have.add(k); rows.append({"key": k, "image_url": g["url"]})
        # what buyers care about first, then the rest; at most 12 so the carousel stays quick to swipe
        order = ["panoramic_sunroof", "sunroof", "adas", "camera_360", "digital_cluster", "touchscreen", "ventilated_seats", "premium_audio",
                 "wireless_charger", "ambient_lighting", "hud", "powered_driver_seat", "airbags_6", "led_headlamps", "alloy_wheels"]
        rank = {k: i for i, k in enumerate(order)}
        for r in sorted(rows, key=lambda r: rank.get(r["key"], 99))[:12]:
            add(r["image_url"], r["key"].replace("_", " ").title(), "feature")
    except Exception:
        pass
    return out


def _price_order(city: str) -> list[str]:
    """Cities that have prices, best stand-in first for `city`: same state, then nearest by distance."""
    import math
    key = city.strip().lower()
    if key in _PRICE_ORDER:
        return _PRICE_ORDER[key]
    coords = {k.lower(): v for k, v in CITIES.items()}
    st = onroad_calc.STATE_OF_CITY.get(key)
    here = coords.get(key)
    have = [r["city"] for r in q("SELECT DISTINCT city FROM prices WHERE city <> 'India (national)'")]

    def dist(c):
        there = coords.get(c.lower())
        if not here or not there:
            return 1e9
        la1, lo1, la2, lo2 = map(math.radians, (*here, *there))
        return 6371 * 2 * math.asin(math.sqrt(math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2))
    order = sorted(have, key=lambda c: (onroad_calc.STATE_OF_CITY.get(c.lower()) != st, dist(c), c != "Hyderabad"))
    _PRICE_ORDER[key] = order
    return order


_PRICE_ORDER: dict[str, list[str]] = {}


_PICK_BUILT: dict[str, tuple] = {}            # city key -> prices version the stored pick was built from
_PICK_VER: dict = {"at": 0.0, "v": None}
_PICK_LOCK = __import__("threading").Lock()


def _prices_version(conn) -> tuple:
    """Changes whenever prices are added or removed; checked at most once a minute."""
    if time.time() - _PICK_VER["at"] > 60 or _PICK_VER["v"] is None:
        _PICK_VER["v"] = tuple(conn.execute("SELECT MAX(rowid), COUNT(*) FROM prices").fetchone())
        _PICK_VER["at"] = time.time()
    return _PICK_VER["v"]


def _pick(city: str) -> tuple[str, tuple]:
    """CTE `pick`: one current ex-showroom price per variant for `city`: that city's own price, else the brand's national
    list, else the nearest city in the same state that the brand lists, else the nearest listed city anywhere.
    Newest first within each.

    Ranking all ~55k price rows per request made the first uncached call of every page take ~10 s on the server, so the
    result is stored per city in pick_cache and rebuilt only when the prices change (refresh / snapshot)."""
    key = city.strip().lower()
    with closing(db.connect()) as conn:
        ver = _prices_version(conn)
        if key not in _PICK_BUILT:                 # after a restart: what was built before, if the table exists
            try:
                row = conn.execute("SELECT ver FROM pick_meta WHERE city_key = ?", (key,)).fetchone()
                if row:
                    _PICK_BUILT[key] = tuple(__import__("json").loads(row[0]))
            except Exception:
                pass
        if _PICK_BUILT.get(key) != ver:
            with _PICK_LOCK:
                if _PICK_BUILT.get(key) != ver:
                    order = [c for c in _price_order(city) if c.lower() != key][:60]
                    case = ("CASE " + " ".join("WHEN p.city = ? THEN %d" % (i + 2) for i in range(len(order))) + " ELSE 999 END"
                            if order else "999")
                    conn.execute("""CREATE TABLE IF NOT EXISTS pick_cache (city_key TEXT NOT NULL, variant_id TEXT NOT NULL,
                                    ex_showroom_inr INTEGER, city TEXT, fetched_at TEXT, source_url TEXT,
                                    PRIMARY KEY (city_key, variant_id)) WITHOUT ROWID""")
                    conn.execute("DELETE FROM pick_cache WHERE city_key = ?", (key,))
                    conn.execute(f"""INSERT INTO pick_cache SELECT ?, variant_id, ex_showroom_inr, city, fetched_at, source_url FROM (
                                     SELECT p.*, ROW_NUMBER() OVER (PARTITION BY p.variant_id ORDER BY
                                            CASE WHEN lower(p.city) = ? THEN 0 WHEN p.city = 'India (national)' THEN 1 ELSE {case} END,
                                            p.fetched_at DESC) AS rn
                                     FROM prices p) WHERE rn = 1""", (key, key, *order))
                    conn.execute("CREATE TABLE IF NOT EXISTS pick_meta (city_key TEXT PRIMARY KEY, ver TEXT)")
                    conn.execute("INSERT OR REPLACE INTO pick_meta VALUES (?, ?)", (key, __import__("json").dumps(list(ver))))
                    conn.commit()
                    _PICK_BUILT[key] = ver
    sql = """pick AS MATERIALIZED (SELECT variant_id, ex_showroom_inr, city, fetched_at, source_url FROM pick_cache WHERE city_key = ?)"""
    return sql, (key,)


def _price_city(city: str) -> str:
    """Brands with one national list publish it under one city; fall back to it when the city has no prices."""
    return city


@app.get("/api/brands")
def brands(city: str = "Hyderabad", vehicle_type: str | None = None):
    cte, cp = _pick(city)
    vt_cond = "AND b.vehicle_type = ?" if vehicle_type else ""
    vt_params = (vehicle_type,) if vehicle_type else ()
    rows = q(f"""WITH {cte} SELECT b.slug, b.name, b.segment, b.vehicle_type, b.website, b.last_refresh, b.refresh_note,
                       (SELECT COUNT(*) FROM models m WHERE m.brand_slug = b.slug AND m.active = 1) AS models,
                       (SELECT MIN(px.ex_showroom_inr) FROM variants v JOIN models m ON m.id = v.model_id
                          JOIN pick px ON px.variant_id = v.id
                          WHERE m.brand_slug = b.slug AND v.active = 1) AS from_inr,
                       (SELECT COUNT(*) FROM dealers d WHERE d.brand_slug = b.slug AND d.active = 1 AND lower(d.city) = lower(?)) AS dealers_here,
                       (SELECT COUNT(*) FROM offers o WHERE o.brand_slug = b.slug AND {LIVE}) AS offers
                FROM brands b WHERE 1=1 {vt_cond}""", (*cp, city, city, *vt_params))
    # cheapest starting price first; brands without a public price (price on request) go last, by name
    rows.sort(key=lambda r: (r["from_inr"] is None, r["from_inr"] or 0, r["name"]))
    for r in rows:
        r["logo"] = _logo_url(r["slug"])
    return rows



def _logo_file(slug: str) -> Path | None:
    for ext in ("svg", "png", "webp", "jpg"):
        f = LOGOS / f"{slug}.{ext}"
        if f.exists():
            return f
    return None


def _logo_url(slug: str) -> str | None:
    f = _logo_file(slug)
    if not f:
        return None
    try:
        v = int(f.stat().st_mtime)
        return f"/api/logos/{slug}?v={v}"
    except Exception:
        return f"/api/logos/{slug}"


@app.get("/api/logos/{slug}")
def logo(slug: str, v: str | None = None):
    f = _logo_file(re.sub(r"[^a-z0-9_-]", "", slug))
    if not f:
        raise HTTPException(404, "No logo")
    cache = "public, max-age=31536000, immutable" if v else "no-cache, must-revalidate"
    return FileResponse(f, headers={"Cache-Control": cache})


def _variants(model_id: str, city: str) -> list[dict]:
    cte, cp = _pick(city)
    rows = q(f"""WITH {cte}
                SELECT v.*, pk.ex_showroom_inr, pk.city AS price_city, pk.fetched_at AS price_as_of, pk.source_url AS price_source
                FROM variants v LEFT JOIN pick pk ON pk.variant_id = v.id
                WHERE v.model_id = ? AND v.active = 1 ORDER BY pk.ex_showroom_inr""", (*cp, model_id))
    return rows


def _engine_cc(v: dict) -> int | None:
    """Engine size for the insurance band: published cc, else read from the variant name ("1.5 MPi" -> 1497 cc band)."""
    if v.get("engine_cc"):
        return v["engine_cc"]
    m = re.search(r"(?<![\d.])([0-4]\.\d)\s?(?:l\b|litre|mpi|crdi|turbo|tsi|tgdi|gdi|dsl|diesel|petrol|vtvt|k|ecoboost|[a-z]|$)", (v.get("name") or "").lower())
    if not m:
        return None
    litres = float(m.group(1))
    return int(litres * 1000) - (3 if litres in (1.0, 1.5) else 0)   # 1.0 L ~ 998 cc, 1.5 L ~ 1497 cc stay inside their bands


METRO_CLUSTERS = {
    "gurugram": ["gurugram", "gurgaon", "delhi", "new delhi", "noida", "faridabad", "ghaziabad"],
    "gurgaon": ["gurgaon", "gurugram", "delhi", "new delhi", "noida", "faridabad", "ghaziabad"],
    "delhi": ["delhi", "new delhi", "gurugram", "gurgaon", "noida", "faridabad", "ghaziabad"],
    "new delhi": ["new delhi", "delhi", "gurugram", "gurgaon", "noida", "faridabad", "ghaziabad"],
    "noida": ["noida", "delhi", "new delhi", "ghaziabad", "gurugram", "gurgaon", "faridabad"],
    "faridabad": ["faridabad", "delhi", "new delhi", "gurugram", "gurgaon", "noida"],
    "ghaziabad": ["ghaziabad", "noida", "delhi", "new delhi"],
    "bengaluru": ["bengaluru", "bangalore"],
    "bangalore": ["bangalore", "bengaluru"],
    "mumbai": ["mumbai", "navi mumbai", "thane"],
    "navi mumbai": ["navi mumbai", "mumbai", "thane"],
    "thane": ["thane", "mumbai", "navi mumbai"],
    "hyderabad": ["hyderabad", "secunderabad", "rangareddy"],
    "secunderabad": ["secunderabad", "hyderabad", "rangareddy"],
    "chennai": ["chennai", "poonamallee"],
    "ahmedabad": ["ahmedabad", "gandhinagar"],
    "gandhinagar": ["gandhinagar", "ahmedabad"],
    "jaipur": ["jaipur", "jaipur (rj)"],
    "jaipur (rj)": ["jaipur (rj)", "jaipur"],
}


def _dealers_for(brand_slug: str, city: str, lat: float | None = None, lng: float | None = None) -> list[dict]:
    if lat is not None and lng is not None:
        # the buyer shared their location (works for any village / town): nearest showrooms of this brand anywhere,
        # by straight-line distance from that exact point, using the coordinates from the brand's own dealer locator
        near = q("SELECT * FROM dealers WHERE brand_slug = ? AND active = 1 AND lat IS NOT NULL AND lng IS NOT NULL", (brand_slug,))
        for d in near:
            d["distance_km"] = _km(lat, lng, d["lat"], d["lng"])
            d["near_you"] = True
        near.sort(key=lambda d: d["distance_km"])
        if near:
            return near[:25]
    city_norm = (city or "").strip().lower()
    st_city = onroad_calc.STATE_OF_CITY.get(city_norm)
    # metro aliases only within the same state (Gurugram is Haryana: Delhi / Noida showrooms register in other states)
    aliases = [a for a in METRO_CLUSTERS.get(city_norm, [city_norm])
               if onroad_calc.STATE_OF_CITY.get(a, st_city) == st_city] or [city_norm]
    placeholders = ",".join("?" for _ in aliases)
    rows = q(f"SELECT * FROM dealers WHERE brand_slug = ? AND active = 1 AND lower(city) IN ({placeholders})",
             (brand_slug, *aliases))

    if not rows:
        st = onroad_calc.STATE_OF_CITY.get(city_norm)
        if st:
            state_info = (onroad_calc.rules().get("states") or {}).get(st) or {}
            state_name = state_info.get("name", "")
            rows = q("""SELECT * FROM dealers WHERE brand_slug = ? AND active = 1 AND
                        (upper(state) = ? OR lower(state) LIKE ? OR lower(state) LIKE ?)""",
                     (brand_slug, st.upper(), f"%{state_name.lower()}%", f"%{city_norm}%"))
            # trust the showroom's city over its state field (some brand locators mislabel the state)
            rows = [d for d in rows if onroad_calc.STATE_OF_CITY.get((d.get("city") or "").strip().lower(), st) == st]
            for d in rows:
                d["outside_city"] = True       # same state, different city: the UI labels these as nearest in the state

    # no showroom in this city or state: say so (never show another region's showrooms as if they were local)

    c_coords = CITIES.get(city.title()) or CITIES.get(city)
    ref_lat = lat if lat is not None else (c_coords[0] if c_coords else None)
    ref_lng = lng if lng is not None else (c_coords[1] if c_coords else None)

    for d in rows:
        if ref_lat and ref_lng and d.get("lat") and d.get("lng"):
            d["distance_km"] = _km(ref_lat, ref_lng, d["lat"], d["lng"])
        else:
            d["distance_km"] = None

    if ref_lat and ref_lng:
        rows.sort(key=lambda d: d["distance_km"] if d["distance_km"] is not None else 1e9)

    try:                                   # OnRoad buyers' rating summary
        own = {r["dealer_id"]: r for r in q("""SELECT dealer_id, AVG(rating) AS avg, COUNT(*) AS n,
                     AVG(CASE WHEN no_forced_addons THEN 1.0 ELSE 0 END) AS no_addons FROM dealer_reviews GROUP BY dealer_id""")}
        for d in rows:
            if d["id"] in own:
                d["onroad_rating"], d["onroad_count"], d["no_addons_share"] = own[d["id"]]["avg"], own[d["id"]]["n"], own[d["id"]]["no_addons"]
    except Exception:
        pass
    _google(rows)
    return rows


def _google(rows: list[dict]) -> None:
    """Google rating and showroom photo where the dealer is matched (onroad/places.py; nothing without GOOGLE_PLACES_KEY).
    The photo is served live through /api/dealer-photo (Google's terms: photos are not stored), credited to its author."""
    try:
        rated = {r["dealer_id"]: r for r in q("SELECT * FROM dealer_places WHERE place_id IS NOT NULL")}
    except Exception:
        rated = {}
    from urllib.parse import quote
    from . import places
    street = places.street_enabled()
    for d in rows:
        g = rated.get(d["id"])
        if not g:
            if street and d.get("lat") and d.get("lng"):        # no Places listing: the street-front photo, if any exists
                d["photo_url"] = f"/api/dealer-photo?id={quote(d['id'], safe='')}"
                d["photo_credit"] = "Street view of this address"
            continue
        if g.get("rating") is not None:
            d["google_rating"], d["google_count"], d["google_maps_uri"] = g["rating"], g["rating_count"], g["maps_uri"]
        # the brand locator's data can be stale: Google's live listing wins for the pin and the phone number
        if g.get("g_lat") and g.get("g_lng"):
            d["lat"], d["lng"], d["location_verified"] = g["g_lat"], g["g_lng"], True
        if g.get("g_phone"):
            same = d.get("phone") and re.sub(r"\D", "", g["g_phone"])[-10:] in re.sub(r"\D", "", d["phone"])
            if not d.get("phone"):
                d["phone"] = g["g_phone"]                          # maker lists none: Google's is the only number
            elif not same:
                d["alt_phone"] = g["g_phone"]                      # maker's official line stays first; Google's shown too
            d["phone_verified"] = bool(same) or not d.get("alt_phone")
        if g.get("status") in ("CLOSED_PERMANENTLY", "CLOSED_TEMPORARILY"):
            d["closed"] = g["status"]
        if g.get("photo"):
            d["photo_url"] = f"/api/dealer-photo?id={quote(d['id'], safe='')}"
            d["photo_credit"] = f"Photo: {g.get('photo_by') or 'Google user'} · Google"
        elif street and d.get("lat") and d.get("lng"):
            d["photo_url"] = f"/api/dealer-photo?id={quote(d['id'], safe='')}"
            d["photo_credit"] = "Street view of this address"


@app.get("/api/dealer-photo")
def dealer_photo(id: str, w: int = 800):
    from fastapi.responses import RedirectResponse
    from . import places
    from fastapi.responses import Response
    u = places.photo_uri(id, max(200, min(w, 1600)))
    if u:
        return RedirectResponse(u, status_code=302, headers={"Cache-Control": "public, max-age=3600"})
    d = one("SELECT lat, lng FROM dealers WHERE id = ?", (id,))
    got = places.street_photo(d["lat"], d["lng"], w) if d and d.get("lat") and d.get("lng") else None
    if not got:
        raise HTTPException(404, "No photo for this showroom")
    body, ctype, credit = got                      # served live, not stored (Street View / Mapillary terms)
    return Response(body, media_type=ctype, headers={"Cache-Control": "public, max-age=3600", "X-Photo-Credit": credit})



@app.get("/api/brands/{slug}")
def brand(slug: str, city: str = "Hyderabad"):
    b = one("SELECT * FROM brands WHERE slug = ?", (slug,))
    if not b:
        raise HTTPException(404, "Unknown brand")
    models = q("SELECT * FROM models WHERE brand_slug = ? AND active = 1 ORDER BY name", (slug,))
    for m in models:
        vs = _variants(m["id"], city)
        prices = [v["ex_showroom_inr"] for v in vs if v["ex_showroom_inr"]]
        m.update(variants=len(vs), from_inr=min(prices) if prices else None, to_inr=max(prices) if prices else None,
                 fuels=sorted({v["fuel"] for v in vs if v["fuel"]}), transmissions=sorted({v["transmission"] for v in vs if v["transmission"]}))
    b["logo"] = _logo_url(slug)
    return {**b, "models": models,
            "offers": _offers("o.brand_slug = ?", (slug,), city),
            "dealers": _dealers_for(slug, city)}


@app.get("/api/models/{brand}/{model}")
def model(brand: str, model: str, city: str = "Hyderabad", lat: float | None = None, lng: float | None = None):
    mid = f"{brand}/{model}"
    mid_alt = f"{brand.replace('-', '_')}/{model.replace('-', '_')}"
    mid_alt2 = f"{brand.replace('_', '-')}/{model.replace('_', '-')}"
    m = one("""SELECT m.*, b.name AS brand_name, b.vehicle_type AS brand_vehicle_type 
               FROM models m JOIN brands b ON b.slug = m.brand_slug 
               WHERE m.id = ? OR m.id = ? OR m.id = ?""", (mid, mid_alt, mid_alt2))
    if not m:
        raise HTTPException(404, "Unknown model")
    mid = m["id"]
    brand = m["brand_slug"]
    vt = m.get("vehicle_type") or m.get("brand_vehicle_type") or "car"
    variants = _variants(mid, city)
    from .names import display_names                  # tidy names for buyers; the published one stays as published_name
    display_names(m.get("brand_name") or "", m.get("name") or "", variants)
    for v in variants:
        v["published_name"], v["name"] = v["name"], v.pop("display_name")
    for v in variants:
        if v["ex_showroom_inr"]:
            v["onroad"] = onroad_calc.estimate(v["ex_showroom_inr"], city=city, fuel=v["fuel"], engine_cc=_engine_cc(v),
                                               battery_kwh=v["battery_kwh"], vehicle_type=vt).to_dict()

    dealers = _dealers_for(brand, city, lat, lng)
    offers = _offers("o.brand_slug = ? AND (o.model_name IS NULL OR o.model_name = '' OR lower(o.model_name) = lower(?))",
                     (brand, m["name"]), city)
    from .ownership import stable as _stable
    _hist: dict = {}
    for r in q("""SELECT p.variant_id, p.city, p.ex_showroom_inr, p.fetched_at FROM prices p JOIN variants v ON v.id = p.variant_id
                  WHERE v.model_id = ? ORDER BY p.fetched_at""", (mid,)):
        _hist.setdefault((r["variant_id"], r["city"]), []).append(r)
    def _clean(seq):                    # glitches dropped, but the chart always ends on the price shown today
        s = _stable(seq)
        return s + [seq[-1]] if s[-1]["ex_showroom_inr"] != seq[-1]["ex_showroom_inr"] else s
    history = sorted((r for seq in _hist.values() for r in _clean(seq)), key=lambda r: r["fetched_at"])
    best_quotes = q("""SELECT qt.on_road_inr, qt.discount_inr, qt.created, d.name AS dealer, v.name AS variant FROM quotes qt
                       JOIN quote_requests r ON r.id = qt.request_id JOIN variants v ON v.id = r.variant_id
                       JOIN dealers d ON d.id = qt.dealer_id WHERE v.model_id = ? AND lower(r.city) = lower(?)
                       ORDER BY qt.on_road_inr LIMIT 5""", (mid, city))
    crash_tests = _crash_tests(m["brand_name"], m["name"])
    return {**m, "logo": _logo_url(brand), "variants": variants, "dealers": dealers,
            "offers": offers, "price_history": history, "recent_dealer_quotes": best_quotes,
            "crash_tests": crash_tests, "gallery": _gallery(m, variants), "videos": _videos(m["id"])}


def _videos(model_id: str) -> list[dict]:
    """YouTube videos for the model (onroad/video_sync.py), official films first; played with YouTube's embed."""
    try:
        return q("SELECT video_id, title, channel, official FROM model_videos WHERE model_id = ? ORDER BY rank LIMIT 8", (model_id,))
    except Exception:
        return []


def _km(a1, o1, a2, o2) -> float:
    p = math.pi / 180
    h = 0.5 - math.cos((a2 - a1) * p) / 2 + math.cos(a1 * p) * math.cos(a2 * p) * (1 - math.cos((o2 - o1) * p)) / 2
    return round(12742 * math.asin(math.sqrt(h)), 1)


@app.get("/api/onroad")
def onroad(variant_id: str, city: str = "Hyderabad", loan: bool = False, ownership: str = "first_vehicle"):
    v = one("""SELECT v.*, m.vehicle_type FROM variants v
               JOIN models m ON m.id = v.model_id WHERE v.id = ?""", (variant_id,))
    if not v:
        raise HTTPException(404, "Unknown variant")
    cte, cp = _pick(city)
    p = one(f"WITH {cte} SELECT * FROM pick WHERE variant_id = ?", (*cp, variant_id))
    if not p:
        raise HTTPException(404, "No published price for this variant yet")
    vt = v.get("vehicle_type") or "car"
    b = onroad_calc.estimate(p["ex_showroom_inr"], city=city, fuel=v["fuel"], engine_cc=_engine_cc(v), battery_kwh=v["battery_kwh"],
                             ownership=ownership, loan=loan, vehicle_type=vt)
    return {**b.to_dict(), "price_city": p["city"], "price_as_of": p["fetched_at"], "price_source": p["source_url"], "vehicle_type": vt}


@app.get("/api/ownership")
def ownership_help(variant_id: str, city: str = "Hyderabad"):
    """Insurance, registration (RTA), accessories and recent changes for one variant in one city."""
    from . import ownership as _own
    v = one("""SELECT v.*, m.vehicle_type, m.brand_slug, m.id AS mid FROM variants v
               JOIN models m ON m.id = v.model_id WHERE v.id = ?""", (variant_id,))
    if not v:
        raise HTTPException(404, "Unknown variant")
    b = onroad(variant_id, city)
    return _own.ownership(v, {"id": v["mid"], "brand_slug": v["brand_slug"], "vehicle_type": v["vehicle_type"]}, city, b)


class WaitingIn(BaseModel):
    model_id: str
    city: str
    weeks: int = Field(ge=0, le=104)
    booked: str | None = None                      # "2026-10", the month they booked


@app.get("/api/waiting")
def waiting_period(model_id: str, city: str = "Hyderabad"):
    """How long delivery is taking right now: dealer quotes (waiting_weeks) and buyer reports from the last 120 days,
    for this city, else the whole state, else all of India. Never a guess: no reports means no number."""
    import statistics
    st = onroad_calc.STATE_OF_CITY.get(city.strip().lower())
    scopes = [("city", city), ("state", st), ("india", None)]
    for scope, val in scopes:
        if scope == "state" and not st:
            continue
        cond = {"city": "lower(x.city) = lower(?)", "state": "1=1", "india": "1=1"}[scope]
        args = (val,) if scope == "city" else ()
        rows = q(f"""SELECT weeks, src, city FROM (
                       SELECT q.waiting_weeks AS weeks, 'dealer' AS src, r.city AS city, q.created AS created FROM quotes q
                         JOIN quote_requests r ON r.id = q.request_id JOIN variants v ON v.id = r.variant_id
                        WHERE v.model_id = ? AND q.waiting_weeks IS NOT NULL
                       UNION ALL
                       SELECT weeks, 'buyer', city, created FROM waiting_reports WHERE model_id = ?) x
                     WHERE x.created > datetime('now', '-120 days') AND {cond}""", (model_id, model_id, *args))
        if scope == "state":
            rows = [r for r in rows if onroad_calc.STATE_OF_CITY.get((r["city"] or "").lower()) == st]
        if rows:
            w = [r["weeks"] for r in rows]
            return {"available": True, "scope": scope, "place": val or "India", "median_weeks": statistics.median(w),
                    "min_weeks": min(w), "max_weeks": max(w), "dealer_quotes": sum(r["src"] == "dealer" for r in rows),
                    "buyer_reports": sum(r["src"] == "buyer" for r in rows)}
    return {"available": False}


@app.post("/api/waiting")
def report_waiting(body: WaitingIn, acc: dict = Depends(account)):
    with closing(db.connect()) as conn, conn:
        conn.execute("""INSERT OR REPLACE INTO waiting_reports (account_id, model_id, city, weeks, booked) VALUES (?, ?, ?, ?, ?)""",
                     (acc["id"], body.model_id, body.city, body.weeks, body.booked))
    return {"ok": True}


@app.get("/api/resale")
def resale_value(variant_id: str, city: str = "Hyderabad", years: int = Query(3, ge=1, le=7)):
    """What this variant is likely worth after `years`, from today's live used-car listings for the model in this city."""
    from . import resale
    return resale.for_variant(variant_id, city, years)


@app.get("/api/updates")
def updates_feed(vehicle_type: str | None = None, model_id: str | None = None, limit: int = Query(40, le=100)):
    """Price revisions, new models and new offers, from OnRoad's own records."""
    from . import ownership as _own
    return _own.updates(vehicle_type=vehicle_type, model_id=model_id, limit=limit)


@app.get("/api/me/activity")
def my_activity(acc: dict = Depends(account), limit: int = Query(20, le=100)):
    """This buyer's recently viewed cars (latest first, one per car) and recent searches."""
    try:
        rows = q("""SELECT kind, ref, city, MAX(created) AS at FROM activity WHERE account_id = ? GROUP BY kind, ref
                    ORDER BY at DESC LIMIT ?""", (acc["id"], limit * 2))
    except Exception:
        rows = []
    views = [r for r in rows if r["kind"] == "view"][:limit]
    names = {m["id"]: m for m in q(f"""SELECT m.id, m.name, b.name AS brand, m.image_url FROM models m JOIN brands b ON b.slug = m.brand_slug
                                       WHERE m.id IN ({','.join('?' * len(views)) or "''"})""", tuple(r["ref"] for r in views))} if views else {}
    return {"viewed": [{**names[r["ref"]], "city": r["city"], "at": r["at"]} for r in views if r["ref"] in names],
            "searches": [{"q": r["ref"], "at": r["at"]} for r in rows if r["kind"] == "search"][:limit]}


@app.get("/api/news")
def news_feed(limit: int = Query(40, le=100), topic: str | None = None, model_id: str | None = None, brand: str | None = None):
    """Latest automotive headlines from Indian publishers' RSS feeds, linked to the source (onroad/news.py)."""
    from . import news as _news
    return _news.latest(limit=limit, topic=topic, model_id=model_id, brand=brand)


@app.get("/api/onroad/quick")
def onroad_quick(ex_showroom: int = Query(gt=20_000, lt=200_000_000), city: str = "Hyderabad", state: str | None = None,
                 fuel: str = "Petrol", engine_cc: int | None = None, motor_kw: float | None = None, loan: bool = False,
                 ownership: str = "first_vehicle", variant_id: str | None = None, vehicle_type: str = "car"):
    """Calculator for any price (the buyer types the ex-showroom price, e.g. from a dealer quote).
    With variant_id, missing engine size / battery come from that variant (as on the model page)."""
    if ownership not in ("first_vehicle", "second_vehicle", "company"):
        raise HTTPException(400, "Unknown ownership type")
    v = one("""SELECT v.*, m.vehicle_type FROM variants v
               JOIN models m ON m.id = v.model_id WHERE v.id = ?""", (variant_id,)) if variant_id else None
    if v and engine_cc is None and (v.get("fuel") or "").lower() != "electric":
        engine_cc = _engine_cc(v)
    vt = v.get("vehicle_type") if v and v.get("vehicle_type") else vehicle_type
    return onroad_calc.estimate(ex_showroom, city=city, state=state, fuel=fuel, engine_cc=engine_cc, motor_kw=motor_kw,
                                loan=loan, ownership=ownership, vehicle_type=vt).to_dict()


# Cities buyers can pick (lat/lng for "use my location"). State comes from onroad_calc.STATE_OF_CITY.
CITIES = {
    "Hyderabad": (17.385, 78.487), "Secunderabad": (17.44, 78.498), "Warangal": (17.968, 79.594), "Karimnagar": (18.439, 79.129),
    "Nizamabad": (18.672, 78.094), "Khammam": (17.247, 80.151), "Bengaluru": (12.972, 77.594), "Mysuru": (12.296, 76.639),
    "Chennai": (13.083, 80.271), "Coimbatore": (11.017, 76.956), "Madurai": (9.925, 78.12), "Mumbai": (19.076, 72.878),
    "Pune": (18.52, 73.857), "Nagpur": (21.146, 79.088), "Delhi": (28.614, 77.209), "Gurugram": (28.459, 77.027),
    "Noida": (28.535, 77.391), "Lucknow": (26.847, 80.947), "Kolkata": (22.573, 88.364), "Ahmedabad": (23.023, 72.571),
    "Surat": (21.17, 72.831), "Kochi": (9.931, 76.267), "Thiruvananthapuram": (8.524, 76.937), "Vijayawada": (16.506, 80.648),
    "Visakhapatnam": (17.687, 83.218), "Jaipur": (26.912, 75.787), "Chandigarh": (30.733, 76.779), "Bhopal": (23.26, 77.413),
    "Indore": (22.72, 75.858), "Patna": (25.594, 85.138), "Bhubaneswar": (20.296, 85.825), "Guwahati": (26.144, 91.736),
    "Panaji": (15.491, 73.828), "Dehradun": (30.317, 78.032), "Ranchi": (23.344, 85.31), "Raipur": (21.251, 81.63),
    "Shimla": (31.105, 77.173), "Ludhiana": (30.901, 75.857), "Srinagar": (34.084, 74.797), "Puducherry": (11.942, 79.808),
    "Port Blair": (11.623, 92.726), "Itanagar": (27.084, 93.605), "Daman": (20.397, 72.832), "Leh": (34.152, 77.577), "Kavaratti": (10.566, 72.642), "Shillong": (25.578, 91.893), "Imphal": (24.817, 93.937), "Aizawl": (23.727, 92.718), "Kohima": (25.674, 94.11), "Gangtok": (27.339, 88.607), "Agartala": (23.831, 91.286),
}


FEATURE_SHOTS = {
    "alloy_wheels": r"^(?:alloy )?wheels?$|alloy wheel", "digital_cluster": r"instrument cluster|digital cluster",
    "tft_display": r"instrument cluster|tft|console", "touchscreen": r"infotainment|touch ?screen",
    "android_auto_carplay": r"infotainment system main menu|apple carplay|android auto", "led_headlamps": r"head ?(?:light|lamp)",
    "auto_headlamps": r"head ?(?:light|lamp)", "led_drl": r"\bdrl|daytime running|head ?(?:light|lamp)",
    "led_lamps_2w": r"head ?(?:light|lamp)|tail ?(?:light|lamp)", "fog_lamps": r"fog ?lamp", "airbags_6": r"air ?bags?",
    "airbags_2": r"air ?bags?", "sunroof": r"sun ?roof", "panoramic_sunroof": r"panoramic|sun ?roof",
    "push_button_start": r"start[- ]stop|engine start|push button", "auto_climate": r"climate control|ac controls?|dashboard controls",
    "rear_ac_vents": r"rear (?:ac )?vents?", "rear_armrest": r"rear armrest|front armrest", "wireless_charger": r"wireless charg",
    "electric_parking_brake": r"parking brake|\bepb\b", "rear_camera": r"rear camera|parking camera", "camera_360": r"360",
    "ventilated_seats": r"ventilated|seats? (?:aerial|controls)", "powered_driver_seat": r"seat (?:adjust|controls)",
    "roof_rails": r"roof rails?", "rain_sensing_wipers": r"wiper", "front_disc": r"front (?:disc|brake)", "rear_disc_brakes": r"rear (?:disc|brake)",
}


# Specs makers often publish once per model or per engine instead of per variant. A variant missing one takes it from a
# sibling: model-level ones from any variant of the same model, engine-level ones only from a variant with the same
# fuel, gearbox and engine size. The maker's own source page travels with it, and "shared" marks it as such.
_MODEL_LEVEL = {"Boot space": r"boot|luggage|cargo", "Ground clearance": r"ground clearance", "Length": r"^length|overall length",
                "Width": r"^width|overall width", "Height": r"^height|overall height", "Wheelbase": r"wheelbase",
                "Fuel tank": r"fuel tank|tank capacity", "Seating capacity": r"seating"}
_ENGINE_LEVEL = {"Mileage": r"mileage|fuel efficiency|arai", "Max power": r"max(imum)?[ _]?power|^power|peak power",
                 "Max torque": r"torque", "Displacement": r"displacement|engine capacity|cubic capacity", "Range": r"range"}


def _shared_specs(v: dict, specs: list[dict]) -> list[dict]:
    try:
        text = lambda r: f"{r.get('key') or ''} {r.get('label') or ''}"
        have = lambda rx, rows: any(re.search(rx, text(r), re.I) for r in rows)
        sib = q("""SELECT s.variant_id, s.grp, s.key, s.label, s.value, s.source_url, s.fetched_at, v.fuel, v.transmission, v.engine_cc
                   FROM specs s JOIN variants v ON v.id = s.variant_id
                   WHERE v.model_id = ? AND v.id != ? AND v.active = 1""", (v["model_id"], v["id"]))
        out = []
        for groups, same_engine in ((_MODEL_LEVEL, False), (_ENGINE_LEVEL, True)):
            for name, rx in groups.items():
                if have(rx, specs):
                    continue
                pool = [r for r in sib if re.search(rx, text(r), re.I) and (not same_engine or (
                    r["fuel"] == v["fuel"] and r["transmission"] == v["transmission"] and r["engine_cc"] == v["engine_cc"]))]
                if not pool:
                    continue
                vals = [r["value"] for r in pool]
                best = max(set(vals), key=vals.count)                 # the value most sibling variants publish
                r = next(r for r in pool if r["value"] == best)
                out.append({"grp": r["grp"], "key": r["key"], "label": r["label"], "value": best, "source_url": r["source_url"],
                            "fetched_at": r["fetched_at"], "shared": True})
        return out
    except Exception:
        return []


@app.get("/api/variant-specs")
def variant_specs(variant_id: str):
    """Published specs + standard equipment for one variant (empty lists when the brand's spec sheet isn't read yet)."""
    specs = q("SELECT grp, key, label, value, source_url, fetched_at FROM specs WHERE variant_id = ? ORDER BY grp, label", (variant_id,))
    feats = q("SELECT key, label, source_url FROM features WHERE variant_id = ? ORDER BY key", (variant_id,))
    v = one("SELECT v.*, m.url AS model_url, m.brand_slug FROM variants v JOIN models m ON m.id = v.model_id WHERE v.id = ?", (variant_id,))
    if not v:
        raise HTTPException(404, "Unknown variant")
    try:
        photos = {r["key"]: r for r in q("SELECT key, image_url, source_url FROM feature_images WHERE model_id = ?", (v["model_id"],))}
    except Exception:
        photos = {}
    # gallery shots labelled with what they show ("Instrument cluster", "Wheel", "Sunroof") stand in where the maker
    # gave no dedicated feature photo; only for equipment this variant actually has
    try:
        have = {f["key"] for f in feats}
        gallery = q("SELECT url, label, source_url FROM model_gallery WHERE model_id = ?", (v["model_id"],))
        for key, rx in FEATURE_SHOTS.items():
            if key in have and key not in photos:
                hit = next((g for g in gallery if re.search(rx, g["label"] or "", re.I)), None)
                if hit:
                    photos[key] = {"key": key, "image_url": hit["url"], "source_url": hit["source_url"]}
    except Exception:
        pass
    specs = specs + _shared_specs(v, specs)
    return {"variant_id": variant_id, "specs": specs, "features": feats, "model_url": v["model_url"], "photos": photos,
            "basics": {k: v[k] for k in ("fuel", "transmission", "engine_cc", "battery_kwh", "seats")}}


@app.get("/api/loan-rates")
def loan_rates(vehicle_type: str = "car"):
    """Car or two-wheeler loan rate ranges as each bank publishes them (onroad/loan_rates.py, refreshed with the data)."""
    try:
        return q("""SELECT bank, product, ev_only, min_pct, max_pct, source_url, fetched_at, coalesce(vehicle_type, 'car') AS vehicle_type
                    FROM loan_rates WHERE coalesce(vehicle_type, 'car') = ? ORDER BY min_pct""",
                 ("bike" if vehicle_type in ("bike", "two_wheeler") else "car",))
    except Exception:
        return []


@app.get("/api/model-features")
def model_features(model_id: str):
    """Every equipment item listed on ANY variant of this model (manufacturer data), how many variants have it,
    and the model's own photo of it where we have one. Drives the per-model feature guide."""
    total = one("SELECT COUNT(*) AS n FROM variants WHERE model_id = ? AND active = 1", (model_id,))["n"]
    rows = q("""SELECT f.key, MIN(f.label) AS label, COUNT(DISTINCT f.variant_id) AS variants
                FROM features f JOIN variants v ON v.id = f.variant_id
                WHERE v.model_id = ? AND v.active = 1 GROUP BY f.key ORDER BY variants DESC""", (model_id,))
    try:
        photos = {r["key"]: r["image_url"] for r in q("SELECT key, image_url FROM feature_images WHERE model_id = ?", (model_id,))}
    except Exception:
        photos = {}
    for r in rows:
        r["photo"] = photos.get(r["key"])
    return {"total_variants": total, "features": rows}


@app.get("/api/feature-photos")
def feature_photos():
    """One manufacturer photo per equipment key (for the feature guide), with the brand it came from."""
    try:
        return q("""SELECT f.key, f.image_url, f.source_url, b.name AS brand FROM feature_images f
                    JOIN models m ON m.id = f.model_id JOIN brands b ON b.slug = m.brand_slug GROUP BY f.key""")
    except Exception:
        return []


import os as _os_img
IMG_CACHE = (_os_img.environ.get("IMG_CACHE") and __import__("pathlib").Path(_os_img.environ["IMG_CACHE"])) or db.ROOT / "data" / "img_cache"


def _img_path(u: str, w: int):
    import hashlib
    return IMG_CACHE / f"{hashlib.sha1(f'{u}|{w}'.encode()).hexdigest()}.webp"


import threading as _threading
_IMG_LOCK = _threading.Lock()


def _render_images(u: str, widths) -> None:
    """Download one manufacturer image once and write every missing width as WebP (atomic writes, small memory)."""
    import io
    from PIL import Image
    import httpx as _httpx
    todo = [w for w in widths if not _img_path(u, w).exists()]
    if not todo:
        return
    IMG_CACHE.mkdir(parents=True, exist_ok=True)
    import gc
    # download OUTSIDE the lock with a short timeout: a maker site that stalls used to hold the lock for 30 s and every
    # other uncached image queued behind it (whole screens of blank photos)
    r = _httpx.get(u, headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/129 Safari/537.36 OnRoadBot/0.1"},
                   timeout=_httpx.Timeout(8.0, connect=4.0), follow_redirects=True)
    r.raise_for_status()
    with _IMG_LOCK:                                       # one decode at a time: big PNGs need ~100 MB each
        if not [w for w in todo if not _img_path(u, w).exists()]:
            return                                        # another request rendered it while we waited
        if len(r.content) > 15_000_000:
            raise ValueError("image too large")
        with Image.open(io.BytesIO(r.content)) as src:
            if src.width * src.height > 40_000_000:
                raise ValueError("image too large")
            src.draft("RGB", (max(todo), max(todo)))      # JPEGs decode straight at a smaller size
            src.load()
            mode = "RGBA" if src.mode in ("P", "LA", "RGBA") or "transparency" in src.info else "RGB"
            # shrink first (one copy at the largest width needed), then convert the small image
            big = max(todo)
            base = src.resize((big, round(src.height * big / src.width)), Image.LANCZOS) if src.width > big else src.copy()
        del r
        base = base if base.mode == mode else base.convert(mode)
        for w in sorted(todo, reverse=True):
            im = base if base.width <= w else base.resize((w, round(base.height * w / base.width)), Image.LANCZOS)
            f = _img_path(u, w)
            tmp = f.with_suffix(".tmp")
            im.save(tmp, "WEBP", quality=84, method=4)
            tmp.replace(f)                                # a half-written file is never served
        del base
        gc.collect()


def _img_file(u: str, w: int):
    """Downscaled WebP of a known manufacturer image, cached on disk."""
    f = _img_path(u, w)
    if not f.exists():
        _render_images(u, [w])
    return f


@app.get("/models/{brand}/{name}")
def model_cutout(brand: str, name: str):
    """Model cut-outs kept with the data (data/model_images/<brand>/<file>), the same paths the website serves."""
    from fastapi.responses import FileResponse
    if not re.fullmatch(r"[a-z0-9_-]+", brand) or not re.fullmatch(r"[A-Za-z0-9_.-]+\.(?:png|jpe?g|webp)", name):
        raise HTTPException(404, "Unknown image")
    f = db.ROOT / "data" / "model_images" / brand / name
    if not f.is_file():
        raise HTTPException(404, "Unknown image")
    return FileResponse(f, headers={"Cache-Control": "public, max-age=604800"})


_CUTOUTS: dict = {}
_IMG_FAILED: dict[str, float] = {}       # url -> time until which we don't retry fetching it ourselves


@app.get("/api/img")
def img(u: str, w: int = Query(default=640, ge=64, le=1600)):
    """Serves a manufacturer image we already store (models / feature photos), downscaled to WebP and cached on disk.
    Avoids huge originals (1-2 MB PNGs) and hotlink / referrer blocks. Only URLs present in our DB are allowed."""
    from fastapi.responses import Response
    # snap to the sizes _warm_images pre-renders: an odd width (720) was a cache miss costing a 3-6 s fetch from the maker
    w = 480 if w <= 480 else 800 if w <= 800 else 1200
    known = (one("SELECT 1 AS x FROM models WHERE image_url = ?", (u,)) or one("SELECT 1 AS x FROM variants WHERE image_url = ?", (u,))
             or one("SELECT 1 AS x FROM feature_images WHERE image_url = ?", (u,)))
    if not known:
        try:                                      # model photo galleries (gallery_sync)
            known = one("SELECT 1 AS x FROM model_gallery WHERE url = ?", (u,))
        except Exception:
            known = None
    if not known:
        raise HTTPException(404, "Unknown image")
    if u.startswith("/models/"):                     # a local cut-out: downscale it like any other image
        local = db.ROOT / "data" / "model_images" / u[len("/models/"):]
        if not local.is_file():
            raise HTTPException(404, "Unknown image")
        import io
        from PIL import Image
        key = (u, w, local.stat().st_mtime)
        data = _CUTOUTS.get(key)
        if data is None:                             # encode once per size, then serve from memory
            im = Image.open(local); im.thumbnail((w, w * 2))
            buf = io.BytesIO(); im.save(buf, "WEBP", quality=82, method=4)
            data = buf.getvalue()
            if len(_CUTOUTS) > 400:
                _CUTOUTS.clear()
            _CUTOUTS[key] = data
        return Response(data, media_type="image/webp", headers={"Cache-Control": "public, max-age=604800, immutable"})
    # the maker's server refused or stalled for us: send the phone to the original (makers serve Indian phones fine).
    # Failures are remembered for 10 minutes so the next request redirects at once instead of waiting again.
    from fastapi.responses import RedirectResponse
    if _IMG_FAILED.get(u, 0) > time.time():
        return RedirectResponse(u, status_code=307, headers={"Cache-Control": "public, max-age=600"})
    try:
        f = _img_file(u, w)
    except Exception as e:
        logging.getLogger("onroad.img").warning("image fetch failed (%s), redirecting: %s", type(e).__name__, u[:120])
        _IMG_FAILED[u] = time.time() + 600
        return RedirectResponse(u, status_code=307, headers={"Cache-Control": "public, max-age=600"})
    return Response(f.read_bytes(), media_type="image/webp", headers={"Cache-Control": "public, max-age=604800"})


def _warm_images() -> None:
    """Pre-render every model / variant / feature photo at the sizes the site and app use, so visitors get the cached
    copy (~0.3 s) instead of a 3-6 s fetch from the manufacturer. Deliberately gentle for a small server: one image at a
    time, each downloaded once for all its sizes, with a pause between images, starting after the server is up."""
    import threading, time as _t
    def run():
        _t.sleep(45)
        jobs: dict[str, set[int]] = {}
        for r in q("SELECT DISTINCT image_url FROM models WHERE active = 1 AND image_url LIKE 'http%'"):
            jobs.setdefault(r["image_url"], set()).update((480, 800, 1200))
        for r in q("""SELECT DISTINCT v.image_url FROM variants v JOIN models m ON m.id = v.model_id
                      WHERE v.active = 1 AND m.active = 1 AND v.image_url LIKE 'http%'"""):
            jobs.setdefault(r["image_url"], set()).update((800, 1200))
        for r in q("SELECT DISTINCT image_url FROM feature_images WHERE image_url LIKE 'http%'"):
            jobs.setdefault(r["image_url"], set()).update((800, 1200))
        done = 0
        for u, widths in jobs.items():
            try:
                if any(not _img_path(u, w).exists() for w in widths):
                    _render_images(u, widths)
                    done += 1
                    _t.sleep(0.5)
            except Exception:
                pass                                       # unreachable image: the endpoint retries on demand
        logging.getLogger("onroad.img").info("image cache warmed: %d new images (%d known)", done, len(jobs))
    threading.Thread(target=run, name="onroad-img-warm", daemon=True).start()


if os.getenv("WARM_IMAGES", "1") == "1":
    _warm_images()


@app.get("/api/recommendations")
def recommendations(city: str = "Hyderabad", vehicle_type: str = "car", usage: str = "mixed", budget: int | None = None,
                    fuel: str | None = None, transmission: str | None = None, seats: int = 0, monthly_km: int = 1000,
                    home_charging: bool = False, priorities: str = "value,safety", limit: int = 6, body: str | None = None,
                    brands: str | None = None, budget_min: int | None = None):
    """Profile-based picks (onroad/recommender.py): every priced variant scored on the buyer's own on-road budget,
    seats, fuel / gearbox, usage, mileage, official crash ratings, equipment and sales rank. Best variant per model."""
    from .recommender import Profile, recommend
    usage = {"commute": "city", "family": "mixed", "performance": "highway"}.get(usage, usage)
    pr = [x.strip() for x in priorities.split(",") if x.strip()]
    if usage == "highway" and "performance" not in pr:
        pr.append("performance")
    prof = Profile(vehicle_type="bike" if vehicle_type in ("bike", "two_wheeler") else "car", city=city, budget=budget, usage=usage,
                   monthly_km=monthly_km, seats=seats, fuel=fuel if fuel and fuel != "any" else None,
                   transmission=transmission if transmission and transmission != "any" else None,
                   home_charging=home_charging, priorities=pr or ["value"], body_types=(body or "").split(","),
                   brands=(brands or "").split(","), budget_min=budget_min)
    out = []
    for r in recommend(prof, max(1, min(limit, 24))):
        brand_slug, slug = r["model_id"].split("/", 1)
        m = one("SELECT body_type FROM models WHERE id = ?", (r["model_id"],)) or {}
        out.append({"id": r["model_id"], "name": r["model"], "slug": slug, "brand_slug": brand_slug, "brand": r["brand"],
                    "body_type": m.get("body_type"), "image_url": r["image_url"], "logo": _logo_url(brand_slug),
                    "from_inr": r["onroad_inr"], "to_inr": r["onroad_inr"], "fuels": r["fuel"], "variants": 1,
                    "match_score": r["score"], "reasons": r["reasons"], "warnings": r.get("warnings", []), "variant": __import__("onroad.names", fromlist=["pretty"]).pretty(r["brand"], r["model"], r["variant"]), "variant_id": r["variant_id"],
                    "transmission": r["transmission"], "crash_stars": r["crash_stars"], "efficiency": r["efficiency"],
                    "pool": r["pool"]})
    return out


class DealerReviewIn(BaseModel):
    dealer_id: str
    rating: int = Field(ge=1, le=5)
    price_honesty: int | None = Field(default=None, ge=1, le=5)      # quoted price matched the final bill
    no_forced_addons: bool | None = None                              # no pressure for accessories / insurance / handling
    delivery_on_time: bool | None = None
    visit: str = Field(default="purchase", pattern="^(purchase|enquiry|service)$")
    text: str = Field(default="", max_length=1200)


@app.post("/api/dealer-reviews")
def add_dealer_review(body: DealerReviewIn, acc: dict = Depends(account)):
    """One review per buyer per showroom (editing replaces it). Free, first-party data; no rating is ever invented."""
    if not one("SELECT 1 AS x FROM dealers WHERE id = ?", (body.dealer_id,)):
        raise HTTPException(404, "Unknown showroom")
    with closing(db.connect()) as conn, conn:
        conn.execute("""INSERT OR REPLACE INTO dealer_reviews (dealer_id, account_id, rating, price_honesty, no_forced_addons,
                        delivery_on_time, visit, text) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                     (body.dealer_id, acc["id"], body.rating, body.price_honesty, body.no_forced_addons,
                      body.delivery_on_time, body.visit, body.text.strip()))
    return {"ok": True}


@app.get("/api/dealer-reviews")
def dealer_reviews(dealer_id: str):
    """OnRoad buyers' reviews of a showroom (+ live Google reviews when GOOGLE_PLACES_KEY is set)."""
    from . import places
    own = q("""SELECT r.rating, r.price_honesty, r.no_forced_addons, r.delivery_on_time, r.visit, r.text, r.created, a.name
               FROM dealer_reviews r JOIN accounts a ON a.id = r.account_id WHERE r.dealer_id = ? ORDER BY r.created DESC LIMIT 50""", (dealer_id,))
    for r in own:
        r["name"] = (r["name"] or "Buyer").split()[0]                  # first name only
    return {"onroad": own, "google": places.reviews(dealer_id) if places.key() else None}


@app.get("/api/cities")
def cities():
    states = onroad_calc.rules().get("states") or {}
    have = {r["city"].lower(): r["n"] for r in q("SELECT city, COUNT(DISTINCT variant_id) AS n FROM prices GROUP BY city")}
    out = []
    for name, (lat, lng) in CITIES.items():
        st = onroad_calc.STATE_OF_CITY.get(name.lower(), "TS")
        sr = states.get(st) or {}
        out.append({"name": name, "state": st, "state_name": sr.get("name", st), "tax_rules": sr.get("coverage", "not_found"),
                    "city_prices": have.get(name.lower(), 0), "lat": lat, "lng": lng})
    return out


@app.get("/api/states")
def states():
    r = onroad_calc.rules()
    return [{"code": k, "name": v.get("name", k), "coverage": v.get("coverage")} for k, v in sorted((r.get("states") or {}).items(),
            key=lambda kv: kv[1].get("name", kv[0]))]


# names buyers still search for, now sold as their successor (the maker renamed or replaced the model)
SUCCESSORS = {"xuv700": ("mahindra/xuv-7xo", "XUV700"), "xuv300": ("mahindra/xuv-3xo", "XUV300"),
              "xuv400ev": ("mahindra/xuv400", "XUV400 EV")}


_SEARCH_ROWS: dict[str, tuple[float, list[dict]]] = {}


def _search_rows(city: str) -> list[dict]:
    import time as _time
    hit = _SEARCH_ROWS.get(city)
    if hit and hit[0] > _time.time():
        return hit[1]
    # plain arguments: called directly, not through FastAPI
    got = explore(city=city)
    rows = got if isinstance(got, list) else got["models"]
    if len(_SEARCH_ROWS) >= 4:                             # a few cities at most; the server has 512 MB
        _SEARCH_ROWS.clear()
    _SEARCH_ROWS[city] = (_time.time() + 600, rows)
    return rows


@app.get("/api/search")
def search(text: str = Query(default="", alias="q"), city: str = "Hyderabad"):
    flat = re.sub(r"[^a-z0-9]", "", (text or "").lower())
    if len(flat) < 2:
        return []
    from . import search_match
    keep = ("id", "name", "brand_slug", "brand", "body_type", "image_url", "from_inr")
    # explore() already has names, fuels, prices and sales ranks; kept in memory so typing doesn't re-read the database
    rows = [{k: r[k] for k in keep} for r in search_match.search(text[:80], _search_rows(city))]
    for old, (mid, label) in SUCCESSORS.items():
        if flat and (old.startswith(flat) or flat.startswith(old)) and len(flat) >= 4 and not any(r["id"] == mid for r in rows):
            hit = q("""SELECT m.id, m.name, m.brand_slug, b.name AS brand, m.body_type, m.image_url,
                              (SELECT MIN(p.ex_showroom_inr) FROM variants v JOIN prices p ON p.variant_id = v.id WHERE v.model_id = m.id AND v.active = 1) AS from_inr
                       FROM models m JOIN brands b ON b.slug = m.brand_slug WHERE m.id = ? AND m.active = 1""", (mid,))
            for h in hit:
                h["note"] = f"Successor to the {label}"
            rows = hit + rows
    return rows



# Price bands as Indian buyers think about them (ex-showroom, starting price of the model)
PRICE_BANDS = [
    {"id": "budget", "label": "Under ₹6 lakh", "hint": "Entry range", "min": 0, "max": 600_000},
    {"id": "middle", "label": "₹6–12 lakh", "hint": "Mid range", "min": 600_000, "max": 1_200_000},
    {"id": "upper-middle", "label": "₹12–20 lakh", "hint": "Upper range", "min": 1_200_000, "max": 2_000_000},
    {"id": "premium", "label": "₹20–40 lakh", "hint": "Premium", "min": 2_000_000, "max": 4_000_000},
    {"id": "luxury", "label": "₹40 lakh – 1 crore", "hint": "Luxury", "min": 4_000_000, "max": 10_000_000},
    {"id": "ultra", "label": "Ultra luxury", "hint": "Above ₹1 crore", "min": 10_000_000, "max": None},
]


def _band(price):
    if not price:
        return None
    return next((b["id"] for b in PRICE_BANDS if price >= b["min"] and (b["max"] is None or price < b["max"])), None)


def _popularity() -> dict:
    """Six-month sales by (brand, model) from data/research/popularity.json (manufacturer/SIAM/FADA figures)."""
    f = db.ROOT / "data" / "research" / "popularity.json"
    if not f.exists():
        return {}
    import json as _json
    data = _json.loads(f.read_text(encoding="utf-8"))
    norm = lambda t: re.sub(r"[^a-z0-9]", "", (t or "").lower())
    return {(norm(m["brand"]), norm(m["model"])): m for m in data.get("models", [])}


def _pop_for(pop: dict, brand: str, name: str, raw: str = ""):
    """Exact (brand, model) match, else a family / prefix match ('Pulsar' ranks the Pulsar range, 'Innova Hycross' ~
    'Innova (Hycross + Crysta)'). An electric offshoot never inherits a petrol family's rank ('Activa e:' != 'Activa')."""
    if (brand, name) in pop:
        return pop[(brand, name)]
    electric = re.search(r"\be:|\bev\b|\.ev\b|electric|\be-", (raw or "").lower())
    for (b, m), row in pop.items():
        if b == brand and len(min(m, name, key=len)) >= 4 and (name.startswith(m) or m.startswith(name)):
            if electric and not re.search(r"ev|electric|iqube|chetak|rizta|vida", m):
                continue
            return row
    return None


@app.get("/api/bands")
def bands():
    return PRICE_BANDS

@app.get("/api/explore")
def explore(city: str = "Hyderabad", body: str | None = None, fuel: str | None = None, max_inr: int | None = None,
            min_inr: int | None = None, brand: str | None = None, band: str | None = None, sort: str = "popular",
            vehicle_type: str | None = None):
    cte, cp = _pick(city)
    # a model's vehicle type is its brand's (models.vehicle_type can lag behind when ingest adds new models)
    vt_cond = "AND coalesce(b.vehicle_type, 'car') = ?" if vehicle_type else ""
    vt_params = (vehicle_type,) if vehicle_type else ()
    rows = q(f"""WITH {cte} SELECT m.id, m.name, m.slug, m.brand_slug, b.name AS brand, b.segment, m.body_type, m.image_url,
                       m.vehicle_type,
                       MIN(p.ex_showroom_inr) AS from_inr, MAX(p.ex_showroom_inr) AS to_inr,
                       GROUP_CONCAT(DISTINCT v.fuel) AS fuels, GROUP_CONCAT(DISTINCT v.transmission) AS transmissions, COUNT(DISTINCT v.id) AS variants,
                       (SELECT COUNT(*) FROM offers o WHERE o.brand_slug = m.brand_slug AND o.active = 1
                          AND (o.model_name IS NULL OR lower(o.model_name) = lower(m.name))) AS offers
                FROM models m JOIN brands b ON b.slug = m.brand_slug
                LEFT JOIN variants v ON v.model_id = m.id AND v.active = 1
                LEFT JOIN pick p ON p.variant_id = v.id
                WHERE m.active = 1 {vt_cond} GROUP BY m.id""", (*cp, *vt_params))
    pop = _popularity()
    norm = lambda t: re.sub(r"[^a-z0-9]", "", (t or "").lower())
    for r in rows:
        p = _pop_for(pop, norm(r["brand"]), norm(r["name"]), r["name"])
        r["six_month_units"] = p["six_month_units"] if p else None
        r["sales_rank"] = p["rank"] if p else None
    # A published sales rank covers a model family ("Splendor" = Splendor+, Splendor+ Xtec, ...). Show it once, on the
    # family's base model (cheapest, then shortest name), not on every version; decided before filtering so it never moves.
    holders: dict[tuple, dict] = {}
    for r in rows:
        if r["sales_rank"] is not None:
            k = (r["brand_slug"], r["sales_rank"])
            score = lambda x: (x["from_inr"] is None, x["from_inr"] or 0, len(x["name"]))
            if k not in holders or score(r) < score(holders[k]):
                holders[k] = r
    for r in rows:
        if r["sales_rank"] is not None and holders[(r["brand_slug"], r["sales_rank"])] is not r:
            r["sales_rank"] = r["six_month_units"] = None
    out = []
    for r in rows:
        r["band"] = _band(r["from_inr"])
        if band and r["band"] != band:
            continue
        if body and (r["body_type"] or "").lower() != body.lower():
            continue
        if fuel and fuel.lower() not in (r["fuels"] or "").lower():
            continue
        if brand and r["brand_slug"] != brand:
            continue
        if max_inr and (r["from_inr"] or 10**12) > max_inr:
            continue
        if min_inr and (r["to_inr"] or 0) < min_inr:
            continue
        r["logo"] = _logo_url(r['brand_slug'])
        out.append(r)
    keys = {"price": lambda r: (r["from_inr"] is None, r["from_inr"] or 0),
            "offers": lambda r: (-(r["offers"] or 0),),
            "popular": lambda r: (r["sales_rank"] is None, r["sales_rank"] or 0, r["from_inr"] or 0)}
    out.sort(key=keys.get(sort, keys["popular"]))
    return out


@app.get("/api/compare")
def compare(ids: str, city: str = "Hyderabad"):
    out = []
    for vid in ids.split(",")[:4]:
        v = one("""SELECT v.*, m.name AS model, m.image_url, b.name AS brand, m.brand_slug FROM variants v JOIN models m ON m.id = v.model_id
                   JOIN brands b ON b.slug = m.brand_slug WHERE v.id = ?""", (vid,))
        if v:
            try:
                v["onroad"] = onroad(vid, city)
            except HTTPException:
                v["onroad"] = None
            out.append(v)
    return out


# ── Buyers: saved cars, quote requests ──────────────────────────────────────────────────────────────────
class SaveIn(BaseModel):
    variant_id: str
    city: str = "Hyderabad"
    target_inr: int | None = None


@app.get("/api/me/saved")
def saved(acc: dict = Depends(account)):
    rows = q("""SELECT s.*, v.name AS variant, m.name AS model, m.id AS model_id, b.name AS brand, m.image_url FROM saved_cars s
                JOIN variants v ON v.id = s.variant_id JOIN models m ON m.id = v.model_id JOIN brands b ON b.slug = m.brand_slug
                WHERE s.account_id = ?""", (acc["id"],))
    for r in rows:
        hist = q("SELECT ex_showroom_inr, fetched_at FROM prices WHERE variant_id = ? ORDER BY fetched_at", (r["variant_id"],))
        r["history"] = hist
        r["current_inr"] = hist[-1]["ex_showroom_inr"] if hist else None
        r["change_inr"] = (hist[-1]["ex_showroom_inr"] - hist[-2]["ex_showroom_inr"]) if len(hist) > 1 else 0
    return rows


@app.post("/api/me/saved")
def save(body: SaveIn, acc: dict = Depends(account)):
    with closing(db.connect()) as conn, conn:
        conn.execute("INSERT OR REPLACE INTO saved_cars (account_id, variant_id, city, target_inr) VALUES (?, ?, ?, ?)",
                     (acc["id"], body.variant_id, body.city, body.target_inr))
    return {"ok": True}


@app.delete("/api/me/saved")
def unsave(variant_id: str, city: str = "Hyderabad", acc: dict = Depends(account)):
    with closing(db.connect()) as conn, conn:
        conn.execute("DELETE FROM saved_cars WHERE account_id = ? AND variant_id = ? AND city = ?", (acc["id"], variant_id, city))
    return {"ok": True}


class QuoteRequestIn(BaseModel):
    variant_id: str
    city: str = "Hyderabad"
    pincode: str | None = Field(default=None, max_length=6)
    colour: str | None = Field(default=None, max_length=60)
    finance: bool = False
    exchange: bool = False
    purchase_by: str | None = Field(default=None, max_length=30)
    note: str | None = Field(default=None, max_length=500)
    consent: bool = False             # buyer agrees that nearby dealers of this brand see the request


@app.post("/api/quotes/request")
def request_quotes(body: QuoteRequestIn, acc: dict = Depends(role("buyer", "admin"))):
    from . import phone_otp
    if phone_otp.mode() == "required" and not acc.get("phone_verified"):
        raise HTTPException(428, "Verify your mobile number first, so showrooms know the request is real.")
    if not body.consent:
        raise HTTPException(400, "Please agree to share your request with nearby dealers.")
    if not one("SELECT 1 AS x FROM variants WHERE id = ?", (body.variant_id,)):
        raise HTTPException(404, "Unknown variant")
    with closing(db.connect()) as conn, conn:
        rid = conn.execute("""INSERT INTO quote_requests (account_id, variant_id, city, pincode, colour, finance, exchange, purchase_by, note)
                              VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                           (acc["id"], body.variant_id, body.city, body.pincode, body.colour, int(body.finance), int(body.exchange),
                            body.purchase_by, body.note)).lastrowid
    brand_slug = body.variant_id.split("/")[0]
    n = one("SELECT COUNT(*) AS n FROM dealers WHERE brand_slug = ? AND lower(city) = lower(?) AND active = 1", (brand_slug, body.city))["n"]
    claimed = one("SELECT COUNT(*) AS n FROM dealers WHERE brand_slug = ? AND lower(city) = lower(?) AND claimed_by IS NOT NULL",
                  (brand_slug, body.city))["n"]
    return {"id": rid, "dealers_in_city": n, "dealers_on_onroad": claimed}


@app.get("/api/me/quotes")
def my_quotes(acc: dict = Depends(account)):
    reqs = q("""SELECT r.*, v.name AS variant, m.name AS model, b.name AS brand FROM quote_requests r JOIN variants v ON v.id = r.variant_id
                JOIN models m ON m.id = v.model_id JOIN brands b ON b.slug = m.brand_slug WHERE r.account_id = ? ORDER BY r.created DESC""",
             (acc["id"],))
    for r in reqs:
        r["quotes"] = q("""SELECT qt.*, d.name AS dealer, d.address, d.phone, d.lat, d.lng FROM quotes qt JOIN dealers d ON d.id = qt.dealer_id
                           WHERE qt.request_id = ? ORDER BY qt.on_road_inr""", (r["id"],))
        cte, cp = _pick(r["city"])
        p = one(f"WITH {cte} SELECT ex_showroom_inr FROM pick WHERE variant_id = ?", (*cp, r["variant_id"]))
        r["fair_onroad_inr"] = onroad_calc.estimate(p["ex_showroom_inr"], city=r["city"]).total_inr if p else None
    return reqs


# ── Dealers ─────────────────────────────────────────────────────────────────────────────────────────────
class ClaimIn(BaseModel):
    dealer_id: str
    designation: str = Field(max_length=80)


@app.post("/api/dealer/claim")
def claim(body: ClaimIn, acc: dict = Depends(role("dealer"))):
    d = one("SELECT * FROM dealers WHERE id = ?", (body.dealer_id,))
    if not d:
        raise HTTPException(404, "Unknown dealership")
    if d["claimed_by"]:
        raise HTTPException(400, "This dealership is already managed on OnRoad.")
    with closing(db.connect()) as conn, conn:
        conn.execute("INSERT INTO outreach (dealer_id, channel, recipient, subject, body, status) VALUES (?, 'claim', ?, ?, ?, 'claim_pending')",
                     (d["id"], acc["email"], f"Claim: {d['name']}", f"{acc['name']} ({body.designation}) requests access to {d['name']}"))
    return {"ok": True, "note": "We verify every claim with the dealership's published phone or email before granting access."}


def _my_dealers(acc: dict) -> list[dict]:
    return q("SELECT * FROM dealers WHERE claimed_by = ?", (acc["id"],))


@app.get("/api/dealer/requests")
def dealer_requests(acc: dict = Depends(role("dealer"))):
    mine = _my_dealers(acc)
    out = []
    for d in mine:
        for r in q("""SELECT r.id, r.variant_id, r.city, r.pincode, r.colour, r.finance, r.exchange, r.purchase_by, r.note, r.created,
                             v.name AS variant, m.name AS model,
                             (SELECT COUNT(*) FROM quotes qt WHERE qt.request_id = r.id AND qt.dealer_id = ?) AS answered
                      FROM quote_requests r JOIN variants v ON v.id = r.variant_id JOIN models m ON m.id = v.model_id
                      WHERE m.brand_slug = ? AND lower(r.city) = lower(?) AND r.status = 'open' ORDER BY r.created DESC""",
                   (d["id"], d["brand_slug"], d["city"])):
            out.append({**r, "dealer_id": d["id"], "dealer": d["name"]})   # buyer identity stays private until they accept
    return out


class QuoteIn(BaseModel):
    request_id: int
    dealer_id: str
    ex_showroom_inr: int = Field(gt=0)
    road_tax_inr: int = Field(ge=0)
    registration_inr: int = Field(ge=0)
    insurance_inr: int = Field(ge=0)
    accessories_inr: int = Field(default=0, ge=0)
    other_inr: int = Field(default=0, ge=0)
    discount_inr: int = Field(default=0, ge=0)
    waiting_weeks: int | None = Field(default=None, ge=0, le=104)
    valid_until: str | None = None
    note: str | None = Field(default=None, max_length=500)


class PushTokenIn(BaseModel):
    token: str = Field(min_length=20, max_length=4096)
    platform: str = "android"


@app.post("/api/me/push-token")
def push_token(body: PushTokenIn, request: Request):
    """A phone's FCM token. Signed in: tied to the account (price drops on saved cars, dealer quotes)."""
    uid = _uid(request.cookies.get(COOKIE))
    with closing(db.connect()) as conn, conn:
        conn.execute("""INSERT INTO push_tokens (token, account_id, platform, last_seen) VALUES (?, ?, ?, datetime('now'))
                        ON CONFLICT(token) DO UPDATE SET account_id = COALESCE(excluded.account_id, push_tokens.account_id),
                        platform = excluded.platform, last_seen = excluded.last_seen""", (body.token, uid, body.platform[:20]))
    return {"ok": True}


@app.post("/api/dealer/quotes")
def submit_quote(body: QuoteIn, acc: dict = Depends(role("dealer"))):
    if body.dealer_id not in {d["id"] for d in _my_dealers(acc)}:
        raise HTTPException(403, "You can quote only for your own dealership.")
    total = (body.ex_showroom_inr + body.road_tax_inr + body.registration_inr + body.insurance_inr + body.accessories_inr
             + body.other_inr - body.discount_inr)
    with closing(db.connect()) as conn, conn:
        conn.execute("""INSERT INTO quotes (request_id, dealer_id, ex_showroom_inr, road_tax_inr, registration_inr, insurance_inr,
                            accessories_inr, other_inr, discount_inr, on_road_inr, waiting_weeks, valid_until, note)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                     (body.request_id, body.dealer_id, body.ex_showroom_inr, body.road_tax_inr, body.registration_inr, body.insurance_inr,
                      body.accessories_inr, body.other_inr, body.discount_inr, total, body.waiting_weeks, body.valid_until, body.note))
    try:
        from . import push
        dn = one("SELECT name FROM dealers WHERE id = ?", (body.dealer_id,))
        push.quote_received(body.request_id, (dn or {}).get("name") or "A dealer", total)
    except Exception:
        pass
    return {"ok": True, "on_road_inr": total}


class DealerOfferIn(BaseModel):
    dealer_id: str
    model_name: str | None = None
    title: str = Field(max_length=120)
    amount_inr: int | None = Field(default=None, ge=0)
    details: str = Field(default="", max_length=600)
    valid_until: str | None = None


@app.post("/api/dealer/offers")
def dealer_offer(body: DealerOfferIn, acc: dict = Depends(role("dealer"))):
    d = next((d for d in _my_dealers(acc) if d["id"] == body.dealer_id), None)
    if not d:
        raise HTTPException(403, "You can post offers only for your own dealership.")
    with closing(db.connect()) as conn, conn:
        conn.execute("""INSERT INTO offers (brand_slug, model_name, title, amount_inr, details, valid_until, city, source, source_url, fetched_at, dealer_id)
                        VALUES (?, ?, ?, ?, ?, ?, ?, 'dealer', NULL, datetime('now'), ?)""",
                     (d["brand_slug"], body.model_name, body.title, body.amount_inr, body.details, body.valid_until, d["city"], d["id"]))
    return {"ok": True}


@app.get("/api/dealers/near")
def dealers_near(lat: float, lng: float, brand: str | None = None, vehicle_type: str | None = None, limit: int = Query(30, le=100)):
    """Nearest official showrooms to the user's location (any brand, or one brand), with distance in km."""
    cond, params = ["d.active = 1", "d.lat IS NOT NULL", "d.lng IS NOT NULL",
                    "d.lat BETWEEN ? AND ?", "d.lng BETWEEN ? AND ?"], [lat - 3, lat + 3, lng - 3, lng + 3]
    if brand:
        cond.append("d.brand_slug = ?"); params.append(brand)
    if vehicle_type:
        cond.append("b.vehicle_type = ?"); params.append(vehicle_type)
    rows = q(f"""SELECT d.id, d.brand_slug, b.name AS brand_name, d.name, d.address, d.city, d.state, d.pincode, d.phone, d.lat, d.lng, d.kind,
                        (SELECT round(avg(r.rating), 1) FROM dealer_reviews r WHERE r.dealer_id = d.id) AS rating,
                        (SELECT count(*) FROM dealer_reviews r WHERE r.dealer_id = d.id) AS rating_count
                 FROM dealers d JOIN brands b ON b.slug = d.brand_slug WHERE {' AND '.join(cond)}""", tuple(params))
    for r in rows:
        r["distance_km"] = round(_km(lat, lng, r["lat"], r["lng"]), 1)
    rows.sort(key=lambda r: r["distance_km"])
    rows = rows[:limit * 2]
    _google(rows)
    rows = [r for r in rows if r.get("closed") != "CLOSED_PERMANENTLY"][:limit]     # never send buyers to a shut showroom
    return rows


@app.get("/api/accessory-shops")
def accessory_shops(lat: float, lng: float, vehicle_type: str = "car"):
    """Accessory shops near the buyer (Google Places, refreshed weekly per area)."""
    from . import places
    return places.accessory_shops(lat, lng, vehicle_type)


@app.get("/api/dealers/search")
def dealer_search(brand: str, city: str | None = None, text: str = ""):
    text_pattern = f"%{(text or '').strip().lower()}%"
    city_norm = (city or "").strip().lower()
    
    if city_norm and city_norm != "all":
        st_city = onroad_calc.STATE_OF_CITY.get(city_norm)
        # metro aliases only within the same state (Gurugram is Haryana: Delhi / Noida showrooms register in other states)
        aliases = [a for a in METRO_CLUSTERS.get(city_norm, [city_norm])
                   if onroad_calc.STATE_OF_CITY.get(a, st_city) == st_city] or [city_norm]
        placeholders = ",".join("?" for _ in aliases)
        rows = q(f"""SELECT id, name, address, city, pincode, phone, lat, lng, claimed_by IS NOT NULL AS on_onroad FROM dealers
                    WHERE brand_slug = ? AND lower(city) IN ({placeholders})
                    AND (lower(name || ' ' || address || ' ' || city) LIKE ?) ORDER BY name LIMIT 50""",
                 (brand, *aliases, text_pattern))
        if rows:
            return rows
            
    # Search brand dealerships by text matching name, address, or city across all locations
    return q("""SELECT id, name, address, city, pincode, phone, lat, lng, claimed_by IS NOT NULL AS on_onroad FROM dealers
                WHERE brand_slug = ? AND (lower(name || ' ' || address || ' ' || city) LIKE ?)
                ORDER BY name LIMIT 50""",
             (brand, text_pattern))


def _link_offer_models(rows: list[dict]) -> None:
    """Offers name cars loosely ("New City", "The new Taigun", or only in the title). Link each to the model's own page
    and photo: same brand, name equal after dropping "new"/"the", else the longest model name found in the title."""
    unmatched = [r for r in rows if not r.get("model_image")]
    if not unmatched:
        return
    nm = lambda t: re.sub(r"[^a-z0-9]", "", re.sub(r"\b(the|new|all)\b", "", (t or "").lower()))
    cat: dict[str, list[dict]] = {}
    for m in q("SELECT id, brand_slug, name, image_url FROM models WHERE active = 1 AND image_url IS NOT NULL AND image_url != ''"):
        cat.setdefault(m["brand_slug"], []).append(m)
    for r in unmatched:
        models = cat.get(r["brand_slug"], [])
        key = nm(r.get("model_name"))
        hit = next((m for m in models if key and nm(m["name"]) == key), None)
        if not hit:
            text = nm((r.get("model_name") or "") + " " + (r.get("title") or ""))
            found = [m for m in models if len(nm(m["name"])) >= 3 and nm(m["name"]) in text]
            hit = max(found, key=lambda m: len(nm(m["name"])), default=None)
        if hit:
            r["model_image"], r["model_id"] = hit["image_url"], hit["id"]
            r["model_name"] = r.get("model_name") or hit["name"]


@app.get("/api/offers")
def offers(city: str = "Hyderabad", brand: str | None = None, model: str | None = None, limit: int = 50):
    """Live automotive offers: festive promotions, launch benefits, exchange bonuses, dealer discounts."""
    where_clauses = [LIVE]
    params: list = [city]
    if brand:
        where_clauses.append("o.brand_slug = ?")
        params.append(brand)
    if model:
        where_clauses.append("(o.model_name IS NULL OR o.model_name = '' OR lower(o.model_name) = lower(?))")
        params.append(model)
        
    where = " AND ".join(where_clauses)
    rows = q(f"""SELECT o.*, b.name AS brand_name, m.image_url AS model_image, m.id AS model_id
                 FROM offers o
                 JOIN brands b ON b.slug = o.brand_slug
                 LEFT JOIN models m ON m.brand_slug = o.brand_slug AND lower(m.name) = lower(o.model_name)
                 WHERE {where}
                 GROUP BY o.brand_slug, ifnull(o.model_name, ''), o.title, ifnull(o.amount_inr, 0)
                 ORDER BY o.amount_inr IS NULL, o.amount_inr DESC LIMIT ?""", (*params, limit))
                 
    # If city has few specific offers and not filtering by specific model, include national/brand offers
    if len(rows) < 8 and not model:
        extra_params: list = []
        brand_cond = ""
        if brand:
            brand_cond = "AND o.brand_slug = ?"
            extra_params.append(brand)
        extra_params.append(limit - len(rows))
        
        national_rows = q(f"""SELECT o.*, b.name AS brand_name, m.image_url AS model_image, m.id AS model_id
                              FROM offers o
                              JOIN brands b ON b.slug = o.brand_slug
                              LEFT JOIN models m ON m.brand_slug = o.brand_slug AND lower(m.name) = lower(o.model_name)
                              WHERE o.active = 1 AND (o.valid_until IS NULL OR o.valid_until >= date('now', 'localtime'))
                              AND (o.city IS NULL OR o.city = '' OR o.city = 'National')
                              {brand_cond}
                              GROUP BY o.brand_slug, ifnull(o.model_name, ''), o.title, ifnull(o.amount_inr, 0)
                              ORDER BY o.amount_inr IS NULL, o.amount_inr DESC LIMIT ?""",
                          tuple(extra_params))
        seen_ids = {r["id"] for r in rows}
        for nr in national_rows:
            if nr["id"] not in seen_ids:
                rows.append(nr)

    _link_offer_models(rows)
    today = __import__("datetime").date.today()
    for r in rows:
        r["days_left"] = ((__import__("datetime").date.fromisoformat(r["valid_until"]) - today).days
                          if r.get("valid_until") else None)
        title_lower = (r.get("title") or "").lower() + " " + (r.get("details") or "").lower()
        if "festive" in title_lower or "diwali" in title_lower or "navratri" in title_lower:
            r["category"] = "Festive Special"
        elif "launch" in title_lower or "introductory" in title_lower or "opening" in title_lower or "pioneer" in title_lower:
            r["category"] = "Opening Offer"
        elif "exchange" in title_lower or "upgrade" in title_lower:
            r["category"] = "Exchange Bonus"
        elif "interest" in title_lower or "roi" in title_lower or "finance" in title_lower:
            r["category"] = "Low EMI / Finance"
        elif "corporate" in title_lower:
            r["category"] = "Corporate Benefit"
        else:
            r["category"] = "Manufacturer Discount"
            
    return rows


@app.get("/api/campaigns")
def campaigns(city: str = "Hyderabad"):
    """Banner slides built only from live manufacturer offers (each with its source page and validity)."""
    rows = q(f"""SELECT o.*, b.name AS brand_name FROM offers o JOIN brands b ON b.slug = o.brand_slug
                 WHERE {LIVE} AND o.source = 'brand_site' AND o.amount_inr IS NOT NULL ORDER BY o.amount_inr DESC LIMIT 40""", (city,))
    out, seen = [], set()
    for r in rows:
        if r["brand_slug"] in seen:
            continue
        seen.add(r["brand_slug"])
        out.append({"id": f"offer-{r['id']}", "tag": "MANUFACTURER OFFER",
                    "title": f"{r['brand_name']} {r['model_name'] or 'all models'}: {r['title']}",
                    "highlight": f"{'Up to ' if 'up to' in (r['title'] or '').lower() else ''}₹{r['amount_inr']:,}",
                    "description": (r.get("conditions") or r.get("details") or "")[:220], "valid_until": r.get("valid_until"),
                    "cta_text": "See this offer", "cta_link": f"/cars?brand={r['brand_slug']}", "source_url": r.get("source_url"),
                    "disclaimer": f"From {r['brand_name']}'s official website" + (f", valid until {r['valid_until']}" if r.get("valid_until") else "")
                                  + ". Final benefits are confirmed by the dealer at booking."})
        if len(out) == 4:
            break
    return out

@app.get("/api/opinions")
def get_opinions(model_id: str | None = None, vehicle_type: str | None = None, limit: int = 12):
    """
    Verified Customer Opinions and Real-World Owner Intelligence.
    Authentic mileage benchmarks, annual maintenance costs, and owner satisfaction.
    """
    where_clauses = []
    params = []
    if model_id:
        where_clauses.append("model_id = ?")
        params.append(model_id)
    if vehicle_type:
        where_clauses.append("vehicle_type = ?")
        params.append(vehicle_type)
    where = ("WHERE " + " AND ".join(where_clauses)) if where_clauses else ""
    return q(f"SELECT * FROM opinions {where} ORDER BY rating DESC, created_at DESC LIMIT ?", (*params, limit))


class OpinionIn(BaseModel):
    model_id: str
    model_name: str
    vehicle_type: str = "car"
    author_name: str
    city: str
    rating: float = 5.0
    ownership_period: str
    real_mileage: str
    annual_service_cost: str
    pros: str
    cons: str
    verdict: str


@app.post("/api/opinions")
def create_opinion(op: OpinionIn, acc: dict = Depends(account)):
    """Submit a real-world owner review and mileage report."""
    with closing(db.connect()) as conn, conn:
        conn.execute("""
            INSERT INTO opinions (model_id, model_name, vehicle_type, author_name, city, rating,
                                  ownership_period, real_mileage, annual_service_cost, pros, cons, verdict, verified_buyer)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0)
        """, (op.model_id, op.model_name, op.vehicle_type, op.author_name, op.city, op.rating,
              op.ownership_period, op.real_mileage, op.annual_service_cost, op.pros, op.cons, op.verdict))
    return {"ok": True, "message": "Thank you! Your owner review has been published."}



# ── Admin ───────────────────────────────────────────────────────────────────────────────────────────────
@app.get("/api/admin/claims")
def claims(acc: dict = Depends(role("admin"))):
    return q("SELECT * FROM outreach WHERE status = 'claim_pending' ORDER BY created")


@app.post("/api/admin/claims/{claim_id}/approve")
def approve_claim(claim_id: int, acc: dict = Depends(role("admin"))):
    c = one("SELECT * FROM outreach WHERE id = ? AND status = 'claim_pending'", (claim_id,))
    if not c:
        raise HTTPException(404, "No such claim")
    dealer_acc = one("SELECT id FROM accounts WHERE email = ?", (c["recipient"],))
    with closing(db.connect()) as conn, conn:
        conn.execute("UPDATE dealers SET claimed_by = ? WHERE id = ?", (dealer_acc["id"], c["dealer_id"]))
        conn.execute("UPDATE outreach SET status = 'claim_approved', approved_by = ? WHERE id = ?", (acc["id"], claim_id))
    return {"ok": True}


@app.get("/api/admin/outreach")
def outreach(acc: dict = Depends(role("admin"))):
    return q("SELECT * FROM outreach WHERE channel != 'claim' ORDER BY created DESC")


@app.post("/api/admin/outreach/{oid}/approve")
def approve_outreach(oid: int, acc: dict = Depends(role("admin"))):
    with closing(db.connect()) as conn, conn:
        n = conn.execute("UPDATE outreach SET status = 'approved', approved_by = ? WHERE id = ? AND status = 'draft'", (acc["id"], oid)).rowcount
    if not n:
        raise HTTPException(404, "No such draft")
    return {"ok": True, "note": "Approved. Sending happens only from the outreach sender once SMTP is configured."}


@app.get("/api/meta")
def meta():
    r = onroad_calc.rules()
    last = one("SELECT finished FROM refresh_runs ORDER BY id DESC LIMIT 1")
    # data arrives in snapshots built by the scheduled job, which carry each brand's refresh time but not this
    # server's own run log: report whichever is newer
    newest_brand = one("SELECT MAX(last_refresh) AS t FROM brands")
    stamps = [x for x in ((last or {}).get("finished"), (newest_brand or {}).get("t")) if x]
    return {"rules_as_of": r.get("as_of"), "states_with_rules": sorted((r.get("states") or {}).keys()),
            "last_refresh": max(stamps) if stamps else None,
            "counts": one("""SELECT (SELECT COUNT(*) FROM brands) AS brands, (SELECT COUNT(*) FROM models WHERE active = 1) AS models,
                                    (SELECT COUNT(*) FROM variants WHERE active = 1) AS variants,
                                    (SELECT COUNT(*) FROM dealers WHERE active = 1) AS dealers,
                                    (SELECT COUNT(*) FROM offers WHERE active = 1) AS offers""")}


# ── Auto-Fetch & Live Brand Sync ─────────────────────────────────────────────────────────────
class QuickFetchCarIn(BaseModel):
    brand_slug: str
    model_name: str
    body_type: str | None = "SUV"
    fuel: str | None = "Petrol"
    transmission: str | None = "Automatic"
    engine_cc: int | None = None
    battery_kwh: float | None = None
    seats: int | None = 5
    ex_showroom_inr: int
    city: str = "Hyderabad"
    image_url: str | None = None
    source_url: str | None = None


@app.post("/api/sync/brand/{brand_slug}")
def sync_brand(brand_slug: str, city: str = "Hyderabad", acc: dict = Depends(role("admin"))):
    """Fetch all newly released models and updated variants directly from manufacturer adapter."""
    matching = [a for a in ingest.adapters([brand_slug])]
    if not matching:
        raise HTTPException(404, f"No manufacturer adapter found for brand '{brand_slug}'")
    try:
        res = ingest.refresh_brand(matching[0], city=city)
        return {"ok": True, "result": res}
    except Exception as e:
        raise HTTPException(500, f"Error refreshing brand {brand_slug}: {e}")


@app.post("/api/sync/all")
def sync_all(city: str = "Hyderabad", acc: dict = Depends(role("admin"))):
    """Refresh all brand adapters directly to fetch new releases across every brand."""
    try:
        results = ingest.run(None, city=city)
        return {"ok": True, "brands_refreshed": len(results), "summary": results}
    except Exception as e:
        raise HTTPException(500, f"Error during full brand refresh: {e}")


@app.get("/api/sync/status")
def sync_status():
    """Return latest sync logs, timestamp, and brand coverage statistics."""
    last_run = one("SELECT * FROM refresh_runs ORDER BY id DESC LIMIT 1")
    recent_models = q("SELECT id, brand_slug, name, body_type, image_url, first_seen FROM models WHERE active = 1 ORDER BY first_seen DESC LIMIT 10")
    total_models = one("SELECT COUNT(*) AS c FROM models WHERE active = 1")["c"]
    total_variants = one("SELECT COUNT(*) AS c FROM variants WHERE active = 1")["c"]
    return {
        "last_refresh": last_run,
        "total_active_models": total_models,
        "total_active_variants": total_variants,
        "latest_added_models": recent_models
    }


@app.get("/")
def root():
    return {"ok": True}


@app.get("/api/health")
def health():
    """Public liveness only."""
    return {"ok": True}


@app.get("/api/admin/status")
def admin_status(acc: dict = Depends(role("admin"))):
    """Refresh, snapshot and backup status, for admins."""
    out = {"ok": True, "refresh_every_hours": os.getenv("REFRESH_EVERY_HOURS"), "api_secret_from_env": bool(os.getenv("API_SECRET"))}
    try:
        from . import firestore_sync
        out["firestore"] = firestore_sync.status()
    except Exception:
        pass
    try:
        st = {r["k"]: r["v"] for r in q("SELECT k, v FROM app_state")}
        out.update(refresh_step=st.get("refresh_step"), refresh_last_step=st.get("refresh_last_step"),
                   refresh_last_ok=st.get("refresh_last_ok"), snapshot_built_at=st.get("snapshot_built_at"),
                   snapshot_applied_at=st.get("snapshot_applied_at"))
        out["newest_price"] = (one("SELECT MAX(fetched_at) AS t FROM prices") or {}).get("t")
    except Exception:
        pass
    return out


@app.get("/api/app/version")
def app_version():
    """Returns the latest mobile app version, release notes, and download links."""
    return {
        "version_code": 15,
        "version_name": "1.4.1",
        "download_url": "https://onroad-frontend.onrender.com/app",
        "apk_url": "https://onroad-frontend.onrender.com/onroad.apk",
        "notes": "The whole app in 14 languages (pick yours on first launch or in Profile), and updates now install from inside the app.",
        "force_update": False,
    }



# ── Self-refresh when deployed (Render etc.): set REFRESH_EVERY_HOURS, e.g. 6 ────────────────────────────
def _refresh_loop(hours: float) -> None:
    """Keeps prices, offers, dealers and specs current on a small server.

    Work is a queue of small steps (2 brands at a time for the launch city, then a few other cities, then bank rates,
    image fills and showroom ratings), spread evenly over `hours`. The position is stored in the database, so a restart
    resumes where it stopped instead of starting the whole refresh again, and no single step needs much memory."""
    import gc, threading, time as _t
    log = logging.getLogger("onroad.refresh")

    def steps() -> list[tuple[str, object]]:
        from . import ingest
        # the data refresh runs on GitHub Actions (scripts/refresh_job.py) and arrives as a snapshot; the server only
        # keeps the Google ratings, which need the key that lives here. REFRESH_SOURCE=server brings the old loop back.
        if os.getenv("REFRESH_SOURCE", "github") != "server":
            return [("places", None)]
        # module name of the brand adapter (a BikeDekho-wrapped adapter reports the wrapper's module otherwise)
        slugs = sorted(getattr(m, "_a", m).__module__.rsplit(".", 1)[-1] for m in ingest.adapters())
        out: list[tuple[str, object]] = [("brands", slugs[i:i + 2]) for i in range(0, len(slugs), 2)]
        out += [("city", c) for c in CITIES if c != "Hyderabad"]
        out += [("loans", None), ("images", None), ("places", None), ("crash", None), ("sales", None), ("photos", None),
                ("offerlinks", None)]
        return out

    def cursor(set_to: int | None = None) -> int:
        with closing(db.connect()) as conn, conn:
            conn.execute("CREATE TABLE IF NOT EXISTS app_state (k TEXT PRIMARY KEY, v TEXT)")
            if set_to is not None:
                conn.execute("INSERT OR REPLACE INTO app_state VALUES ('refresh_step', ?)", (str(set_to),))
                return set_to
            row = conn.execute("SELECT v FROM app_state WHERE k = 'refresh_step'").fetchone()
            return int(row[0]) if row else 0

    def run():
        from . import fill_images, ingest, loan_rates
        _t.sleep(90)                                          # let the server finish starting
        plan = steps()
        gap = max(60.0, hours * 3600 / max(1, len(plan)))     # one full pass every `hours`
        while True:
            i = cursor() % len(plan)
            kind, arg = plan[i]
            try:
                if kind == "brands":
                    ingest.run(arg, city="Hyderabad")           # prices, offers, dealers, specs for these brands
                elif kind == "city":
                    ingest.run(None, city=arg)                  # city prices and dealers, every brand
                    _clean_pins()
                elif kind == "loans":
                    loan_rates.refresh()
                elif kind == "images":
                    fill_images.run()
                    _warm_images()
                elif kind == "crash":
                    from . import crash_tests_sync
                    crash_tests_sync.sync()                     # new / revised Bharat NCAP ratings
                elif kind == "sales":
                    from . import popularity_sync
                    if _t.time() - popularity_sync.FILE.stat().st_mtime > 86400:   # new monthly figures: check daily
                        popularity_sync.run()
                elif kind == "places":
                    from . import places
                    places.match_and_rate(300)
                elif kind == "offerlinks":                     # offers whose own page is gone are over
                    from . import offer_links
                    offer_links.run()
                elif kind == "photos":                         # weekly: galleries for models short of pictures, drop dead links
                    mark = db.ROOT / "data" / ".photos_checked"
                    if not mark.exists() or _t.time() - mark.stat().st_mtime > 7 * 86400:
                        from . import gallery_sync, image_check
                        gallery_sync.run(); gallery_sync.run_fallback(); image_check.run()
                        mark.touch()
                _cache_reset()
                with closing(db.connect()) as conn, conn:
                    conn.execute("INSERT OR REPLACE INTO app_state VALUES ('refresh_last_ok', ?)",
                                 (_t.strftime('%Y-%m-%dT%H:%M:%SZ', _t.gmtime()),))
            except Exception as e:                            # never kill the API because a site was down
                log.warning("refresh step %s %s failed: %s", kind, arg, e)
            cursor(i + 1)
            try:
                with closing(db.connect()) as conn, conn:
                    conn.execute("INSERT OR REPLACE INTO app_state VALUES ('refresh_last_step', ?)",
                                 (f"{_t.strftime('%Y-%m-%dT%H:%M:%SZ', _t.gmtime())} {kind} {arg if isinstance(arg, str) else ','.join(arg or [])}",))
            except Exception:
                pass
            _PRICE_ORDER.clear()                              # new cities may now have prices
            gc.collect()
            _t.sleep(gap)
    threading.Thread(target=run, name="onroad-refresh", daemon=True).start()


def _keep_awake() -> None:
    """Render's free plan sleeps after 15 idle minutes and the next visitor waits 20-50 s. Pinging our own public URL
    every 10 minutes during Indian waking hours (KEEP_AWAKE_IST, default 7-24) keeps it up then, about 530 of the
    free 750 hours a month, leaving the rest for other services. Overnight it may sleep; the first visit wakes it."""
    url = os.getenv("RENDER_EXTERNAL_URL", "").rstrip("/")
    window = os.getenv("KEEP_AWAKE_IST", "7-24")
    if not url or window == "off":
        return
    start, end = (int(x) for x in window.split("-"))

    def run():
        import time as _t
        import urllib.request
        while True:
            hour = _t.gmtime(_t.time() + 5.5 * 3600).tm_hour
            if start <= hour < end:
                try:
                    urllib.request.urlopen(f"{url}/api/health", timeout=30).close()
                except Exception:
                    pass
            _t.sleep(600)
    _threading.Thread(target=run, name="onroad-awake", daemon=True).start()


_keep_awake()


if os.getenv("FIRESTORE_SYNC", "1") == "1":       # user data mirrored to Firestore (onroad/firestore_sync.py)
    from . import firestore_sync as _fs
    _fs.start()

if os.getenv("REFRESH_EVERY_HOURS"):
    _refresh_loop(float(os.getenv("REFRESH_EVERY_HOURS")))

if os.getenv("NEWS_FETCH", "1") == "1":            # headlines every hour; tiny RSS requests (onroad/news.py)
    from . import news as _news_mod
    _news_mod.start(on_new=_cache_reset)

if os.getenv("SNAPSHOT_PULL", "1") == "1" and os.getenv("REFRESH_SOURCE", "github") != "server":
    from . import snapshot as _snap

    def _after_snapshot():
        _clean_pins()
        _cache_reset()
        _PRICE_ORDER.clear()
    _snap.start(on_applied=_after_snapshot)


def _warm_picks() -> None:
    """Keeps every city's stored prices current in the background (after start and after each refresh), so no buyer's
    request ever pays for rebuilding them. Cities in CITIES order, so the main ones come first."""
    import threading as _th
    def loop():
        time.sleep(20)
        while True:
            for name in list(CITIES):
                try:
                    _pick(name)
                except Exception:
                    pass
                time.sleep(0.2)                        # leave CPU for real requests
            time.sleep(120)
    _th.Thread(target=loop, daemon=True, name="pick-warm").start()


if os.getenv("PICK_WARM", "1") == "1":
    _warm_picks()


def _clean_pins() -> None:
    try:
        from . import dealer_coords
        dealer_coords.clean()
    except Exception as e:  # a bad check must never stop the server
        logging.getLogger("onroad").warning("pin check failed: %s", e)


__import__("threading").Thread(target=_clean_pins, daemon=True, name="pin-check").start()   # on start too

# compress JSON (explore is ~300 KB raw, ~40 KB gzipped): much faster on mobile data
from fastapi.middleware.gzip import GZipMiddleware  # noqa: E402
app.add_middleware(GZipMiddleware, minimum_size=1024)

# outermost: decides cross-site access per request, so cached responses never carry another site's CORS headers
app.add_middleware(
    CORSMiddleware,
    allow_origins=_allowed_origins,
    # only OnRoad's own sites may call with a signed-in buyer's cookie (no wildcard hosts)
    allow_origin_regex=r"^https?://(localhost|127\.0\.0\.1)(:\d+)?$" if os.getenv("DEV_CORS") == "1" else None,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
    allow_headers=["Content-Type", "Authorization"],
)
