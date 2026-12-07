#!/usr/bin/env python3
"""The kit's own engine: the Google Maps scraper's HTTP API and web UI, on this machine only.

    python3 engine/serve.py               # port from SCRAPER_PORT (environment, then .env), default 8080
    python3 engine/serve.py --port 8190

Normally started by `python3 scripts/engine.py start`, or by `docker compose up -d` (the Dockerfile). It speaks the API of the engine the kit used
before (POST/GET/DELETE /api/v1/jobs, /api/v1/jobs/{id}/download, the same job body and "Status"
values), so scripts/scrape.py, the skill and the slash commands work unchanged; jobs also carry Error
and Progress, resume after a restart, and download as CSV or JSON. It listens on
127.0.0.1 (and ::1) only, or on 0.0.0.0 inside the Docker image, where Docker publishes the port on
the host's 127.0.0.1 only. Either way it refuses a foreign Host (DNS rebinding, 421) or Origin (cross-site
posts, 403); with SCRAPER_API_KEY set it also wants that X-API-Key (401). No telemetry: it talks to
Google Maps, for email or socials jobs to the businesses' own websites, and for verify_emails jobs
to Google's public DNS (dns.google), nothing else.
Standard library only.
"""
import argparse, base64, csv, gzip, hashlib, hmac, html, io, json, os, re, secrets, signal, socket, socketserver, sqlite3, sys, threading, time, unicodedata, zlib
import urllib.parse
from datetime import datetime, timedelta, timezone
from http import cookies
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import browser, jobs  # noqa: E402

for _stream in (sys.stdout, sys.stderr):  # ✓ and accented names on a Windows cp1252 console
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

VERSION = "2.5.2"
MARK = f"gmskit-engine/{VERSION}"  # X-Engine header: tells scripts/engine.py this engine from others
REPO = "https://github.com/Mahanaicoach/google-maps-scraper-kit"
# The web UI's update notice: the browser asks GitHub for the kit's latest release once a day (a
# public JSON endpoint, nothing about the user in the request) and shows a line when it is newer
# than this copy. Nothing updates itself: the line says to run scripts/update.sh.
RELEASES = "https://api.github.com/repos/Mahanaicoach/google-maps-scraper-kit/releases/latest"
# The web UI's What and Where boxes offer only these, so nobody searches for a business type or a
# place that does not exist: presets/business-types.json (hand-picked; add a niche there) and
# presets/cities.tsv.gz (GeoNames cities1000, CC BY 4.0: name, region, country code, lat, lon, biggest first).
# What also offers Google Business Profile's category names (4,053, US English) from
# a pinned GitHub commit, cached by the browser for 30 days.
CATEGORIES = ("https://raw.githubusercontent.com/lobstrio/google-business-categories/"
              "4ee1c4788d07c812a32986177c2a51c28957062f/data/google-business-categories.txt")

PRESETS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "presets")


def load_types(folder=None):
    """The What list; [] with one warning when the file is missing or broken, so the API and the scripts
    still work (only the web UI's What box is empty)."""
    try:
        with open(os.path.join(folder or PRESETS, "business-types.json"), encoding="utf-8") as f:
            types = json.load(f)
        if not isinstance(types, list) or not all(isinstance(t, str) for t in types):
            raise ValueError("not a list of names")
        return types
    except (OSError, ValueError) as e:
        print(f"presets/business-types.json unusable ({e.__class__.__name__}): the What box will be empty", file=sys.stderr)
        return []


TYPES = load_types()
TYPES_JS = json.dumps(TYPES).replace("</", "<\\/")  # the What list, inlined in the page script
_cities, _cities_lock = None, threading.Lock()
ENV_KEYS = ("SCRAPER_PORT", "SCRAPER_API_KEY", "SCRAPER_HEADLESS")
MAX_BODY = 1 << 20
LOCAL = r"(localhost|127\.0\.0\.1|\[::1\])"
HOST_OK = re.compile(rf"^{LOCAL}(:\d{{1,5}})?$", re.I)
ORIGIN_OK = re.compile(rf"^https?://{LOCAL}(:\d{{1,5}})?$", re.I)
# Hosting the engine behind a public hostname (Render sets RENDER_EXTERNAL_HOSTNAME on its own):
# that exact host is accepted alongside localhost, so the web UI works over the network.
_PUBLIC_HOST = (os.environ.get("SCRAPER_PUBLIC_HOST", "") or os.environ.get("RENDER_EXTERNAL_HOSTNAME", "")).lower()


def _public_host_ok(host):
    """The public hostname, exact, with an optional port."""
    return bool(_PUBLIC_HOST) and (host or "").lower().split(":")[0] == _PUBLIC_HOST


def _public_origin_ok(origin):
    """http(s)://<public host>, so the served page can post back to its own engine."""
    try:
        u = urllib.parse.urlsplit(origin)
    except ValueError:
        return False
    return bool(_PUBLIC_HOST) and u.scheme in ("http", "https") and (u.hostname or "").lower() == _PUBLIC_HOST
JOB_PATH = re.compile(r"^/api/v1/jobs/([0-9a-f-]{36})(/download)?$")
LEAD_PATH = re.compile(r"^/api/v1/leads/([0-9a-f-]{36})$")
JOB_ID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
_log_lock = threading.Lock()
_REPLIED = object()  # body() answered the request itself (a bad body)

PBKDF2_ITERS = 150_000
SESSION_COOKIE = "gmskit_session"
SESSION_DAYS = 30
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
AVATAR_DATA_RE = re.compile(r"^data:image/(png|jpeg|webp);base64,[A-Za-z0-9+/=]+$")
AVATAR_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{3,8}$")
_auth_lock = threading.Lock()
_login_fails = {}


def hash_password(password):
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, PBKDF2_ITERS)
    return base64.b64encode(salt).decode("ascii"), base64.b64encode(digest).decode("ascii")


def verify_password(password, salt_b64, digest_b64):
    try:
        salt = base64.b64decode(salt_b64.encode("ascii"), validate=True)
        expected = base64.b64decode(digest_b64.encode("ascii"), validate=True)
    except (ValueError, TypeError):
        return False
    got = hashlib.pbkdf2_hmac("sha256", str(password or "").encode("utf-8"), salt, PBKDF2_ITERS)
    return hmac.compare_digest(got, expected)


def hash_token(token):
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def session_csrf(store, token_hash):
    return hmac.new(store.csrf_secret(), token_hash.encode("ascii"), hashlib.sha256).hexdigest()


def validate_email(value):
    email = str(value or "").strip().casefold()
    if not email or len(email) > 254 or not EMAIL_RE.match(email):
        raise ValueError("digite um e-mail válido")
    return email


def validate_name(value):
    name = str(value or "").strip()
    if len(name) < 2 or len(name) > 100:
        raise ValueError("o nome precisa ter entre 2 e 100 caracteres")
    return name


def validate_password(value):
    if not isinstance(value, str) or len(value) < 8 or len(value) > 200:
        raise ValueError("a senha precisa ter pelo menos 8 caracteres")
    return value


def validate_avatar_color(value):
    c = str(value or "").strip()
    if not c:
        return ""
    if not AVATAR_COLOR_RE.match(c):
        raise ValueError("cor de avatar inválida")
    return c


def validate_avatar_photo(value):
    if value is None:
        return None
    photo = str(value).strip()
    if not photo:
        return ""
    if len(photo) > 350_000 or not AVATAR_DATA_RE.match(photo):
        raise ValueError("foto de avatar inválida")
    return photo


def validate_prefs(value):
    if not isinstance(value, dict):
        raise ValueError("preferências inválidas")
    theme = str(value.get("theme", "dark")).strip().lower()
    if theme not in ("dark", "light", "system"):
        raise ValueError("tema inválido")
    out = {"theme": theme}
    if "max_places" in value:
        raw_max = value["max_places"]
        if isinstance(raw_max, bool) or not isinstance(raw_max, int) or not 5 <= raw_max <= 500:
            raise ValueError("máximo de lugares deve ficar entre 5 e 500")
        out["max_places"] = raw_max
    if "depth" in value:
        raw_depth = value["depth"]
        if isinstance(raw_depth, bool) or not isinstance(raw_depth, int) or not 1 <= raw_depth <= 1000:
            raise ValueError("profundidade deve ficar entre 1 e 1000")
        out["depth"] = raw_depth
    return out


def login_locked_seconds(key):
    with _auth_lock:
        cnt, until = _login_fails.get(key, (0, 0.0))
        rem = until - time.monotonic()
        return max(0, int(rem + 0.999)) if rem > 0 else 0


def record_login_fail(key):
    with _auth_lock:
        cnt, until = _login_fails.get(key, (0, 0.0))
        if until and time.monotonic() >= until:
            cnt = 0
        cnt += 1
        if cnt >= 5:
            _login_fails[key] = (0, time.monotonic() + 30.0)
            return 30
        _login_fails[key] = (cnt, 0.0)
        return 0


def clear_login_fail(key):
    with _auth_lock:
        _login_fails.pop(key, None)


def file_name(job, jid):
    """"bakery-in-portland-or-c063a815": the job's search, then the start of its id; the web UI names
    its downloads the same way (fileName in PAGE)."""
    s = unicodedata.normalize("NFKD", (job or {}).get("Name") or "")
    s = "".join(c for c in s if not unicodedata.combining(c)).lower()
    return (re.sub(r"[^a-z0-9]+", "-", s).strip("-")[:60] or "results") + "-" + jid[:8]


FOLD = str.maketrans({"ł": "l", "ø": "o", "đ": "d", "ı": "i", "ß": "ss", "æ": "ae", "œ": "oe", "þ": "th"})


def fold(s):
    """"sao paulo sp br" for "São Paulo, SP, BR": accents dropped (also ł, ø, ı...), lower case, punctuation
    as single spaces."""
    s = "".join(c for c in unicodedata.normalize("NFKD", s.lower().translate(FOLD)) if not unicodedata.combining(c))
    return " ".join(re.sub(r"[\W_]+", " ", s).split())


def cities():
    """Every city as one "folded label<TAB>label<TAB>lat<TAB>lon<TAB>country" line, biggest first. Read on the
    first lookup, then kept (about 35 MB)."""
    global _cities
    with _cities_lock:
        if _cities is None:
            rows = []
            try:
                with gzip.open(os.path.join(PRESETS, "cities.tsv.gz"), "rt", encoding="utf-8") as f:
                    for line in f:
                        name, admin, cc, lat, lon = line.rstrip("\n").split("\t")
                        label = ", ".join([name] + ([admin] if admin and admin != name else []) + [cc])
                        rows.append("\t".join((fold(label), label, lat, lon, cc)))
            except (OSError, EOFError, ValueError, zlib.error) as e:  # missing, truncated, corrupt or odd file: what was read, once
                log(f"presets/cities.tsv.gz unusable after {len(rows)} cities ({e.__class__.__name__})")
            _cities = rows
    return _cities


def find_cities(q, limit=20):
    """The biggest cities whose "name, region, country" starts with q; with no q, the biggest in the US."""
    raw, q, out = q.strip(), fold(q), []
    if raw and not q:  # punctuation only: nothing can start with it
        return out
    for row in cities():  # ponytail: a linear scan, about 30 ms; a prefix index if lookups ever lag
        if row.startswith(q) if q else row.endswith("\tUS"):
            _, label, lat, lon, cc = row.split("\t")
            out.append({"label": label, "lat": lat, "lon": lon, "country": cc})
            if len(out) == limit:
                break
    return out


def log(msg):
    """One line on stderr with a UTC timestamp and its offset. Counts only, never scraped values.
    A log that cannot be written (full disk, closed stderr) is dropped, never raised."""
    with _log_lock:
        try:
            print(f"{jobs.utc_now()} {msg}", file=sys.stderr, flush=True)
        except (OSError, ValueError):
            pass


def env_value(v):
    """A .env value: quotes stripped, a trailing " # comment" dropped unless it sits inside the quotes
    (then docker compose keeps it too). Same rule as scripts/scrape.py."""
    v = v.strip()
    if v[:1] in ("\"", "'") and v[0] in v[1:]:
        return v[1:v.index(v[0], 1)]
    return v.split(" #", 1)[0].strip()


def read_env():
    """SCRAPER_PORT, SCRAPER_API_KEY and SCRAPER_HEADLESS: the environment wins, then the kit's .env (last line wins,
    as in docker compose and scripts/scrape.py)."""
    found = {}
    try:
        with open(os.path.join(browser.KIT, ".env"), encoding="utf-8-sig", errors="replace") as f:
            for line in f:
                k, sep, v = line.strip().removeprefix("export ").partition("=")
                if sep and k.strip() in ENV_KEYS:
                    found[k.strip()] = env_value(v)
    except OSError:
        pass
    return {k: os.environ.get(k, found.get(k, "")) for k in ENV_KEYS}


JOB_PROPS = {
    "name": {"type": "string", "description": "any label"},
    "keywords": {"type": "array", "items": {"type": "string"}, "description": "searches, run one after another"},
    "lang": {"type": "string", "description": "2-letter interface language, e.g. en (category names, hours text)"},
    "country": {"type": "string", "description": "2-letter country Google ranks and formats results for, e.g. us "
                                                 "(default: the country of this machine's IP)"},
    "lat": {"type": "string", "description": "the map's centre, e.g. \"30.2672\"; send lat and lon both, or neither "
                                             "(then Google places the search by the keyword, e.g. \"cafes in Austin TX\")"},
    "lon": {"type": "string", "description": "e.g. \"-97.7431\""},
    "max_time": {"type": "integer", "description": "seconds"},
    "depth": {"type": "integer", "description": "result batches per keyword, about 20 places each (default 1)"},
    "zoom": {"type": "integer", "description": "map zoom 1-21 (default 15)"},
    "email": {"type": "boolean", "description": "visit each website's homepage for emails"},
    "verify_emails": {"type": "boolean", "description": "with email: check each address's domain over DNS (dns.google), "
                                                       "drop domains that do not exist, add email_host"},
    "browser_sites": {"type": "boolean", "description": "optional Playwright retry when HTTP finds no email or social links; adds website_fetch_status"},
    "socials": {"type": "boolean", "description": "visit each website's homepage for Instagram, Facebook, LinkedIn, "
                                                 "TikTok, YouTube and X links"},
    "reviews_max": {"type": "integer", "description": "0-5 reviews per place from its panel, one page load per place (headless supported)"},
    "proxies": {"type": "array", "items": {"type": "string"},
                "description": "http(s)://[user:pass@]host:port or socks5://host:port; one per keyword in turn, "
                               "and the next one when Google refuses a keyword"},
    "radius": {"type": "integer", "description": "accepted, not used"},
    "fast_mode": {"type": "boolean", "description": "accepted, not used"},
}
OPENAPI = {
    "openapi": "3.0.3",
    "info": {"title": "Google Maps Scraper Kit engine", "version": VERSION,
             "description": "Local only. Create a job, poll its Status until ok or failed (Progress says how far "
                            "it is), download the CSV or JSON. A job the engine was stopped in the middle of "
                            f"resumes from its last finished keyword on the next start. Source and docs: {REPO}"},
    "paths": {
        "/api/v1/auth/me": {
            "get": {"summary": "Return the authenticated user and CSRF token; session is HttpOnly and SameSite"}},
        "/api/v1/auth/register": {
            "post": {"summary": "Register an account and issue an HttpOnly SameSite session"}},
        "/api/v1/auth/login": {
            "post": {"summary": "Authenticate and issue an HttpOnly SameSite session"}},
        "/api/v1/auth/logout": {
            "post": {"summary": "Revoke the authenticated session; CSRF required"}},
        "/api/v1/auth/password": {
            "post": {"summary": "Change the authenticated user's password; CSRF required"}},
        "/api/v1/auth/email": {
            "post": {"summary": "Change the authenticated user's email; CSRF required"}},
        "/api/v1/auth/profile": {
            "patch": {"summary": "Update the authenticated user's profile; CSRF required"}},
        "/api/v1/auth/preferences": {
            "patch": {"summary": "Update the authenticated user's preferences; CSRF required"}},
        "/api/v1/auth/account": {
            "delete": {"summary": "Delete the authenticated account; CSRF required"}},
        "/api/v1/leads": {
            "get": {"summary": "List the authenticated user's saved leads; owner isolation enforced"},
            "post": {"summary": "Save leads for the authenticated user; CSRF required"},
            "delete": {"summary": "Delete the authenticated user's saved leads; CSRF required"}},
        "/api/v1/leads/download": {
            "get": {"summary": "Download the authenticated user's saved leads; owner isolation enforced"}},
        "/api/v1/leads/{id}": {
            "delete": {"summary": "Delete one saved lead owned by the authenticated user; CSRF required"}},
        "/api/v1/jobs": {
            "get": {"summary": "List jobs, newest first (null when there are none)"},
            "post": {"summary": "Create a job; returns 201 {\"id\": \"<uuid>\"}, or 422 {\"code\", \"message\"}",
                     "requestBody": {"content": {"application/json": {"schema": {
                         "type": "object", "required": ["name", "keywords", "lang", "max_time"],
                         "properties": JOB_PROPS}}}}}},
        "/api/v1/jobs/{id}": {
            "get": {"summary": "One job: ID, Name, Date, Status (pending, working, ok, failed), Data (proxy "
                               "passwords masked), Error, Progress (keywords_done, keywords_total, places, percent, "
                               "stage: queued, search, reviews, websites or done)"},
            "delete": {"summary": "Delete a job and its results (stops it if it is running)"}},
        "/api/v1/jobs/{id}/download": {"get": {"summary": "The job's CSV, the rows so far while it works; "
                                                          "?format=leads for the 8 lead fields and socials with junk "
                                                          "emails dropped, as scripts/scrape.py writes them; "
                                                          "?format=json for a JSON array of the same rows"}},
        "/api/v1/cities": {"get": {"summary": "Up to 20 cities for the web UI's Where box, each {label, lat, lon, "
                                              "country}: ?q=aus gives the biggest whose \"name, region, country\" "
                                              "starts with it, no q the biggest US cities (GeoNames, CC BY 4.0)"}},
        "/api/openapi.json": {"get": {"summary": "This description as OpenAPI JSON (the page at /api/docs shows it)"}},
    },
}


def docs_page(nonce):
    """/api/docs: OPENAPI as a plain HTML page (no scripts, nothing loaded from elsewhere)."""
    e = html.escape
    out = [f"<!doctype html><html lang=\"pt-BR\"><head><meta charset=\"utf-8\">"
           "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\"><title>Documentação da API · Google Maps Scraper Kit</title>"
           f"<style nonce=\"{nonce}\">:root {{ color-scheme: dark; }} * {{ box-sizing: border-box; }} "
           "body {{ margin: 0 auto; max-width: 960px; padding: 28px 20px 60px; background: radial-gradient(700px 260px at 50% 0%, rgba(64,110,255,.22), transparent 65%), #0E0E0E; "
           "color: #F3F4F6; font: 15px/1.55 'Inter Tight', Inter, system-ui, -apple-system, 'Segoe UI', Roboto, sans-serif; }} "
           "a {{ color: #7EA6FF; text-decoration: none; }} a:hover {{ text-decoration: underline; }} "
           "h1 {{ margin: 0 0 8px; font-size: 1.75rem; font-weight: 600; letter-spacing: -.02em; }} "
           ".ver {{ color: #8C8C8C; font-weight: 500; }} "
           "h2 {{ margin: 28px 0 8px; font-size: 1.05rem; font-weight: 600; display: flex; align-items: center; gap: 8px; }} "
           "p {{ color: #A1A7B3; margin: 6px 0 14px; }} code {{ font-family: ui-monospace, 'SF Mono', Menlo, Consolas, monospace; font-size: .9em; color: #DCE5FF; }} "
           ".card {{ background: #151515; border: 1px solid #262834; border-radius: 14px; padding: 14px 16px; margin-bottom: 14px; }} "
           "table {{ width: 100%; border-collapse: collapse; margin-top: 8px; }} th, td {{ text-align: left; vertical-align: top; "
           "padding: 8px 10px; border-bottom: 1px solid #242632; font-size: .9rem; }} th {{ color: #8C8C8C; font-size: .78rem; text-transform: uppercase; letter-spacing: .06em; }} "
           ".m {{ display: inline-block; padding: 2px 8px; border-radius: 6px; font-size: .75rem; font-weight: 600; background: rgba(47,107,255,.18); color: #9DBBFF; border: 1px solid rgba(47,107,255,.4); }}</style></head><body>",
           f"<h1>{e(OPENAPI['info']['title'])} <span class=\"ver\">v{e(VERSION)}</span></h1>"
           f"<p>{e(OPENAPI['info']['description'])}</p>",
           "<p><a href=\"/\">← Voltar ao Painel</a> · <a href=\"/api/openapi.json\">OpenAPI JSON</a> · "
           "Quando <code>SCRAPER_API_KEY</code> estiver definida, envie no cabeçalho <code>X-API-Key</code>.</p>"]
    for path, ops in OPENAPI["paths"].items():
        for method, op in ops.items():
            out.append(f"<div class=\"card\"><h2><span class=\"m\">{e(method.upper())}</span> <code>{e(path)}</code></h2><p>{e(op['summary'])}</p>")
            schema = op.get("requestBody", {}).get("content", {}).get("application/json", {}).get("schema")
            if schema:
                out.append("<table><tr><th>Campo</th><th>Tipo</th><th>Obrigatório</th><th>Descrição</th></tr>")
                for name, prop in schema["properties"].items():
                    out.append(f"<tr><td><code>{e(name)}</code></td><td>{e(prop['type'])}</td>"
                               f"<td>{'sim' if name in schema['required'] else ''}</td>"
                               f"<td>{e(prop.get('description', ''))}</td></tr>")
                out.append("</table>")
            out.append("</div>")
    out.append("</body></html>")
    return "".join(out)


PAGE = """<!doctype html>
<html lang="pt-BR" data-theme="dark"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Radar de Leads · Google Maps Scraper Kit</title>
<link rel="icon" href="data:image/svg+xml,%3Csvg xmlns=%27http://www.w3.org/2000/svg%27 viewBox=%270 0 24 24%27%3E%3Crect width=%2724%27 height=%2724%27 rx=%278%27 fill=%27%23c9f53b%27/%3E%3Cpath fill=%27%230d0d0d%27 d=%27M12 4a6 6 0 0 0-6 6c0 4.3 6 10 6 10s6-5.7 6-10a6 6 0 0 0-6-6zm0 8a2 2 0 1 1 0-4 2 2 0 0 1 0 4z%27/%3E%3C/svg%3E">
<style nonce="{nonce}">
:root {{
  color-scheme: dark;
  --bg: #0D141B;
  --surface: #151E26;
  --surface-2: #1D2A33;
  --surface-3: #24343D;
  --border: #30414B;
  --border-soft: rgba(242, 240, 233, .10);
  --ink: #F2F0E9;
  --ink-soft: #A8B0B2;
  --ink-muted: #758187;
  --accent: #C9F53B;
  --ok: #88B99A;
  --bad: #E87870;
  --warn: #C9F53B;
  --ring: rgba(201, 245, 59, .55);
  --sans: 'Urbanist', 'Segoe UI', system-ui, sans-serif;
  --mono: ui-monospace, 'SF Mono', Menlo, Consolas, monospace;
}}
* {{ box-sizing: border-box; }}
html, body {{ min-height: 100%; }}
body {{
  margin: 0;
  background:
    linear-gradient(rgba(201, 245, 59, .035) 1px, transparent 1px),
    linear-gradient(90deg, rgba(201, 245, 59, .035) 1px, transparent 1px),
    var(--bg);
  background-size: 44px 44px;
  background-attachment: fixed;
  color: var(--ink);
  font: 400 14.5px/1.5 var(--sans);
  -webkit-font-smoothing: antialiased;
}}

a {{ color: inherit; text-decoration: none; }}
button, input, textarea {{ font: inherit; color: inherit; }}
[hidden] {{ display: none !important; }}
:focus-visible {{ outline: 2px solid var(--ring); outline-offset: 2px; }}

/* App shell */
.shell {{
  min-height: 100dvh;
  display: grid;
  grid-template-columns: 60px minmax(0, 1fr);
}}
.rail {{
  position: sticky;
  top: 0;
  height: 100dvh;
  padding: 16px 10px;
  background: rgba(18, 18, 20, .86);
  backdrop-filter: blur(16px);
  border-right: 1px solid var(--border-soft);
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 10px;
  z-index: 20;
}}
.rail-logo {{
  width: 36px;
  height: 36px;
  border-radius: 10px;
  background: #FFFFFF;
  color: #0E0E0E;
  display: grid;
  place-items: center;
  margin-bottom: 10px;
  box-shadow: 0 6px 20px rgba(255, 255, 255, .12);
}}
.rail-group {{
  display: flex;
  flex-direction: column;
  gap: 8px;
  width: 100%;
  align-items: center;
}}
.rail-bottom {{ margin-top: auto; }}
.rail-btn {{
  width: 38px;
  height: 38px;
  border-radius: 10px;
  background: #17181C;
  border: 1px solid var(--border);
  color: var(--ink-soft);
  display: grid;
  place-items: center;
  cursor: pointer;
  transition: background .15s, color .15s, border-color .15s, box-shadow .15s;
}}
.rail-btn:hover {{ background: var(--surface-3); color: var(--ink); border-color: #3A3D4D; }}
.rail-btn.active {{
  background: var(--accent);
  border-color: transparent;
  color: #1B1712;
  box-shadow: 0 6px 20px rgba(201, 245, 59, .24);
}}

.workspace {{
  min-width: 0;
  display: flex;
  flex-direction: column;
  padding: 16px 28px 36px;
  max-width: 1440px;
  width: 100%;
  margin: 0 auto;
}}

/* Topbar */
.topbar {{
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 12px 18px;
  padding-bottom: 14px;
  border-bottom: 1px solid var(--border-soft);
}}
.crumbs-wrap {{
  display: flex;
  align-items: center;
  gap: 10px;
}}
.brand {{
  display: flex;
  align-items: center;
  gap: 10px;
  font-weight: 700;
  font-size: 21px;
  margin-right: auto;
}}
.icon-chip {{
  width: 32px;
  height: 32px;
  border-radius: 9px;
  background: var(--surface);
  border: 1px solid var(--border);
  color: var(--ink-soft);
  display: grid;
  place-items: center;
  cursor: pointer;
}}
.icon-chip:hover {{ color: var(--ink); border-color: #3B3E4E; }}
.crumbs {{
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 13.5px;
  color: var(--ink-soft);
}}
.crumbs strong {{ color: var(--ink); font-weight: 500; }}
.top-right {{
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}}
.top-search {{
  display: flex;
  align-items: center;
  gap: 8px;
  height: 36px;
  padding: 0 12px;
  border-radius: 10px;
  background: rgba(255, 255, 255, .04);
  border: 1px solid var(--border);
  color: #C9F53B;
  min-width: 210px;
}}
.top-search input {{
  border: 0;
  background: transparent;
  outline: 0;
  width: 100%;
  font-size: 13px;
  color: var(--ink);
}}
.top-search input::placeholder {{ color: #7B88A8; }}

.subbar {{
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 16px 0 18px;
}}
.segmented {{
  display: inline-flex;
  padding: 4px;
  border-radius: 12px;
  background: var(--surface);
  border: 1px solid var(--border);
  gap: 4px;
}}
.seg-btn {{
  display: inline-flex;
  align-items: center;
  gap: 7px;
  padding: 7px 15px;
  border: 0;
  border-radius: 9px;
  background: transparent;
  color: var(--ink-soft);
  font-size: 13.5px;
  font-weight: 500;
  cursor: pointer;
  transition: background .15s, color .15s;
}}
.seg-btn:hover {{ color: var(--ink); }}
.seg-btn.active {{
  background: #FFFFFF;
  color: #0E0E0E;
  font-weight: 600;
}}

.status-pill {{
  display: inline-flex;
  align-items: center;
  gap: 9px;
  padding: 6px 12px;
  border-radius: 999px;
  background: rgba(255, 255, 255, .045);
  border: 1px solid rgba(255, 255, 255, .1);
  font-size: 12.5px;
  color: #DCE4FF;
}}
.status-dot {{
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: var(--accent);
  box-shadow: 0 0 10px var(--accent);
}}
.status-count {{
  padding: 1px 8px;
  border-radius: 999px;
  background: rgba(201, 245, 59, .22);
  border: 1px solid rgba(201, 245, 59, .45);
  color: #C9F53B;
  font-family: var(--mono);
  font-size: 11.5px;
}}

/* Update notice */
.update {{
  margin-bottom: 14px;
  padding: 10px 14px;
  border-radius: 12px;
  background: rgba(201, 245, 59, .08);
  border: 1px solid rgba(201, 245, 59, .35);
  font-size: 13px;
  color: #F3F3F3;
}}
.update a {{ color: #C9F53B; text-decoration: underline; text-underline-offset: 3px; }}
.update code {{ font-family: var(--mono); font-size: 12px; padding: 1px 5px; border-radius: 5px; background: rgba(0, 0, 0, .35); }}

/* Radar 2-column grid */
.radar-grid {{
  display: grid;
  grid-template-columns: minmax(0, 1.05fr) minmax(0, 1fr);
  gap: 20px;
  align-items: start;
  animation: riseIn .36s cubic-bezier(.22, .61, .36, 1) both;
}}
@keyframes riseIn {{
  from {{ opacity: 0; transform: translateY(10px); }}
  to {{ opacity: 1; transform: none; }}
}}

.panel {{
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 16px;
  padding: 20px;
}}
.panel-glow {{
  position: relative;
  background: var(--surface);
  border: 1px solid transparent;
  background-image:
    linear-gradient(var(--surface), var(--surface)),
    linear-gradient(135deg, rgba(201, 245, 59, .70), rgba(190, 124, 67, .55), rgba(201, 245, 59, .24));
  background-origin: border-box;
  background-clip: padding-box, border-box;
  box-shadow: 0 18px 48px rgba(0, 0, 0, .48), 0 0 32px rgba(201, 245, 59, .08);
}}

/* Orb & Hero header */
.radar-hero {{
  display: flex;
  align-items: center;
  gap: 14px;
  margin-bottom: 18px;
}}
.orb {{
  position: relative;
  width: 48px;
  height: 48px;
  border-radius: 50%;
  flex: none;
  background:
    radial-gradient(circle at 34% 28%, rgba(255, 237, 205, .92) 0%, rgba(244, 188, 111, .72) 20%, rgba(201, 245, 59, .88) 48%, rgba(164, 96, 48, .92) 75%, #151E26 100%);
  box-shadow:
    inset -6px -8px 16px rgba(10, 16, 20, .75),
    inset 4px 5px 10px rgba(255, 255, 255, .42),
    0 0 28px rgba(201, 245, 59, .30);
  overflow: hidden;
}}
.orb::after {{
  content: "";
  position: absolute;
  inset: 3px;
  border-radius: 50%;
  background: conic-gradient(from 0deg, transparent 0deg, rgba(164, 198, 255, .36) 90deg, rgba(132, 92, 255, .45) 180deg, transparent 290deg);
  filter: blur(4px);
  animation: orbSpin 7s linear infinite;
}}
@keyframes orbSpin {{ to {{ transform: rotate(360deg); }} }}
.orb-sm {{ width: 34px; height: 34px; }}
.radar-hero h1 {{
  margin: 0;
  font-size: 19px;
  font-weight: 600;
  letter-spacing: -.015em;
}}
.radar-hero p {{
  margin: 2px 0 0;
  font-size: 13px;
  color: var(--ink-soft);
}}

/* Form controls */
form#f {{ display: grid; gap: 14px; }}
.ww {{
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
}}
.pick {{ display: grid; gap: 6px; align-content: start; }}
.field-lbl {{
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 12.5px;
  font-weight: 500;
  color: #D2D6E0;
}}
.box {{ position: relative; }}
.search {{
  display: flex;
  align-items: center;
  gap: 9px;
  min-height: 44px;
  padding: 6px 12px;
  background: var(--surface-2);
  border: 1px solid var(--border);
  border-radius: 11px;
  transition: border-color .15s, box-shadow .15s;
}}
.search:hover {{ border-color: #3A3D4D; }}
.search:focus-within {{
  border-color: var(--accent);
  box-shadow: 0 0 0 3px rgba(201, 245, 59, .2);
}}
.search svg {{ flex: none; color: var(--accent); }}
.search input {{
  flex: 1;
  min-width: 0;
  border: 0;
  outline: 0;
  background: transparent;
  font-size: 13.5px;
  color: var(--ink);
}}
.search input::placeholder {{ color: var(--ink-muted); }}

.opts {{
  position: absolute;
  z-index: 30;
  left: 0;
  right: 0;
  top: calc(100% + 5px);
  max-height: 250px;
  overflow-y: auto;
  margin: 0;
  padding: 5px;
  list-style: none;
  background: #1B1C22;
  border: 1px solid #323544;
  border-radius: 11px;
  box-shadow: 0 16px 36px rgba(0, 0, 0, .55);
}}
.opts li {{
  padding: 8px 10px;
  border-radius: 7px;
  font-size: 13px;
  cursor: pointer;
  color: #E5E7EB;
}}
.opts li:hover, .opts li[aria-selected=true] {{
  background: rgba(201, 245, 59, .2);
  color: #FFFFFF;
}}
.tags {{ display: flex; flex-wrap: wrap; gap: 6px; }}
.tags:empty {{ display: none; }}
.tag {{
  display: inline-flex;
  align-items: center;
  gap: 6px;
  min-height: 30px;
  padding: 4px 11px;
  border-radius: 999px;
  background: rgba(201, 245, 59, .15);
  border: 1px solid rgba(201, 245, 59, .45);
  color: #F3F3F3;
  font-size: 12.5px;
  cursor: pointer;
}}
.tag:hover {{ background: rgba(201, 245, 59, .26); }}
.hint {{ margin: -4px 0 0; font-size: 12.5px; color: var(--ink-soft); }}

/* Collect chips */
.collect {{
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  margin: 0;
  padding: 0;
  border: 0;
}}
.collect legend {{
  width: 100%;
  margin-bottom: 6px;
  font-size: 12.5px;
  font-weight: 500;
  color: #D2D6E0;
}}
.collect-choice {{ display: inline-flex; align-items: center; gap: 6px; }}
.chip {{
  display: inline-flex;
  align-items: center;
  gap: 8px;
  min-height: 38px;
  padding: 6px 13px;
  border-radius: 999px;
  background: var(--surface-2);
  border: 1px solid var(--border);
  font-size: 13px;
  color: #C7CBD6;
  cursor: pointer;
  transition: border-color .15s, background .15s, color .15s;
}}
.chip:hover {{ border-color: #3E4254; color: var(--ink); }}
.chip:has(input:checked) {{
  background: rgba(201, 245, 59, .14);
  border-color: var(--accent);
  color: #FFFFFF;
}}
.chip input {{
  width: 16px;
  height: 16px;
  margin: 0;
  accent-color: var(--accent);
  cursor: pointer;
}}
.info-button {{
  width: 30px;
  height: 30px;
  border-radius: 50%;
  border: 1px solid var(--border);
  background: var(--surface-2);
  color: var(--ink-soft);
  display: grid;
  place-items: center;
  cursor: pointer;
  font-size: 12px;
  font-weight: 600;
}}
.info-button:hover {{ color: var(--ink); border-color: #3E4254; }}
.info-note[popover] {{
  width: min(360px, calc(100vw - 32px));
  padding: 18px;
  border: 1px solid #35384A;
  border-radius: 14px;
  background: #1A1B22;
  color: var(--ink);
  box-shadow: 0 20px 50px rgba(0, 0, 0, .65);
  line-height: 1.55;
}}
.info-note p {{ margin: 8px 0 0; color: #B4B9C7; font-size: 13px; }}

/* Accordions */
details {{ border-top: 1px solid var(--border); }}
details:last-of-type {{ border-bottom: 1px solid var(--border); }}
summary {{
  list-style: none;
  display: flex;
  align-items: center;
  justify-content: space-between;
  min-height: 44px;
  font-size: 13.5px;
  font-weight: 500;
  color: #DDE1EC;
  cursor: pointer;
}}
summary::-webkit-details-marker {{ display: none; }}
.sum-title {{ display: inline-flex; align-items: center; gap: 8px; }}
.sum-title svg {{ color: var(--ink-soft); }}
summary::after {{ content: "+"; font: 400 18px/1 var(--mono); color: var(--ink-soft); }}
details[open] summary::after {{ content: "\\2212"; color: var(--accent); }}
summary:hover {{ color: var(--accent); }}
.body {{
  display: grid;
  gap: 12px;
  grid-template-columns: repeat(auto-fit, minmax(150px, 1fr));
  padding: 4px 0 16px;
}}
.body label {{
  display: grid;
  gap: 5px;
  font-size: 12.5px;
  font-weight: 500;
  color: #C7CBD6;
}}
.body input, .body textarea {{
  width: 100%;
  padding: 9px 11px;
  background: var(--surface-2);
  border: 1px solid var(--border);
  border-radius: 9px;
  color: var(--ink);
  font-size: 13px;
}}
.body input[type=number] {{ font-family: var(--mono); }}
.body textarea {{ min-height: 82px; font-family: var(--mono); font-size: 12.5px; resize: vertical; }}
.body .wide {{ grid-column: 1 / -1; }}
.body .chip {{ border-radius: 10px; display: flex; font-weight: 400; }}
.soft {{ color: var(--ink-soft); font-size: 12px; font-weight: 400; }}
.mono {{ font-family: var(--mono); }}
.btn-compact {{ min-height: 36px; padding: 6px 14px; font-size: 13px; }}
.foot-actions {{ display: flex; flex-wrap: wrap; gap: 10px; align-items: center; }}
.params-title {{ margin-bottom: 6px; }}

.go-row {{
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 12px;
  padding-top: 4px;
}}
.btn-primary {{
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
  min-height: 44px;
  padding: 10px 22px;
  border: 0;
  border-radius: 11px;
  background: var(--accent);
  color: #FFFFFF;
  font-size: 14px;
  font-weight: 600;
  cursor: pointer;
  box-shadow: 0 8px 24px rgba(201, 245, 59, .32);
  transition: filter .15s, transform .12s;
}}
.btn-primary:hover {{ filter: brightness(1.1); }}
.btn-primary:active {{ transform: translateY(1px); }}
.btn-primary:disabled {{ opacity: .6; cursor: progress; }}
.btn-ghost {{
  display: inline-flex;
  align-items: center;
  gap: 6px;
  min-height: 36px;
  padding: 6px 12px;
  border-radius: 9px;
  background: var(--surface-2);
  border: 1px solid var(--border);
  color: #DCE1EE;
  font-size: 12.5px;
  font-weight: 500;
  cursor: pointer;
  transition: border-color .15s, background .15s;
}}
.btn-ghost:hover {{ border-color: #464B5E; background: #22242C; }}
.btn-danger {{ color: var(--bad); border-color: rgba(255, 122, 122, .25); background: rgba(255, 122, 122, .06); }}
.btn-danger:hover {{ border-color: rgba(255, 122, 122, .55); background: rgba(255, 122, 122, .14); }}

#msg {{ margin: 0; font-size: 13px; }}
#msg.ok {{ color: var(--ok); }}
#msg.bad {{ color: var(--bad); }}

.keybox {{
  display: grid;
  gap: 6px;
  padding: 12px;
  border-radius: 11px;
  background: rgba(201, 245, 59, .08);
  border: 1px solid rgba(201, 245, 59, .32);
  font-size: 12.5px;
}}
.keybox input {{
  padding: 8px 11px;
  border-radius: 8px;
  background: var(--surface-2);
  border: 1px solid var(--border);
}}

/* Right column: KPIs & Recent Jobs */
.right-col {{ display: grid; gap: 14px; min-width: 0; }}
.kpis {{
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 10px;
}}
.kpi {{
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 14px;
  padding: 13px 15px;
}}
.kpi span {{ display: block; font-size: 12px; color: var(--ink-soft); }}
.kpi b {{ display: block; margin-top: 4px; font-size: 22px; font-weight: 600; font-variant-numeric: tabular-nums; }}

.jobs-head {{
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  margin-bottom: 12px;
}}
.jobs-head h2 {{ margin: 0; font-size: 16px; font-weight: 600; }}
.job-list {{ display: grid; gap: 10px; }}
.job-card {{
  background: var(--surface-2);
  border: 1px solid var(--border);
  border-radius: 12px;
  padding: 13px 14px;
  display: grid;
  gap: 9px;
  transition: border-color .15s;
}}
.job-card:hover {{ border-color: #3A3F52; }}
.job-top {{
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 12px;
}}
.job-title {{ font-weight: 600; font-size: 14px; word-break: break-word; }}
.job-meta {{
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px 12px;
  font-size: 12px;
  color: var(--ink-soft);
  margin-top: 4px;
}}
.state {{
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-weight: 500;
  color: #D2D6E0;
}}
.state::before {{
  content: "";
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: var(--ink-soft);
}}
.state.ok {{ color: var(--ok); }}
.state.ok::before {{ background: var(--ok); }}
.state.failed {{ color: var(--bad); }}
.state.failed::before {{ background: var(--bad); }}
.state.working {{ color: #C9F53B; }}
.state.working::before {{ background: var(--accent); box-shadow: 0 0 8px var(--accent); }}

.job-actions {{
  display: flex;
  align-items: center;
  gap: 6px;
  flex: none;
}}
.btn-open {{
  display: inline-flex;
  align-items: center;
  gap: 6px;
  min-height: 34px;
  padding: 6px 12px;
  border: 0;
  border-radius: 9px;
  background: var(--accent);
  color: #FFFFFF;
  font-size: 12.5px;
  font-weight: 600;
  cursor: pointer;
}}
.btn-open:hover {{ filter: brightness(1.1); }}
.btn-icon {{
  width: 34px;
  height: 34px;
  padding: 0;
  border-radius: 9px;
  display: grid;
  place-items: center;
}}

progress {{
  width: 100%;
  height: 5px;
  border-radius: 999px;
  overflow: hidden;
  border: 0;
  background: #272935;
  accent-color: var(--accent);
}}
progress::-webkit-progress-bar {{ background: #272935; }}
progress::-webkit-progress-value {{ background: var(--accent); }}
.job-err {{
  font-size: 12px;
  color: var(--bad);
  background: rgba(255, 122, 122, .08);
  border: 1px solid rgba(255, 122, 122, .22);
  padding: 6px 9px;
  border-radius: 8px;
}}

/* Empty Site Tab */
.site-empty {{
  min-height: 420px;
  display: grid;
  place-items: center;
  text-align: center;
  padding: 40px 24px;
  animation: riseIn .3s ease both;
}}
.site-empty-inner {{ max-width: 420px; display: grid; gap: 12px; justify-items: center; }}
.site-icon-box {{
  width: 56px;
  height: 56px;
  border-radius: 16px;
  background: rgba(201, 245, 59, .12);
  border: 1px solid rgba(201, 245, 59, .38);
  color: #C9F53B;
  display: grid;
  place-items: center;
}}
.site-empty h2 {{ margin: 4px 0 0; font-size: 20px; font-weight: 600; }}
.site-empty p {{ margin: 0; font-size: 13.5px; color: var(--ink-soft); }}

/* Job Detail Modal */
.modal-backdrop {{
  position: fixed;
  inset: 0;
  z-index: 50;
  padding: 24px;
  background: rgba(6, 7, 10, .82);
  backdrop-filter: blur(12px);
  overflow-y: auto;
  display: grid;
  place-items: start center;
}}
.modal {{
  width: min(1120px, 100%);
  margin: 12px auto 32px;
  border-radius: 18px;
  padding: 22px 24px;
  background: var(--surface);
  border: 1px solid transparent;
  background-image:
    linear-gradient(var(--surface), var(--surface)),
    linear-gradient(135deg, rgba(201, 245, 59, .78), rgba(190, 124, 67, .60), rgba(201, 245, 59, .26));
  background-origin: border-box;
  background-clip: padding-box, border-box;
  box-shadow: 0 28px 80px rgba(0, 0, 0, .75);
  display: grid;
  gap: 18px;
}}
.modal-head {{
  display: flex;
  flex-wrap: wrap;
  align-items: flex-start;
  justify-content: space-between;
  gap: 14px;
  padding-bottom: 14px;
  border-bottom: 1px solid var(--border);
}}
.modal-title-wrap {{ display: flex; align-items: center; gap: 12px; min-width: 0; }}
.modal-title-wrap h2 {{ margin: 0; font-size: 19px; font-weight: 600; word-break: break-word; }}
.modal-sub {{ display: flex; flex-wrap: wrap; gap: 8px 12px; margin-top: 4px; font-size: 12.5px; color: var(--ink-soft); }}
.modal-actions {{ display: flex; flex-wrap: wrap; gap: 8px; }}

.params-grid {{
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(180px, 1fr));
  gap: 10px;
}}
.param-tile {{
  background: var(--surface-2);
  border: 1px solid var(--border);
  border-radius: 11px;
  padding: 10px 12px;
}}
.param-tile span {{ display: block; font-size: 11.5px; color: var(--ink-soft); }}
.param-tile b {{ display: block; margin-top: 3px; font-size: 13px; font-weight: 500; word-break: break-word; }}
.kw-list {{ display: flex; flex-wrap: wrap; gap: 6px; margin-top: 6px; }}
.kw-chip {{
  padding: 2px 9px;
  border-radius: 999px;
  background: rgba(201, 245, 59, .14);
  border: 1px solid rgba(201, 245, 59, .35);
  font-size: 12px;
  color: #F3F3F3;
}}

.results-bar {{
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}}
.results-bar h3 {{ margin: 0; font-size: 15px; font-weight: 600; }}
.filter-box {{
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: min(320px, 100%);
  padding: 7px 12px;
  border-radius: 10px;
  background: var(--surface-2);
  border: 1px solid var(--border);
}}
.filter-box input {{
  border: 0;
  outline: 0;
  background: transparent;
  width: 100%;
  font-size: 13px;
}}
.table-wrap {{
  overflow-x: auto;
  border: 1px solid var(--border);
  border-radius: 12px;
  background: #121317;
}}
table.res-table {{
  width: 100%;
  border-collapse: collapse;
  font-size: 13px;
}}
table.res-table th {{
  text-align: left;
  padding: 10px 12px;
  color: var(--ink-soft);
  font-size: 11.5px;
  font-weight: 600;
  border-bottom: 1px solid var(--border);
  background: #16171C;
  white-space: nowrap;
}}
table.res-table td {{
  padding: 10px 12px;
  border-bottom: 1px solid #1E2028;
  vertical-align: middle;
}}
table.res-table tr:last-child td {{ border-bottom: 0; }}
.res-row {{ transition: background .12s; }}
.res-row:hover {{ background: rgba(201, 245, 59, .07); }}
.res-sub {{ font-size: 11.5px; color: var(--ink-soft); margin-top: 2px; }}
.res-link {{ color: #C9F53B; word-break: break-all; }}
.res-link:hover {{ text-decoration: underline; }}
.place-cell {{ display: flex; align-items: center; gap: 10px; min-width: 220px; }}
.place-thumb {{ width: 52px; height: 52px; flex: none; border-radius: 10px; object-fit: cover; background: #20232d; border: 1px solid var(--border); }}
.place-thumb-fallback {{ display: grid; place-items: center; color: #C9F53B; font-size: 18px; }}
.place-name {{ min-width: 0; }}
.place-name b {{ display: block; word-break: break-word; }}
.place-actions {{ text-align: right; white-space: nowrap; }}
.place-open {{ min-height: 30px; padding: 5px 10px; font-size: 12px; }}
.place-view {{ display: grid; gap: 18px; }}
.place-hero {{ display: grid; grid-template-columns: 1fr; gap: 14px; align-items: start; }}
.place-hero:not(:has(.place-facts)) {{ grid-template-columns: 1fr; }}
.place-intro {{ display: flex; gap: 14px; align-items: flex-start; }}
.place-hero-thumb {{ width: 82px; height: 82px; flex: none; border-radius: 16px; object-fit: cover; background: #20232d; border: 1px solid var(--border); }}
.place-hero h3 {{ margin: 0; font-size: 24px; line-height: 1.15; word-break: break-word; }}
.place-hero p {{ margin: 6px 0 0; color: var(--ink-soft); font-size: 13px; }}
.place-facts {{ display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 10px; }}
.place-fact {{ background: var(--surface-2); border: 1px solid var(--border); border-radius: 11px; padding: 10px 12px; }}
.place-fact span {{ display: block; color: var(--ink-soft); font-size: 11.5px; }}
.place-fact b {{ display: block; margin-top: 3px; font-weight: 500; word-break: break-word; }}
.place-section {{ display: grid; gap: 9px; }}
.place-section h3 {{ margin: 0; font-size: 14px; font-weight: 600; }}
.place-section p {{ margin: 0; color: #D8DBE4; line-height: 1.6; white-space: pre-wrap; word-break: break-word; }}
.place-gallery {{ display: grid; grid-template-columns: repeat(auto-fill, minmax(150px, 1fr)); gap: 10px; }}
.place-gallery img {{ display: block; width: 100%; aspect-ratio: 4 / 3; object-fit: cover; border-radius: 11px; border: 1px solid var(--border); background: #20232d; }}
.place-links {{ display: flex; flex-wrap: wrap; gap: 8px; }}
.place-links a {{ color: #C9F53B; }}
.place-links a:hover {{ text-decoration: underline; }}
.social-grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); gap: 8px; }}
.social-item {{ display: flex; align-items: center; justify-content: space-between; gap: 10px; padding: 9px 11px; border: 1px solid var(--border); border-radius: 10px; background: rgba(255,255,255,.025); }}
.social-label {{ color: #D8DBE4; font-weight: 500; }}
.social-missing {{ color: var(--ink-soft); font-size: 12px; }}
.place-empty {{ color: var(--ink-soft); padding: 12px; border: 1px dashed var(--border); border-radius: 10px; }}
.place-detail-grid {{ display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 16px; }}
.place-list {{ display: grid; gap: 7px; margin: 0; padding: 0; list-style: none; }}
.place-list li {{ color: #D8DBE4; padding: 8px 10px; border-radius: 8px; background: rgba(255,255,255,.035); word-break: break-word; }}
.rating-row {{ display: grid; grid-template-columns: 82px 1fr 45px; align-items: center; gap: 8px; font-size: 12px; color: var(--ink-soft); }}
.rating-track {{ height: 6px; border-radius: 99px; background: #282B35; overflow: hidden; }}
.rating-fill {{ height: 100%; border-radius: inherit; background: linear-gradient(90deg, #A8D91E, var(--accent)); }}
.review-card {{ padding: 11px 12px; border: 1px solid var(--border); border-radius: 10px; background: rgba(255,255,255,.025); }}
.review-card strong {{ color: #FBBF24; }}
.review-card p {{ margin: 5px 0 0; color: #D8DBE4; white-space: pre-wrap; }}
.place-detail-grid > .place-section {{ min-width: 0; }}
@media (max-width: 720px) {{
  .place-detail-grid {{ grid-template-columns: 1fr; }}
  .rating-row {{ grid-template-columns: 72px 1fr 38px; }}
}}
@media (max-width: 720px) {{
  .place-hero {{ grid-template-columns: 1fr; }}
  .place-facts {{ grid-template-columns: 1fr; }}
}}

/* Footer / GitHub & Sponsors */
.foot {{
  margin-top: 26px;
  padding-top: 18px;
  border-top: 1px solid var(--border-soft);
  display: grid;
  gap: 14px;
}}
.foot-links {{
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  font-size: 13px;
  color: var(--ink-soft);
}}

@media (max-width: 980px) {{
  .radar-grid {{ grid-template-columns: 1fr; }}
  .workspace {{ padding: 14px 16px 32px; }}
}}
@media (max-width: 640px) {{
  .shell {{ grid-template-columns: 1fr; }}
  .rail {{
    position: static;
    height: auto;
    flex-direction: row;
    justify-content: space-between;
    padding: 10px 14px;
    border-right: 0;
    border-bottom: 1px solid var(--border-soft);
  }}
  .rail-logo {{ margin-bottom: 0; }}
  .rail-group {{ flex-direction: row; width: auto; }}
  .rail-bottom {{ margin-top: 0; }}
  .ww {{ grid-template-columns: 1fr; }}
  .kpis {{ grid-template-columns: 1fr; }}
  .modal-backdrop {{ padding: 10px; }}
  .modal {{ padding: 16px; }}
}}
@media (prefers-reduced-motion: reduce) {{
  .radar-grid, .site-empty {{ animation: none; }}
  .orb::after {{ animation: none; }}
  * {{ transition: none !important; }}
}}

/* Radar visual: compact, lime-led field console inspired by the supplied reference. */
:root {{
  --bg: #070707;
  --surface: #141414;
  --surface-2: #1E1E1E;
  --surface-3: #252525;
  --border: #2A2A2A;
  --border-soft: rgba(255,255,255,.08);
  --ink: #F3F3F3;
  --ink-soft: #8C8C8C;
  --ink-muted: #666;
  --accent: #C9F53B;
  --accent-strong: #A8D91E;
  --accent-ink: #0D0D0D;
  --ok: #C9F53B;
  --bad: #FF5A4F;
  --warn: #E6B84F;
  --ring: rgba(201,245,59,.55);
  --sans: 'Urbanist', 'Segoe UI', system-ui, sans-serif;
}}
:root[data-theme="light"] {{
  --bg: #E8EAE1; --surface: #FFF; --surface-2: #F0F2EA; --surface-3: #E3E6DA;
  --border: #DADDD0; --ink: #111; --ink-soft: #6C705F; --ink-muted: #8B8F83;
  --accent: #6D9200; --accent-strong: #587800; --accent-ink: #FFF; --ok: #6D9200;
  color-scheme: light;
}}
:root[data-theme="dark"] {{ color-scheme: dark; }}
body {{ background: var(--bg); font-family: 'Urbanist', 'Segoe UI', system-ui, sans-serif; }}
.shell {{ display: block; min-height: 100dvh; }}
.rail {{ display: none; }}
.workspace {{ max-width: 1360px; padding: 20px clamp(14px, 2.4vw, 36px) 32px; margin: 0 auto; }}
.topbar {{ border-bottom: 0; padding: 0; margin-bottom: 30px; gap: 16px; }}
.crumbs-wrap {{ gap: 12px; }}
.brand {{ gap: 10px; }}
.brand-mark {{ width: 26px; height: 26px; border-radius: 8px; display: grid; place-items: center; background: var(--accent); color: var(--accent-ink); font-size: 18px; font-weight: 700; }}
.brand-name {{ color: var(--ink); font-size: 21px; font-weight: 700; }}
.crumbs {{ display: none; }}
.crumbs-wrap::before, .crumbs-wrap::after {{ display: none; }}
.brand .icon-chip {{ margin-left: 4px; }}
.top-right {{ gap: 12px; flex-wrap: wrap; }}
.header-nav {{ order: 1; }}
.top-search {{ order: 2; min-width: 220px; border-radius: 999px; background: var(--surface); }}
.header-nav .seg-btn {{ min-height: 34px; padding: 7px 16px; }}
.header-nav .seg-btn.active {{ background: var(--surface-2); color: var(--ink); box-shadow: inset 0 0 0 1px var(--border); }}
.theme-toggle {{ display: inline-flex; gap: 3px; padding: 5px; border: 1px solid var(--border); border-radius: 999px; background: var(--surface); }}
.theme-toggle button {{ border: 0; border-radius: 999px; padding: 6px 12px; background: transparent; color: var(--ink-soft); cursor: pointer; font-size: 13px; }}
.theme-toggle button.active {{ background: var(--surface-2); color: var(--ink); }}
.avatar {{ width: 42px; height: 42px; border-radius: 50%; background: linear-gradient(135deg, var(--accent), #7BE0B4); color: var(--accent-ink); display: grid; place-items: center; font-weight: 700; font-size: 13px; }}
.version {{ color: var(--ink-soft); font-family: var(--mono); font-size: 12px; }}
.subbar {{ display: none; }}
.update {{ margin-bottom: 18px; }}
.radar-grid {{ display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 16px; align-items: start; animation: none; }}
.panel {{ background: var(--surface); border: 1px solid var(--border); border-radius: 28px; padding: 26px; }}
.panel-glow {{ grid-column: span 2; grid-row: span 2; background: var(--surface); border: 1px solid var(--border); box-shadow: none; }}
.radar-hero {{ margin-bottom: 22px; }}
.radar-hero .orb {{ display: none; }}
.radar-hero::before {{ content: '⌖'; width: 46px; height: 46px; border-radius: 50%; border: 1px solid var(--border); background: var(--surface); display: grid; place-items: center; color: var(--ink); float: right; font-size: 21px; }}
.radar-hero h1 {{ font-weight: 300; font-size: clamp(34px, 5vw, 48px); line-height: 1; letter-spacing: -.02em; }}
.radar-hero p {{ color: var(--ink-soft); margin-top: 10px; }}
.ww {{ gap: 16px; }}
.field-lbl {{ color: var(--ink-soft); font-weight: 600; }}
.search, .body input, .body textarea {{ background: var(--surface-2); border-color: var(--border); border-radius: 16px; }}
.search:focus-within {{ border-color: var(--accent); box-shadow: none; }}
.search svg {{ color: var(--accent); }}
.hint {{ color: var(--ink-soft); margin: 12px 0 20px; }}
.collect {{ gap: 8px; }}
.collect legend {{ color: var(--ink-soft); font-weight: 600; margin-bottom: 8px; }}
.chip {{ min-height: 38px; border-radius: 999px; background: var(--surface-2); border-color: var(--border); color: var(--ink); }}
.chip:has(input:checked) {{ border-color: var(--accent); box-shadow: inset 0 0 0 1px var(--accent); background: var(--surface-2); color: var(--ink); }}
.chip input {{ accent-color: var(--accent); }}
.tag {{ border-color: var(--accent); background: transparent; color: var(--accent); }}
.tag:hover {{ background: rgba(201,245,59,.12); }}
.btn-primary, .btn-open {{ background: var(--accent); color: var(--accent-ink); border-radius: 999px; box-shadow: none; }}
.btn-primary:hover, .btn-open:hover {{ filter: brightness(1.07); }}
.go-row {{ border-top-color: var(--border); padding-top: 20px; }}
#msg.ok {{ color: var(--accent); }}
#msg.bad {{ color: var(--bad); }}
.right-col {{ display: contents; }}
.kpis {{ display: none; }}
.radar-insight-card {{ min-width: 0; }}
.radar-insight-card.span-wide {{ grid-column: span 1; }}
.radar-insight-card h2 {{ margin: 0; font-size: 19px; font-weight: 400; }}
.insight-head {{ display: flex; justify-content: space-between; align-items: center; gap: 12px; margin-bottom: 14px; }}
.insight-action {{ width: 38px; height: 38px; border-radius: 50%; border: 0; background: var(--surface-2); color: var(--ink); }}
.insight-big {{ font-size: 40px; font-weight: 300; line-height: 1.1; font-variant-numeric: tabular-nums; }}
.insight-muted {{ color: var(--ink-soft); font-size: 13px; }}
.origin-chart {{ min-height: 160px; display: grid; place-items: center; }}
.origin-ring {{ width: 138px; height: 138px; border-radius: 50%; background: conic-gradient(var(--accent) var(--email-pct, 0%), var(--ink) var(--email-pct, 0%) var(--social-pct, 0%), var(--surface-3) var(--social-pct, 0%)); position: relative; }}
.origin-ring::after {{ content: ''; position: absolute; inset: 25px; border-radius: 50%; background: var(--surface); }}
.origin-center {{ position: absolute; inset: 0; display: grid; place-items: center; z-index: 1; font-size: 24px; color: var(--ink); }}
.insight-legend {{ display: flex; gap: 16px; flex-wrap: wrap; justify-content: center; color: var(--ink-soft); font-size: 13px; }}
.insight-legend i {{ display: inline-block; width: 14px; height: 14px; border-radius: 50%; margin-right: 6px; vertical-align: -2px; }}
.insight-legend .email {{ background: var(--accent); }} .insight-legend .social {{ background: var(--ink); }} .insight-legend .other {{ background: var(--surface-3); border: 1px solid var(--ink-muted); }}
.goal-track {{ height: 34px; border-radius: 999px; background: var(--surface-2); position: relative; margin: 14px 0 18px; }}
.goal-fill {{ height: 100%; width: 0; border-radius: inherit; background: var(--accent); transition: width .4s; }}
.goal-value {{ position: absolute; top: 50%; transform: translate(-50%, -50%); background: var(--accent-ink); color: var(--accent); border: 2px solid var(--accent); border-radius: 999px; padding: 2px 9px; font-size: 12px; }}
.job-filter {{ display: flex; align-items: center; gap: 8px; background: var(--surface-2); border-radius: 999px; padding: 0 12px; color: var(--ink-soft); margin-bottom: 6px; }}
.job-filter input {{ border: 0; outline: 0; background: transparent; padding: 7px 0; width: 100%; color: var(--ink); }}
.activity-bars {{ height: 150px; display: flex; align-items: end; gap: 10px; margin-top: 14px; }}
.activity-bar {{ flex: 1; min-width: 18px; height: var(--bar-height, 10%); border-radius: 9px 9px 3px 3px; background: repeating-linear-gradient(45deg, var(--ink-muted) 0 2px, transparent 2px 5px); cursor: pointer; }}
.activity-bar.active {{ background: var(--accent); }}
.activity-labels {{ display: flex; justify-content: space-between; color: var(--ink-soft); font-size: 11px; }}
.trend-line {{ height: 120px; display: flex; align-items: center; gap: 7px; margin-top: 12px; }}
.trend-point {{ flex: 1; height: var(--point-height, 20%); border-radius: 999px; background: var(--ink); opacity: .7; }}
.trend-point.active {{ background: var(--accent); opacity: 1; }}
.quality-row {{ display: flex; justify-content: space-between; align-items: end; gap: 12px; }}
.quality-value {{ font-size: 40px; font-weight: 300; }}
#jobs {{ display: grid; gap: 0; }}
.job-card {{ background: transparent; border: 0; border-top: 1px solid var(--border); border-radius: 0; padding: 12px 0; }}
.job-card:first-child {{ border-top: 0; }}
.job-title {{ font-weight: 500; }}
.job-meta {{ color: var(--ink-soft); }}
.state.ok, .state.working {{ color: var(--accent); }}
.state.working::before {{ background: var(--accent); box-shadow: 0 0 8px var(--accent); }}
progress {{ accent-color: var(--accent); }} progress::-webkit-progress-value {{ background: var(--accent); }}
#view-site {{ display: block; }}
#view-site:not([hidden]) {{ display: block; }}
#view-site .site-empty {{ min-height: 0; display: block; text-align: left; }}
#view-site .site-empty-inner {{ max-width: none; display: block; }}
.leads-head {{ display:flex; justify-content:space-between; align-items:center; gap:12px; margin-bottom:14px; }}
.leads-table-wrap {{ overflow-x:auto; }}
.leads-table th {{ color: var(--ink-soft); font-weight:500; }}
.leads-table td {{ border-bottom-color: var(--border); }}
.theme-light {{ color: var(--ink-soft); }}
.ai {{ background: var(--accent); color: var(--accent-ink); border-radius: 22px; padding: 16px 18px; display: flex; align-items: center; gap: 14px; margin-bottom: 16px; }}
.ai .sp {{ width: 42px; height: 42px; border-radius: 50%; background: rgba(0,0,0,.12); display: grid; place-items: center; flex: none; }}
.ai b {{ display: block; font-size: 15px; }}
.ai span {{ font-size: 13px; opacity: .75; }}
@media (max-width: 1060px) {{ .radar-grid {{ grid-template-columns: repeat(2, minmax(0, 1fr)); }} .panel-glow {{ grid-column: span 2; grid-row: auto; }} }}
@media (max-width: 700px) {{ .radar-grid {{ grid-template-columns: 1fr; }} .panel-glow {{ grid-column: auto; }} .topbar {{ margin-bottom: 24px; }} .top-right {{ width: 100%; }} .top-search {{ flex: 1; min-width: 0; }} .theme-toggle {{ order: 3; }} .panel {{ padding: 20px; border-radius: 22px; }} }}
</style></head><body>
<div class="shell">
  <aside class="rail" aria-label="Navegação principal">
    <div class="rail-logo" title="Google Maps Scraper Kit">
      <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M20 10c0 6-8 12-8 12s-8-6-8-12a8 8 0 0 1 16 0Z"/><circle cx="12" cy="10" r="3"/></svg>
    </div>
    <div class="rail-group">
      <button type="button" class="rail-btn active" id="nav-radar" title="Radar" aria-label="Abrir aba Radar">
        <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M19.07 4.93A10 10 0 0 0 6.99 3.34"/><path d="M4 6h.01"/><path d="M2.29 9.62A10 10 0 1 0 21.31 8.35"/><path d="M16.24 7.76A6 6 0 1 0 8.23 16.67"/><path d="M12 18h.01"/><path d="M17.99 11.66A6 6 0 0 1 15.77 16.67"/><circle cx="12" cy="12" r="2"/><path d="m13.41 10.59 5.66-5.66"/></svg>
      </button>
      <button type="button" class="rail-btn" id="nav-site" title="Site" aria-label="Abrir aba Site">
        <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect width="18" height="18" x="3" y="3" rx="2"/><path d="M3 9h18"/><path d="M9 21V9"/></svg>
      </button>
    </div>
    <div class="rail-group rail-bottom">
      <button type="button" class="rail-btn" id="nav-key" title="Chave da API" aria-label="Configurar chave da API">
        <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="7.5" cy="15.5" r="5.5"/><path d="m21 2-9.6 9.6"/><path d="m15.5 7.5 3 3L22 7l-3-3"/></svg>
      </button>
    </div>
  </aside>

  <main class="workspace">
    <header class="topbar">
      <div class="brand">
        <span class="brand-mark" aria-hidden="true">⌖</span>
        <span class="brand-name">Radar</span>
        <button type="button" class="icon-chip" id="btn-back" title="Voltar para Radar" aria-label="Voltar para Radar" hidden>
          <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m15 18-6-6 6-6"/></svg>
        </button>
        <div class="crumbs" id="crumbs">
          <span>Painel</span>
          <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m9 18 6-6-6-6"/></svg>
          <strong id="crumb-current">Radar</strong>
        </div>
      </div>
      <div class="top-right">
        <div class="avatar" aria-hidden="true">RL</div>
        <div class="segmented header-nav nav-tabs" role="tablist" aria-label="Seções do painel">
          <button type="button" class="seg-btn active" id="header-tab-radar" role="tab" aria-selected="true">Radar</button>
          <button type="button" class="seg-btn" id="header-tab-site" role="tab" aria-selected="false">Leads</button>
        </div>
        <div class="theme-toggle" role="group" aria-label="Tema">
          <button type="button" id="theme-light">Claro</button><button type="button" id="theme-dark" class="active">Escuro</button>
        </div>
        <span class="version">v{version}</span>
      </div>
    </header>

    <div class="subbar">
      <div class="segmented" role="tablist" aria-label="Seções do painel">
        <button type="button" class="seg-btn active" id="tab-radar" role="tab" aria-selected="true">
          <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="9"/><path d="M12 12l4-4"/><circle cx="12" cy="12" r="2"/></svg>
          Radar
        </button>
        <button type="button" class="seg-btn" id="tab-site" role="tab" aria-selected="false">
          <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect width="18" height="18" x="3" y="3" rx="2"/><path d="M3 9h18"/><path d="M9 21V9"/></svg>
          Leads
        </button>
      </div>
      <div class="status-pill" id="engine-status">
        <span class="status-dot"></span>
        <span id="status-text">Motor local ativo</span>
        <span class="status-count" id="status-count">0</span>
      </div>
    </div>

    <div class="update" id="update" role="status" hidden><b>Nova versão v<span id="up-v"></span> disponível</b> (você está na v{version}).
      <a id="up-link" href="{repo}/releases/latest" target="_blank" rel="noopener">Ver novidades</a> ·
      atualize com <code>bash scripts/update.sh</code>, ou <code>docker compose up -d --build</code> no Docker.</div>

    <!-- ABA RADAR -->
    <section id="view-radar" aria-label="Radar da API">
      <div class="radar-grid">
        <div class="panel panel-glow">
          <div class="radar-hero">
            <div class="orb" aria-hidden="true"></div>
            <div>
              <h1 class="radar-title">Radar de Leads</h1>
              <p>Pesquise empresas no Google Maps e acompanhe toda a extração localmente.</p>
            </div>
          </div>

          <form id="f">
            <div class="ww">
              <div class="pick">
                <label class="field-lbl" for="what">
                  <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3 9h18v10a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V9Z"/><path d="m3 9 2.45-4.9A2 2 0 0 1 7.24 3h9.52a2 2 0 0 1 1.8 1.1L21 9"/><path d="M12 3v6"/></svg>
                  O que buscar
                </label>
                <div class="box">
                  <div class="search">
                    <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="11" cy="11" r="8"/><path d="m21 21-4.3-4.3"/></svg>
                    <input id="what" role="combobox" aria-autocomplete="list" aria-expanded="false" aria-controls="what-opts"
                      autocomplete="off" placeholder="Ex.: Dentists, Cafes…">
                  </div>
                  <ul class="opts" id="what-opts" role="listbox" aria-label="Tipos de negócio" hidden></ul>
                </div>
                <div class="tags" id="whats"></div>
              </div>

              <div class="pick">
                <label class="field-lbl" for="where">
                  <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M20 10c0 6-8 12-8 12s-8-6-8-12a8 8 0 0 1 16 0Z"/><circle cx="12" cy="10" r="3"/></svg>
                  Onde buscar
                </label>
                <div class="box">
                  <div class="search">
                    <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M20 10c0 6-8 12-8 12s-8-6-8-12a8 8 0 0 1 16 0Z"/><circle cx="12" cy="10" r="3"/></svg>
                    <input id="where" role="combobox" aria-autocomplete="list" aria-expanded="false" aria-controls="where-opts"
                      autocomplete="off" placeholder="Ex.: São Paulo, Austin…">
                  </div>
                  <ul class="opts" id="where-opts" role="listbox" aria-label="Cidades" hidden></ul>
                </div>
                <div class="tags" id="wheres"></div>
              </div>
            </div>

            <p class="hint">Escolha itens das listas; você pode adicionar vários. Cada tipo de negócio é buscado em cada cidade selecionada.</p>

            <fieldset class="collect"><legend>Coletar nos sites</legend>
              <label class="chip"><input type="checkbox" id="email" checked>
                <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect width="20" height="16" x="2" y="4" rx="2"/><path d="m22 7-8.97 5.7a1.94 1.94 0 0 1-2.06 0L2 7"/></svg>
                E-mails</label>
              <div class="collect-choice">
                <label class="chip"><input type="checkbox" id="socials" checked>
                  <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="18" cy="5" r="3"/><circle cx="6" cy="12" r="3"/><circle cx="18" cy="19" r="3"/><line x1="8.59" x2="15.42" y1="13.51" y2="17.49"/><line x1="15.41" x2="8.59" y1="6.51" y2="10.49"/></svg>
                  Redes sociais</label>
                <button type="button" class="info-button" popovertarget="socials-help"
                  aria-label="Sobre coleta de redes sociais"
                  title="Busca links sociais nos sites das empresas. Pode deixar a extração um pouco mais lenta.">?</button>
              </div>
              <div class="collect-choice">
                <label class="chip"><input type="checkbox" id="browser-sites">
                  <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="10"/><path d="M12 2a14.5 14.5 0 0 0 0 20 14.5 14.5 0 0 0 0-20"/><path d="M2 12h20"/></svg>
                  Renderizar sites (Playwright)</label>
                <button type="button" class="info-button" popovertarget="browser-help"
                  aria-label="Sobre renderização com Playwright"
                  title="Reabre sites com navegador quando HTTP simples não encontra e-mail nem redes.">?</button>
              </div>
              <div id="socials-help" class="info-note" popover role="note" aria-label="Coleta de redes sociais">
                <strong>Redes sociais</strong>
                <p>Busca perfis de Instagram, Facebook, LinkedIn, TikTok, YouTube e X na página inicial de cada empresa.</p>
                <p>Reaproveita a página já carregada na busca de e-mails. Desative se quiser apenas a lista do Maps.</p>
              </div>
              <div id="browser-help" class="info-note" popover role="note" aria-label="Renderização de sites">
                <strong>Renderizar sites (Playwright)</strong>
                <p>Tenta novamente com navegador quando a leitura rápida não encontra e-mail ou redes sociais.</p>
                <p>Pode deixar o job mais lento (orçamento de 30s por job). Deixe desligado para máxima velocidade.</p>
              </div>
            </fieldset>

            <details><summary><span class="sum-title">
              <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="10"/><path d="M2 12h20"/><path d="M12 2a15.3 15.3 0 0 1 4 10 15.3 15.3 0 0 1-4 10 15.3 15.3 0 0 1-4-10 15.3 15.3 0 0 1 4-10z"/></svg>
              Localização e idioma</span></summary><div class="body">
              <p class="wide soft">Cada job centraliza o mapa automaticamente na cidade escolhida.</p>
              <label for="zoom">Zoom<input id="zoom" type="number" min="1" max="21" value="15"></label>
              <label for="lang">Idioma<input id="lang" value="pt" maxlength="2" pattern="[A-Za-z]{{2}}"></label>
              <label for="country"><span>País <span class="soft">opcional</span></span><input id="country" maxlength="2" pattern="[A-Za-z]{{2}}" placeholder="da cidade"></label>
            </div></details>

            <details><summary><span class="sum-title">
              <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><line x1="4" x2="20" y1="21" y2="21"/><line x1="4" x2="20" y1="14" y2="14"/><line x1="4" x2="20" y1="7" y2="7"/><circle cx="9" cy="7" r="2"/><circle cx="15" cy="14" r="2"/><circle cx="9" cy="21" r="2"/></svg>
              Opções avançadas</span></summary><div class="body">
              <label for="depth">Profundidade (depth)<input id="depth" type="number" min="1" max="1000" value="5">
                <span class="soft">Cerca de 20 lugares por nível.</span></label>
              <label for="max_time">Tempo limite (segundos)<input id="max_time" type="number" min="1" max="86400" value="600"></label>
              <label for="reviews">Avaliações por local<input id="reviews" type="number" min="0" max="5" value="0">
                <span class="soft">0 a 5 (~2–4s extras por local).</span></label>
              <label class="chip wide"><input type="checkbox" id="verify"> Verificar domínio do e-mail (registro MX) e remover domínios inválidos</label>
            </div></details>

            <details><summary><span class="sum-title">
              <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/></svg>
              Proxies</span></summary><div class="body">
              <label class="wide" for="proxies">Um proxy por linha
                <textarea id="proxies" rows="3" autocomplete="off" placeholder="Ex.: http://usuario:senha@proxy.exemplo.com:8000"></textarea>
                <span class="soft">Aceita http:// ou https:// (com ou sem login) e socks5:// sem login. As senhas ficam mascaradas como ***.</span></label>
            </div></details>

            <div class="go-row">
              <button type="submit" class="btn-primary" id="go">
                <svg width="15" height="15" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><polygon points="6 3 20 12 6 21 6 3"/></svg>
                Iniciar extração
              </button>
              <p id="msg" role="status" aria-live="polite"></p>
            </div>

            <label class="keybox" id="keybox" for="key" hidden>
              <span>Chave da API (SCRAPER_API_KEY)</span>
              <input id="key" type="password" autocomplete="off" placeholder="Cole sua X-API-Key aqui">
            </label>
          </form>
        </div>

        <div class="right-col">
          <div class="kpis">
            <div class="kpi"><span>Total de jobs</span><b id="kpi-total">0</b></div>
            <div class="kpi"><span>Lugares coletados</span><b id="kpi-places">0</b></div>
            <div class="kpi"><span>Em andamento</span><b id="kpi-active">0</b></div>
          </div>

          <div class="panel radar-insight-card">
            <div class="insight-head"><h2>Jobs recentes</h2><span class="insight-muted" id="jobs-subtitle">ao vivo</span></div>
            <div class="insight-muted">Meta do dia · <span id="jobs-goal-text">0 / 500</span></div>
            <div class="goal-track"><div class="goal-fill" id="jobs-goal-fill"></div><b class="goal-value" id="jobs-goal-value">0%</b></div>
            <label class="job-filter"><span aria-hidden="true">⌕</span><input id="job-filter-inline" placeholder="Filtrar jobs recentes…" aria-label="Filtrar jobs"></label>
            <div class="job-list" id="jobs"></div>
          </div>
        </div>

        <div class="panel radar-insight-card">
          <div class="insight-head"><h2>Origem dos contatos</h2><button class="insight-action" type="button" aria-label="Atualizar métricas" id="radar-refresh">↗</button></div>
          <div class="origin-chart" id="origin-chart"><div class="origin-ring"><span class="origin-center" id="origin-total">0</span></div></div>
          <div class="insight-legend"><span><i class="email"></i>E-mails</span><span><i class="social"></i>Redes sociais</span><span><i class="other"></i>Outros</span></div>
        </div>

        <div class="panel radar-insight-card">
          <div class="insight-head"><h2>Atividade de coleta</h2><button class="insight-action" type="button" aria-label="Ver leads" id="activity-leads">↗</button></div>
          <div class="pl" id="activity-mode"><button class="on" type="button" data-metric="places">Lugares</button><button type="button" data-metric="emails">E-mails</button></div>
          <div class="insight-big" id="activity-value">0</div>
          <div class="activity-bars" id="daily-chart" role="img" aria-label="Atividade dos jobs"></div><div class="activity-labels"><span>Dom</span><span>Seg</span><span>Ter</span><span>Qua</span><span>Qui</span><span>Sex</span><span>Sáb</span></div>
        </div>

        <div class="panel radar-insight-card">
          <div class="insight-head"><h2>Tendência</h2><button class="insight-action" type="button" aria-label="Abrir leads" id="trend-leads">↗</button></div>
          <div class="insight-big" id="trend-value">0</div><div class="insight-muted">lugares por dia, média da semana</div>
          <div class="trend-line" id="trend-chart" role="img" aria-label="Tendência semanal"></div>
        </div>

        <div class="radar-insight-card">
          <div class="ai"><span class="sp">✦</span><div><b>Radar local</b><span id="radar-insight-text">Métricas calculadas a partir dos seus jobs.</span></div></div>
          <div class="panel">
            <div class="insight-head"><h2>Qualidade dos leads</h2><button class="insight-action" type="button" aria-label="Abrir leads com contato" id="quality-leads">↗</button></div>
            <div class="quality-row"><div><div class="insight-muted">Leads com contato</div><div class="quality-value" id="quality-value">0%</div></div><div class="trend-line" id="quality-chart" aria-hidden="true"></div></div>
          </div>
        </div>
      </div>
    </section>

    <!-- ABA SITE: LEADS COLETADOS -->
    <section id="view-site" hidden aria-label="Leads coletados">
      <div id="leads-view">
      <div class="panel">
        <div class="leads-head"><div><h2>Leads coletados</h2><span class="insight-muted" id="leads-count">0 resultados</span></div><button type="button" class="btn-primary btn-compact" id="leads-refresh">Atualizar</button></div>
        <label class="job-filter"><span aria-hidden="true">⌕</span><input id="leads-filter" placeholder="Filtrar empresa, categoria ou endereço…" aria-label="Filtrar leads"></label>
        <div class="leads-table-wrap"><table class="leads-table"><thead><tr><th>Empresa</th><th>Cidade/endereço</th><th>Contato</th><th>Avaliação</th><th>Ação</th></tr></thead><tbody id="leads-body"></tbody></table></div>
        <div class="empty" id="leads-empty" hidden>Nenhum lead disponível ainda. Inicie uma busca no Radar e abra os resultados quando o job terminar.</div>
      </div>
      </div>
    </section>


    <footer class="foot">
      <div class="foot-links">
        <span class="soft">100% local · dados salvos apenas nesta máquina</span>
      </div>
    </footer>
  </main>
</div>

<!-- MODAL DE DETALHES DO JOB -->
<div class="modal-backdrop" id="job-modal" role="dialog" aria-modal="true" aria-labelledby="jm-title" hidden>
  <div class="modal">
    <div class="modal-head">
      <div class="modal-title-wrap">
        <div class="orb orb-sm" aria-hidden="true"></div>
        <div>
          <h2 id="jm-title">Carregando job…</h2>
          <div class="modal-sub" id="jm-sub"></div>
        </div>
      </div>
      <div class="modal-actions">
        <button type="button" class="btn-ghost btn-danger" id="jm-delete">
          <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3 6h18"/><path d="M19 6v14c0 1-1 2-2 2H7c-1 0-2-1-2-2V6"/><path d="M8 6V4c0-1 1-2 2-2h4c1 0 2 1 2 2v2"/></svg>
          Excluir
        </button>
        <button type="button" class="btn-primary btn-compact" id="jm-close">
          <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M18 6 6 18"/><path d="m6 6 12 12"/></svg>
          Fechar
        </button>
      </div>
    </div>

    <div id="jm-progress-wrap" hidden>
      <progress id="jm-progress" max="100" value="0"></progress>
    </div>
    <div class="job-err" id="jm-error" hidden></div>

    <div>
      <div class="soft params-title">Parâmetros da pesquisa</div>
      <div class="params-grid" id="jm-params"></div>
      <div class="kw-list" id="jm-keywords"></div>
    </div>

    <div class="results-bar">
      <h3 id="jm-res-title">Empresas encontradas</h3>
      <label class="filter-box" aria-label="Filtrar resultados do job">
        <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="11" cy="11" r="8"/><path d="m21 21-4.3-4.3"/></svg>
        <input id="jm-filter" type="search" placeholder="Filtrar empresa, telefone, e-mail, categoria, endereço…" autocomplete="off">
      </label>
    </div>

    <div class="table-wrap">
      <table class="res-table">
        <thead>
          <tr>
            <th>Empresa</th>
            <th>Telefone</th>
            <th>E-mail</th>
            <th>Site e redes</th>
            <th>Avaliação</th>
            <th>Endereço</th>
            <th aria-label="Ações"></th>
          </tr>
        </thead>
        <tbody id="jm-rows"></tbody>
      </table>
    </div>
  </div>
</div>

<!-- VIEW DE DETALHES DO ESTABELECIMENTO -->
<section class="modal-backdrop" id="place-view" hidden aria-labelledby="place-title">
  <div class="modal place-view">
    <div class="modal-head">
      <div class="modal-title-wrap">
        <button type="button" class="btn-ghost btn-icon" id="place-back" aria-label="Voltar aos resultados">←</button>
        <div>
          <div class="soft">Informações do estabelecimento</div>
          <h2 id="place-title">Carregando…</h2>
        </div>
      </div>
      <button type="button" class="btn-primary btn-compact" id="place-close">Voltar aos resultados</button>
    </div>
    <div id="place-content"></div>
  </div>
</section>

<script nonce="{nonce}">
const $ = id => document.getElementById(id);
let csrfToken = '';
let key = ''; try {{ key = localStorage.getItem('gmskit-key') || ''; }} catch (e) {{}}
$('key').value = key;
$('key').addEventListener('change', () => {{ key = $('key').value; try {{ localStorage.setItem('gmskit-key', key); }} catch (e) {{}} load(); }});
$('nav-key').addEventListener('click', () => {{
  setTab('radar');
  $('keybox').hidden = !$('keybox').hidden;
  if (!$('keybox').hidden) $('key').focus();
}});

function api(method, path, body) {{
  const h = {{}}; if (key) h['X-API-Key'] = key; if (csrfToken && method !== 'GET' && method !== 'HEAD') h['X-CSRF-Token'] = csrfToken; if (body) h['Content-Type'] = 'application/json';
  return fetch(path, {{method, headers: h, body: body ? JSON.stringify(body) : undefined}}).then(r => {{
    if (r.status === 401) {{ $('keybox').hidden = false; throw new Error('Esta API exige chave de acesso: informe a SCRAPER_API_KEY abaixo.'); }}
    return r;
  }});
}}
function say(t, kind) {{ $('msg').textContent = t; $('msg').className = kind || ''; }}
function svgEl(tag, attrs) {{
  const e = document.createElementNS('http://www.w3.org/2000/svg', tag);
  for (const k in attrs) e.setAttribute(k, attrs[k]);
  return e;
}}
function makeIcon(paths, size) {{
  const s = svgEl('svg', {{width: size || 14, height: size || 14, viewBox: '0 0 24 24', fill: 'none', stroke: 'currentColor',
    'stroke-width': 2, 'stroke-linecap': 'round', 'stroke-linejoin': 'round', 'aria-hidden': 'true'}});
  for (const [tag, attrs] of paths) s.appendChild(svgEl(tag, attrs));
  return s;
}}

/* Tabs: Radar / Site */
let activeTab = 'radar';
function fileName(j) {{
  const s = (j.Name || '').normalize('NFKD').replace(/[\\u0300-\\u036f]/g, '').toLowerCase()
    .replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '').slice(0, 60);
  return (s || 'resultados') + '-' + j.ID.slice(0, 8);
}}
async function download(j, fmt) {{
  const r = await api('GET', '/api/v1/jobs/' + j.ID + '/download' + (fmt === 'csv' ? '' : '?format=' + fmt));
  if (!r.ok) return say('Ainda não há resultados para este job.', 'bad');
  const a = document.createElement('a'); a.href = URL.createObjectURL(await r.blob());
  a.download = fileName(j) + (fmt === 'leads' ? '-leads.csv' : '.' + fmt); document.body.appendChild(a); a.click(); a.remove();
}}
const LABEL = {{pending: 'Aguardando', working: 'Em execução', ok: 'Concluído', failed: 'Falhou'}};
function progressText(j) {{
  const p = j.Progress || {{}}, name = LABEL[j.Status] || j.Status;
  if (j.Status === 'pending') return p.keywords_done ? name + ' (retoma na palavra ' + (p.keywords_done + 1) + ')' : name;
  if (j.Status !== 'working') return name + (p.places ? ' · ' + p.places + ' lugares' : '');
  const stage = {{search: 'palavra ' + Math.min(p.keywords_done + 1, p.keywords_total) + ' de ' + p.keywords_total,
    reviews: 'lendo avaliações' + (p.reviews_total ? ' ' + p.reviews_done + ' de ' + p.reviews_total : ''),
    websites: 'verificando sites'}}[p.stage] || p.stage || '';
  return name + ' · ' + stage + ' · ' + (p.places || 0) + ' lugares';
}}

let allJobs = [];
let openJobId = null;
let openJobRows = [];
let openJobRowsKey = '';
let openPlaceRow = null;

async function addParam(grid, label, value) {{
  const d = document.createElement('div'); d.className = 'param-tile';
  const s = document.createElement('span'); s.textContent = label;
  const b = document.createElement('b'); b.textContent = value;
  d.append(s, b); grid.appendChild(d);
}}
function safeHref(url) {{
  if (typeof url !== 'string') return '';
  const t = url.trim();
  if (/^https?:\\/\\//i.test(t)) return t;
  if (/^[a-z0-9.-]+\\.[a-z]{{2,}}(\\/.*)?$/i.test(t)) return 'https://' + t;
  return '';
}}
function hostOf(url) {{
  try {{ return new URL(safeHref(url)).hostname.toLowerCase().replace(/^www\\./, ''); }}
  catch (e) {{ return ''; }}
}}
function hasHost(url, domains) {{
  const host = hostOf(url);
  return !!host && domains.some(domain => host === domain || host.endsWith('.' + domain));
}}
function isSocialUrl(url) {{
  return hasHost(url, ['instagram.com', 'facebook.com', 'fb.com', 'fb.me', 'linkedin.com', 'lnkd.in',
    'tiktok.com', 'youtube.com', 'youtu.be', 'x.com', 'twitter.com']);
}}
function isGoogleUrl(url) {{
  return hasHost(url, ['google.com', 'googleusercontent.com', 'googleapis.com', 'goo.gl']);
}}
function isOwnSite(url) {{
  return !!safeHref(url) && !isSocialUrl(url) && !isGoogleUrl(url);
}}
function ownSiteStatus(url) {{
  if (isOwnSite(url)) return 'Tem site próprio';
  if (isSocialUrl(url)) return 'Só rede social';
  return 'Sem site próprio';
}}
function parseJsonValue(value, fallback) {{
  if (typeof value !== 'string' || !value.trim()) return fallback;
  try {{ return JSON.parse(value); }} catch (e) {{ return fallback; }}
}}
function parseImageList(value) {{
  const parsed = parseJsonValue(value, []);
  const list = Array.isArray(parsed) ? parsed : (typeof parsed === 'string' ? [parsed] : []);
  return list.map(item => typeof item === 'string' ? item : item && item.image).filter(url => /^https:\\/\\//i.test(String(url || '')));
}}
function textOrDash(value) {{ return value == null || String(value).trim() === '' ? '—' : String(value); }}
function displayAddress(row) {{
  if (row.address) return row.address;
  const address = parseJsonValue(row.complete_address, {{}});
  if (!address || typeof address !== 'object') return row.complete_address || '';
  return ['street', 'borough', 'city', 'state', 'postal_code', 'country'].map(k => address[k]).filter(Boolean).join(', ');
}}
function hoursList(value) {{
  const parsed = parseJsonValue(value, null);
  if (!parsed || typeof parsed !== 'object') return [];
  return Object.entries(parsed).map(([day, times]) => day + ': ' + (Array.isArray(times) ? times.join(', ') : times)).filter(Boolean);
}}
function readableLinks(value) {{
  const parsed = parseJsonValue(value, []);
  const list = Array.isArray(parsed) ? parsed : [parsed];
  return list.map(item => {{
    if (typeof item === 'string') return item;
    return item && (item.link || item.url || item.source) || '';
  }}).filter(Boolean);
}}
function openPlaceView(r) {{
  openPlaceRow = r;
  renderPlaceView(r);
  $('place-view').hidden = false;
  try {{ history.replaceState(null, '', '#place/' + encodeURIComponent(r.data_id || r.place_id || r.title || 'estabelecimento')); }} catch (e) {{}}
}}
function closePlaceView() {{
  openPlaceRow = null;
  $('place-view').hidden = true;
  try {{ history.replaceState(null, '', openJobId ? '#job/' + openJobId : '#radar'); }} catch (e) {{}}
}}
function renderModalRows() {{
  const tbody = $('jm-rows'); tbody.replaceChildren();
  const q = $('jm-filter').value.trim().toLowerCase();
  const filtered = q ? openJobRows.filter(r => Object.values(r).some(v => String(v || '').toLowerCase().includes(q))) : openJobRows;
  $('jm-res-title').textContent = filtered.length === openJobRows.length ? 'Empresas encontradas (' + openJobRows.length + ')' : 'Empresas encontradas (' + filtered.length + ' de ' + openJobRows.length + ')';
  if (!filtered.length) {{
    const tr = document.createElement('tr'), td = document.createElement('td'); td.colSpan = 7; td.className = 'soft'; td.style.padding = '22px 14px';
    td.textContent = openJobRows.length ? 'Nenhuma empresa corresponde ao filtro.' : 'Nenhum resultado disponível para este job até o momento.';
    tr.appendChild(td); tbody.appendChild(tr); return;
  }}
  const socialsList = [['instagram', 'IG'], ['facebook', 'FB'], ['linkedin', 'LI'], ['tiktok', 'TT'], ['youtube', 'YT'], ['x', 'X']];
  for (const r of filtered) {{
    const tr = document.createElement('tr'); tr.className = 'res-row';
    const tdTitle = document.createElement('td'); const placeCell = document.createElement('div'); placeCell.className = 'place-cell';
    const thumb = document.createElement('img'); thumb.className = 'place-thumb'; thumb.alt = ''; thumb.loading = 'lazy'; thumb.referrerPolicy = 'no-referrer';
    if (r.thumbnail && /^https:\\/\\//i.test(r.thumbnail)) thumb.src = r.thumbnail; else {{ thumb.className += ' place-thumb-fallback'; thumb.alt = 'Sem imagem'; thumb.src = 'data:image/svg+xml,%3Csvg xmlns=%22http://www.w3.org/2000/svg%22 viewBox=%220 0 40 40%22%3E%3Ccircle cx=%2220%22 cy=%2220%22 r=%2218%22 fill=%22%232F6BFF%22 fill-opacity=%22.15%22/%3E%3Cpath d=%22M20 9c-6 0-10 4-10 10 0 8 10 14 10 14s10-6 10-14c0-6-4-10-10-10Z%22 fill=%22none%22 stroke=%22%238FB2FF%22 stroke-width=%222%22/%3E%3Ccircle cx=%2220%22 cy=%2219%22 r=%223%22 fill=%22%238FB2FF%22/%3E%3C/svg%3E'; }}
    const nameWrap = document.createElement('div'); nameWrap.className = 'place-name'; const bTitle = document.createElement('b'); bTitle.textContent = r.title || 'Sem nome'; nameWrap.appendChild(bTitle);
    if (r.category) {{ const sub = document.createElement('div'); sub.className = 'res-sub'; sub.textContent = r.category; nameWrap.appendChild(sub); }}
    placeCell.append(thumb, nameWrap); tdTitle.appendChild(placeCell);
    const tdPhone = document.createElement('td'); tdPhone.textContent = r.phone || '—';
    const tdMail = document.createElement('td'); tdMail.textContent = r.emails || '—';
    const tdWeb = document.createElement('td'); const webHref = safeHref(r.website || '');
    if (webHref) {{ const a = document.createElement('a'); a.className = 'res-link'; a.href = webHref; a.target = '_blank'; a.rel = 'noopener noreferrer'; a.textContent = (r.website || '').replace(/^https?:\\/\\//i, '').slice(0, 40); tdWeb.appendChild(a); }} else tdWeb.textContent = '—';
    const socWrap = document.createElement('div'); socWrap.className = 'res-sub'; let hasSoc = false;
    for (const [k, label] of socialsList) {{ const sh = safeHref(String(r[k] || '').split(/[,\\s]+/).find(Boolean) || ''); if (sh) {{ if (hasSoc) socWrap.appendChild(document.createTextNode(' · ')); const sa = document.createElement('a'); sa.className = 'res-link'; sa.href = sh; sa.target = '_blank'; sa.rel = 'noopener noreferrer'; sa.textContent = label; socWrap.appendChild(sa); hasSoc = true; }} }}
    if (hasSoc) tdWeb.appendChild(socWrap);
    const tdRate = document.createElement('td'); tdRate.textContent = r.review_rating ? (r.review_rating + (r.review_count ? ' (' + r.review_count + ')' : '')) : '—';
    const tdAddr = document.createElement('td'); tdAddr.textContent = displayAddress(r) || '—';
    const tdAction = document.createElement('td'); tdAction.className = 'place-actions'; const open = document.createElement('button'); open.type = 'button'; open.className = 'btn-open place-open'; open.textContent = 'Ver estabelecimento'; open.addEventListener('click', () => openPlaceView(r)); tdAction.appendChild(open);
    tr.append(tdTitle, tdPhone, tdMail, tdWeb, tdRate, tdAddr, tdAction); tbody.appendChild(tr);
  }}
}}

async function renderJobModal(j) {{
  $('jm-title').textContent = j.Name || 'Job sem título';
  const when = new Date(j.Date);
  const whenText = isNaN(when) ? j.Date : when.toLocaleString('pt-BR', {{dateStyle: 'medium', timeStyle: 'short'}});
  $('jm-sub').textContent = progressText(j) + ' · Criado em ' + whenText + ' · ID ' + j.ID.slice(0, 8);

  const p = j.Progress || {{}};
  $('jm-progress-wrap').hidden = j.Status !== 'working';
  if (j.Status === 'working') $('jm-progress').value = p.percent || 0;
  $('jm-error').hidden = !j.Error;
  if (j.Error) $('jm-error').textContent = j.Error;

  const d = j.Data || {{}};
  const grid = $('jm-params'); grid.replaceChildren();
  addParam(grid, 'Status', LABEL[j.Status] || j.Status);
  addParam(grid, 'Coordenadas / Zoom', (d.lat && d.lon ? d.lat + ', ' + d.lon : 'Automático') + ' · Zoom ' + (d.zoom || 15));
  addParam(grid, 'Profundidade / Tempo', 'Depth ' + (d.depth || 1) + ' · ' + (d.max_time || 0) + 's');
  addParam(grid, 'Idioma / País', (d.lang || '—') + ' · ' + (d.country || 'automático'));
  const collects = [];
  if (d.email) collects.push('E-mails');
  if (d.socials) collects.push('Redes sociais');
  if (d.browser_sites) collects.push('Playwright');
  if (d.verify_emails) collects.push('Verificar MX');
  addParam(grid, 'Coleta ativa', collects.length ? collects.join(', ') : 'Apenas Google Maps');
  addParam(grid, 'Avaliações / Proxies', (d.reviews_max || 0) + ' avaliações · ' + ((d.proxies || []).length ? (d.proxies || []).join(', ') : 'Sem proxy'));

  const kws = $('jm-keywords'); kws.replaceChildren();
  for (const kw of (d.keywords || [])) {{
    const chip = document.createElement('span'); chip.className = 'kw-chip'; chip.textContent = kw;
    kws.appendChild(chip);
  }}

  $('jm-delete').onclick = () => removeJob(j);

  const rowKey = j.ID + ':' + j.Status + ':' + (p.places || 0);
  if (rowKey !== openJobRowsKey) {{
    openJobRowsKey = rowKey;
    try {{
      const r = await api('GET', '/api/v1/jobs/' + j.ID + '/download?format=json');
      openJobRows = r.ok ? await r.json() : [];
    }} catch (e) {{
      openJobRows = [];
    }}
    if (openJobId !== j.ID) return;
    renderModalRows();
  }}
}}

function openJobModal(j) {{
  openJobId = j.ID;
  openJobRowsKey = '';
  $('jm-filter').value = '';
  $('job-modal').hidden = false;
  $('btn-back').hidden = false;
  try {{ if (location.hash !== '#job/' + j.ID) history.replaceState(null, '', '#job/' + j.ID); }} catch (e) {{}}
  renderJobModal(j);
}}
function closeJobModal() {{
  openJobId = null;
  openJobRows = [];
  openJobRowsKey = '';
  $('job-modal').hidden = true;
  $('btn-back').hidden = activeTab === 'radar';
  try {{ if (location.hash.startsWith('#job/')) history.replaceState(null, '', '#radar'); }} catch (e) {{}}
}}
$('jm-close').addEventListener('click', closeJobModal);
$('job-modal').addEventListener('click', ev => {{ if (ev.target === $('job-modal')) closeJobModal(); }});
$('place-close').addEventListener('click', closePlaceView);
$('place-back').addEventListener('click', closePlaceView);
$('place-view').addEventListener('click', ev => {{ if (ev.target === $('place-view')) closePlaceView(); }});
document.addEventListener('keydown', ev => {{
  if (ev.key !== 'Escape') return;
  if (! $('place-view').hidden) return closePlaceView();
  if (openJobId) closeJobModal();
}});
$('jm-filter').addEventListener('input', renderModalRows);

let dashboardRows = [];
let dashboardRowsLoading = false;
let radarMetric = 'places';
function rowContactCount(row) {{
  return ['emails', 'phone', 'website', 'instagram', 'facebook', 'linkedin', 'tiktok', 'youtube', 'x']
    .filter(k => String(row[k] || '').trim()).length;
}}
function renderLeads() {{
  const body = $('leads-body'); body.replaceChildren(); const q = ($('leads-filter').value || '').trim().toLowerCase();
  const rows = dashboardRows.filter(r => !q || [r.title, r.category, r.address, r.phone, r.emails].some(v => String(v || '').toLowerCase().includes(q)));
  $('leads-count').textContent = rows.length + ' resultados'; $('leads-empty').hidden = rows.length > 0;
  rows.slice(0, 200).forEach(r => {{
    const tr = document.createElement('tr'); const name = document.createElement('td'); name.textContent = r.title || 'Sem nome';
    const address = document.createElement('td'); address.textContent = displayAddress(r) || '—';
    const contact = document.createElement('td'); contact.textContent = r.emails || r.phone || r.website || '—';
    const rating = document.createElement('td'); rating.textContent = r.review_rating ? String(r.review_rating) : '—';
    const action = document.createElement('td'); const button = document.createElement('button'); button.type = 'button'; button.className = 'btn-open'; button.textContent = 'Abrir'; button.addEventListener('click', () => openPlaceView(r)); action.appendChild(button);
    tr.append(name, address, contact, rating, action); body.appendChild(tr);
  }});
}}
async function loadDashboardRows() {{
  if (dashboardRowsLoading) return; dashboardRowsLoading = true;
  try {{ const rows = []; for (const j of allJobs) {{ if (rows.length >= 500) break; try {{ const r = await api('GET', '/api/v1/jobs/' + j.ID + '/download?format=json'); if (!r.ok) continue; const data = await r.json(); data.slice(0, 500 - rows.length).forEach(row => rows.push(Object.assign({{_job: j.ID, _date: j.Date}}, row))); }} catch (e) {{}} }} dashboardRows = rows; renderRadarInsights(); renderLeads(); }} finally {{ dashboardRowsLoading = false; }}
}}
function renderJobsList() {{
  const tb = $('jobs'); tb.replaceChildren();
  const filter = $('job-filter-inline') || $('job-filter');
  const q = filter ? filter.value.trim().toLowerCase() : '';
  const visible = q ? allJobs.filter(j => (j.Name || '').toLowerCase().includes(q) || ((j.Data || {{}}).keywords || []).some(k => k.toLowerCase().includes(q))) : allJobs;

  let placesSum = 0, activeCount = 0;
  for (const j of allJobs) {{
    placesSum += ((j.Progress || {{}}).places || 0);
    if (j.Status === 'working' || j.Status === 'pending') activeCount++;
  }}
  const oldTotal = $('kpi-total'), oldPlaces = $('kpi-places'), oldActive = $('kpi-active');
  if (oldTotal) oldTotal.textContent = String(allJobs.length);
  if (oldPlaces) oldPlaces.textContent = String(placesSum);
  if (oldActive) oldActive.textContent = String(activeCount);
  $('status-count').textContent = activeCount + (activeCount === 1 ? ' ativo' : ' ativos');
  $('status-text').textContent = activeCount ? 'Motor processando' : 'Motor local ativo';

  if (!visible.length) {{
    const empty = document.createElement('div');
    empty.className = 'soft';
    empty.style.padding = '14px 2px';
    empty.textContent = allJobs.length ? 'Nenhum job encontrado para esse filtro.' : 'Nenhum job criado ainda. Configure uma busca ao lado para começar.';
    tb.appendChild(empty);
    return;
  }}

  for (const j of visible) {{
    const card = document.createElement('div'); card.className = 'job-card';
    const top = document.createElement('div'); top.className = 'job-top';
    const info = document.createElement('div'); info.style.minWidth = '0';

    const title = document.createElement('div'); title.className = 'job-title'; title.textContent = j.Name;
    const meta = document.createElement('div'); meta.className = 'job-meta';
    const st = document.createElement('span'); st.className = 'state ' + j.Status; st.textContent = progressText(j);
    const when = new Date(j.Date);
    const dt = document.createElement('span');
    dt.textContent = isNaN(when) ? j.Date : when.toLocaleString('pt-BR', {{dateStyle: 'medium', timeStyle: 'short'}});
    meta.append(st, dt);
    info.append(title, meta);

    const actions = document.createElement('div'); actions.className = 'job-actions';
    const openBtn = document.createElement('button'); openBtn.type = 'button'; openBtn.className = 'btn-open';
    openBtn.textContent = j.Status === 'working' ? 'Acompanhar' : 'Abrir job';
    openBtn.appendChild(makeIcon([['path', {{d: 'M5 12h14'}}], ['path', {{d: 'm12 5 7 7-7 7'}}]], 13));
    openBtn.addEventListener('click', () => openJobModal(j));

    const delBtn = document.createElement('button'); delBtn.type = 'button'; delBtn.className = 'btn-ghost btn-icon btn-danger';
    delBtn.title = 'Excluir job'; delBtn.setAttribute('aria-label', 'Excluir ' + j.Name);
    delBtn.appendChild(makeIcon([['path', {{d: 'M3 6h18'}}], ['path', {{d: 'M19 6v14c0 1-1 2-2 2H7c-1 0-2-1-2-2V6'}}], ['path', {{d: 'M8 6V4c0-1 1-2 2-2h4c1 0 2 1 2 2v2'}}]], 14));
    delBtn.addEventListener('click', () => removeJob(j));

    actions.append(openBtn, delBtn);
    top.append(info, actions);
    card.appendChild(top);

    if (j.Status === 'working') {{
      const bar = document.createElement('progress'); bar.max = 100; bar.value = (j.Progress || {{}}).percent || 0;
      bar.setAttribute('aria-label', 'Progresso de ' + j.Name);
      card.appendChild(bar);
    }}
    if (j.Error) {{
      const err = document.createElement('div'); err.className = 'job-err'; err.textContent = j.Error;
      card.appendChild(err);
    }}
    tb.appendChild(card);
  }}
}}
const inlineJobFilter = $('job-filter-inline');
if (inlineJobFilter) inlineJobFilter.addEventListener('input', renderJobsList);
if ($('leads-filter')) $('leads-filter').addEventListener('input', renderLeads);
if ($('leads-refresh')) $('leads-refresh').addEventListener('click', loadDashboardRows);
if ($('radar-refresh')) $('radar-refresh').addEventListener('click', loadDashboardRows);
if ($('activity-leads')) $('activity-leads').addEventListener('click', () => setTab('site'));
if ($('trend-leads')) $('trend-leads').addEventListener('click', () => setTab('site'));
if ($('quality-leads')) $('quality-leads').addEventListener('click', () => setTab('site'));
if ($('activity-mode')) $('activity-mode').addEventListener('click', ev => {{ const button = ev.target.closest('button[data-metric]'); if (!button) return; radarMetric = button.dataset.metric; [...$('activity-mode').querySelectorAll('button')].forEach(b => b.classList.toggle('on', b === button)); renderRadarInsights(); }});
$('theme-light').addEventListener('click', () => {{ document.documentElement.dataset.theme = 'light'; $('theme-light').classList.add('active'); $('theme-dark').classList.remove('active'); }});
$('theme-dark').addEventListener('click', () => {{ document.documentElement.dataset.theme = 'dark'; $('theme-dark').classList.add('active'); $('theme-light').classList.remove('active'); }});

async function load() {{

  try {{
    allJobs = await (await api('GET', '/api/v1/jobs')).json() || [];
    renderJobsList();
    loadDashboardRows();
    if (openJobId) {{
      const cur = allJobs.find(x => x.ID === openJobId);
      if (cur) renderJobModal(cur);
    }} else if (location.hash.startsWith('#job/')) {{
      const wanted = location.hash.slice(5);
      const cur = allJobs.find(x => x.ID === wanted);
      if (cur) openJobModal(cur);
    }} else if (location.hash.startsWith('#place/')) {{
      // Place views are opened from a loaded job; keep the current job view if available.
      if (openPlaceRow) renderPlaceView(openPlaceRow);
    }}
  }} catch (e) {{ say(e.message, 'bad'); }}
}}

const TYPES = {types};
const whats = [], wheres = [];
function tags(box, list) {{
  box.replaceChildren();
  list.forEach((v, i) => {{
    const b = document.createElement('button'), text = v.label || v; b.type = 'button'; b.className = 'tag';
    b.textContent = text + ' ×'; b.setAttribute('aria-label', 'Remover ' + text);
    b.addEventListener('click', () => {{ list.splice(i, 1); tags(box, list); }}); box.appendChild(b);
  }});
}}
function combo(input, box, source, choose) {{
  let items = [], active = -1, stale = false;
  function show(list) {{
    items = list; active = list.length ? 0 : -1; stale = false; box.replaceChildren();
    list.forEach((it, i) => {{
      const li = document.createElement('li'); li.id = box.id + '-' + i; li.setAttribute('role', 'option'); li.textContent = it.label;
      li.addEventListener('mousedown', ev => {{ ev.preventDefault(); pick(i); }}); box.appendChild(li);
    }});
    mark(); box.hidden = !list.length; input.setAttribute('aria-expanded', String(!box.hidden));
  }}
  function mark() {{
    [...box.children].forEach((li, i) => li.setAttribute('aria-selected', String(i === active)));
    if (active < 0) return input.removeAttribute('aria-activedescendant');
    input.setAttribute('aria-activedescendant', box.id + '-' + active); box.children[active].scrollIntoView({{block: 'nearest'}});
  }}
  function pick(i) {{ choose(items[i]); input.value = ''; say('', ''); source('', show); }}
  input.addEventListener('input', () => {{
    items = []; active = -1; stale = true; mark(); if ($('msg').className === 'bad') say('', ''); source(input.value.trim(), show); }});
  input.addEventListener('focus', () => source(input.value.trim(), show));
  input.addEventListener('blur', () => show([]));
  input.addEventListener('keydown', ev => {{
    if (ev.key === 'ArrowDown' || ev.key === 'ArrowUp') {{
      ev.preventDefault(); if (!items.length) return;
      active = (active + (ev.key === 'ArrowDown' ? 1 : -1) + items.length) % items.length; mark();
    }} else if (ev.key === 'Enter') {{  // never submits the form
      ev.preventDefault();
      if (active >= 0) pick(active);
      else if (input.value.trim() && !stale) say('"' + input.value.trim() + '" não está na lista. Digite algumas letras e escolha uma opção.', 'bad');
    }} else if (ev.key === 'Escape') show([]);
  }});
}}
combo($('what'), $('what-opts'), (q, show) => {{
  q = q.toLowerCase();
  const hit = TYPES.filter(t => t.toLowerCase().includes(q)), first = hit.filter(t => t.toLowerCase().startsWith(q));
  show(first.concat(hit.filter(t => !first.includes(t))).slice(0, 50).map(t => ({{label: t}})));
}}, t => {{ if (!whats.includes(t.label)) whats.push(t.label); tags($('whats'), whats); }});
(function () {{
  const key = 'gmskit-categories', month = 30 * 86400000, base = s => s.toLowerCase().replace(/s$/, '');
  function add(names) {{
    const have = new Set(TYPES.map(base));
    for (const n of names) if (!have.has(base(n))) {{ have.add(base(n)); TYPES.push(n); }}
  }}
  try {{
    const c = JSON.parse(localStorage.getItem(key) || 'null');
    if (c && Date.now() - c.t < month && Array.isArray(c.names)) return add(c.names);
  }} catch (e) {{}}
  fetch('{categories}', {{credentials: 'omit'}}).then(r => r.ok ? r.text() : '').then(t => {{
    const names = t.split('\\n').map(s => s.trim()).filter(s => s && s.length <= 80).slice(0, 5000);
    if (!names.length) return;
    add(names);
    try {{ localStorage.setItem(key, JSON.stringify({{t: Date.now(), names}})); }} catch (e) {{}}
  }}).catch(() => {{}});
}})();
let timer = 0;
combo($('where'), $('where-opts'), (q, show) => {{
  clearTimeout(timer);
  timer = setTimeout(async () => {{
    try {{
      const r = await api('GET', '/api/v1/cities?q=' + encodeURIComponent(q)); if (!r.ok) return;
      const found = await r.json();
      if (q === $('where').value.trim() && document.activeElement === $('where')) show(found);
    }} catch (e) {{ say(e.message, 'bad'); }}
  }}, 120);
}}, c => {{ if (!wheres.some(w => w.label === c.label)) wheres.push(c); tags($('wheres'), wheres); }});

$('f').addEventListener('submit', async ev => {{
  ev.preventDefault();
  for (const box of [$('what'), $('where')]) if (box.value.trim()) {{ box.focus();
    return say('"' + box.value.trim() + '" ainda não foi selecionado. Escolha na lista ou limpe o campo.', 'bad'); }}
  if (!whats.length || !wheres.length) {{ (whats.length ? $('where') : $('what')).focus();
    return say('Selecione pelo menos um tipo de negócio e uma cidade nas listas.', 'bad'); }}
  const proxies = $('proxies').value.split('\\n').map(s => s.trim()).filter(Boolean);
  const go = $('go'); go.disabled = true; go.textContent = 'Iniciando…';
  let started = 0;
  try {{
    for (const c of wheres) {{
      const keywords = whats.map(w => w + ' in ' + c.label);
      const body = {{name: Array.from(keywords[0] + (keywords.length > 1 ? ' +' + (keywords.length - 1) + ' mais' : '')).slice(0, 200).join(''),
        keywords, lang: $('lang').value.trim().toLowerCase(), country: $('country').value.trim().toLowerCase() || c.country.toLowerCase(),
        lat: c.lat, lon: c.lon, zoom: +$('zoom').value || 15, depth: +$('depth').value, max_time: +$('max_time').value,
        email: $('email').checked, socials: $('socials').checked, browser_sites: $('browser-sites').checked, verify_emails: $('verify').checked,
        reviews_max: +$('reviews').value || 0}};
      if (proxies.length) body.proxies = proxies;
      const r = await api('POST', '/api/v1/jobs', body), d = await r.json();
      if (!r.ok) return say('Não iniciado' + (started ? ' após ' + started + ' job(s)' : '') + ': ' + d.message, 'bad');
      started++;
    }}
    say(started === 1 ? 'Extração iniciada em segundo plano. Acompanhe os jobs recentes ao lado.'
      : started + ' jobs iniciados, um por cidade. Acompanhe na lista ao lado.', 'ok');
  }} catch (e) {{ say(e.message, 'bad'); }}
  finally {{
    go.disabled = false;
    go.replaceChildren(makeIcon([['polygon', {{points: '6 3 20 12 6 21 6 3'}}]], 15), document.createTextNode('Iniciar extração'));
    load();
  }}
}});
load(); setInterval(load, 3000);

(function () {{
  const key = 'gmskit-update', day = 86400000, mine = '{version}';
  const num = v => (String(v).replace(/^v/, '').split('.').slice(0, 3).map(x => parseInt(x, 10) || 0));
  const newer = (a, b) => {{ const x = num(a), y = num(b); for (let i = 0; i < 3; i++) if (x[i] !== y[i]) return x[i] > y[i]; return false; }};
  function show(tag) {{
    if (!/^v?\\d+\\.\\d+\\.\\d+/.test(tag || '') || !newer(tag, mine)) return;
    $('up-v').textContent = String(tag).replace(/^v/, '').slice(0, 20);
    $('up-link').href = '{repo}/releases/tag/' + encodeURIComponent(tag);
    $('update').hidden = false;
  }}
  try {{
    const c = JSON.parse(localStorage.getItem(key) || 'null');
    if (c && Date.now() - c.t < day) return show(c.tag);
  }} catch (e) {{}}
  fetch('{releases}', {{cache: 'no-store', credentials: 'omit', headers: {{Accept: 'application/vnd.github+json'}}}})
    .then(r => r.ok ? r.json() : null).then(d => {{
      if (!d || typeof d.tag_name !== 'string') return;
      show(d.tag_name);
      try {{ localStorage.setItem(key, JSON.stringify({{t: Date.now(), tag: d.tag_name}})); }} catch (e) {{}}
    }}).catch(() => {{}});
}})();

(function () {{
  // No promotional sponsor or GitHub block is rendered in the dashboard.
}})();
</script></body></html>"""


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "gmskit-engine"
    sys_version = ""
    timeout = 30  # a client that stalls mid-body or idles on keep-alive would otherwise pin a thread for good

    def log_message(self, fmt, *args):  # errors are logged by reply(); polls would flood the log
        pass

    def reply(self, code, body=b"", ctype="application/json", headers=()):
        if ctype == "application/json":
            body = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Engine", MARK)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cache-Control", "no-store")
        for k, v in headers:
            self.send_header(k, v)
        if self.close_connection:  # tell the client too, so it never reuses the socket
            self.send_header("Connection", "close")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)
        if code >= 400:
            log(f"{self.command} {self.path.split('?')[0]!r} -> {code}")  # repr: no control characters in the log

    def fail(self, code, message):
        if self.command != "GET":  # a refused POST or DELETE may leave its body unread on the socket
            self.close_connection = True
        self.reply(code, {"code": code, "message": message})

    def guard(self):
        """Host (DNS rebinding) and Origin (cross-site posts) checks, plus the optional key."""
        host = self.headers.get("Host", "")
        if not (HOST_OK.match(host) or _public_host_ok(host)):
            self.close_connection = True
            self.fail(421, "this engine answers to localhost only")
            return False
        origin = self.headers.get("Origin")  # only this page: a dev server on another local port is another site
        if origin is not None and not ((ORIGIN_OK.match(origin) or _public_origin_ok(origin)) and origin.split("://", 1)[1].lower() == host.lower()):
            self.close_connection = True
            self.fail(403, "requests from other websites are refused")
            return False
        key, path = self.server.api_key, self.path.split("?")[0]
        if key and path not in ("/", "/api/docs", "/api/openapi.json") and not hmac.compare_digest(
                self.headers.get("X-API-Key", "").encode("latin-1", "replace"), key.encode()):  # headers arrive as latin-1
            self.fail(401, "missing or wrong X-API-Key")
            return False
        return True

    def body(self):
        if "chunked" in (self.headers.get("Transfer-Encoding") or "").lower():
            self.close_connection = True
            self.fail(411, "send a Content-Length")
            return _REPLIED
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            n = -1
        if not 0 <= n <= MAX_BODY:
            self.close_connection = True
            self.fail(413 if n > MAX_BODY else 400, "the body must be 1 MB or less")
            return _REPLIED
        try:
            return json.loads(self.rfile.read(n) or b"null")
        except (ValueError, RecursionError):  # bad JSON, bad UTF-8, or nested too deep to parse
            self.fail(400, "the body is not valid JSON")
            return _REPLIED

    def download(self, jid, query="", owner_id=None):
        data = self.server.store.read_csv(jid, owner_id) if JOB_ID.match(jid or "") else None
        name = file_name(self.server.store.get(jid, owner_id) if data is not None else None, jid or "")
        if data is None:
            return self.fail(404, "no results for this job (yet)")
        fmt = urllib.parse.parse_qs(query).get("format", ["csv"])[0]
        if fmt == "json":  # the same rows, every value a string, as in the CSV
            rows = list(csv.DictReader(io.StringIO(data.decode("utf-8", "replace"))))
            return self.reply(200, json.dumps(rows, ensure_ascii=False).encode(), "application/json; charset=utf-8",
                              [("Content-Disposition", f'attachment; filename="{name}.json"')])
        if fmt == "leads":
            return self.reply(200, jobs.leads_csv(data), "text/csv; charset=utf-8",
                              [("Content-Disposition", f'attachment; filename="{name}-leads.csv"')])
        if fmt != "csv":
            return self.fail(400, "format must be csv, leads or json")
        self.reply(200, jobs.guard_csv(data), "text/csv; charset=utf-8",  # a spreadsheet opens it: no formulas
                   [("Content-Disposition", f'attachment; filename="{name}.csv"')])

    def session_cookie_token(self):
        raw = self.headers.get("Cookie", "")
        if not raw:
            return ""
        c = cookies.SimpleCookie()
        try:
            c.load(raw)
        except cookies.CookieError:
            return ""
        morsel = c.get(SESSION_COOKIE)
        return morsel.value if morsel else ""

    def current_auth(self):
        tok = self.session_cookie_token()
        if not tok:
            return None, None
        store = self.server.store
        sess = store.get_session(hash_token(tok))
        if not sess:
            return None, None
        user = store.get_user(sess["user_id"])
        if not user:
            return None, None
        return user, sess

    def require_auth(self, csrf=False):
        user, sess = self.current_auth()
        if not user:
            self.fail(401, "authentication required")
            return None, None
        if csrf:
            sent = self.headers.get("X-CSRF-Token", "")
            if not sent or not hmac.compare_digest(hash_token(sent), sess["csrf_hash"]):
                self.fail(403, "missing or invalid CSRF token")
                return None, None
        return user, sess

    def browser_request(self):
        """Fetch Metadata marks requests made by the web browser; legacy clients send none."""
        return any(k.lower().startswith("sec-fetch-") for k in self.headers)

    def job_owner(self, csrf=False):
        """O dono dos jobs desta requisição: sessão no browser, usuário de serviço no CLI legado.
        Com sessão, mutações exigem CSRF. None = recusado."""
        if self.browser_request():
            user, _ = self.require_auth(csrf=csrf)
            return user["id"] if user else None
        user, sess = self.current_auth()
        if not user:
            return getattr(self.server.store, "service_user_id", "") or self.server.store.ensure_service_user()
        if csrf:
            sent = self.headers.get("X-CSRF-Token", "")
            if not sent or not hmac.compare_digest(hash_token(sent), sess["csrf_hash"]):
                self.fail(403, "missing or invalid CSRF token")
                return None
        return user["id"]

    def issue_session(self, user_id, remember=True):
        raw_tok = secrets.token_urlsafe(32)
        tok_hash = hash_token(raw_tok)
        raw_csrf = session_csrf(self.server.store, tok_hash)
        days = SESSION_DAYS if remember else 1
        expires = (datetime.now(timezone.utc) + timedelta(days=days)).isoformat(timespec="seconds")
        self.server.store.create_session(user_id, tok_hash, hash_token(raw_csrf), expires)
        parts = [f"{SESSION_COOKIE}={raw_tok}", "HttpOnly", "SameSite=Lax", "Path=/"]
        if remember:
            parts.append(f"Max-Age={SESSION_DAYS * 86400}")
        return raw_csrf, [("Set-Cookie", "; ".join(parts))]

    @staticmethod
    def clear_session_headers():
        return [("Set-Cookie", f"{SESSION_COOKIE}=; HttpOnly; SameSite=Lax; Path=/; Max-Age=0")]

    def download_saved_leads(self, user, query=""):
        rows = self.server.store.list_saved_leads(user["id"])
        fmt = urllib.parse.parse_qs(query).get("format", ["csv"])[0]
        if fmt == "json":
            return self.reply(200, json.dumps(rows, ensure_ascii=False).encode(), "application/json; charset=utf-8",
                              [("Content-Disposition", 'attachment; filename="saved-leads.json"')])
        cols = jobs.COLUMNS + jobs.EXTRA + jobs.SOCIALS + ["email_host", "website_fetch_status"]
        raw_csv = jobs.to_csv(rows, cols)
        if fmt == "leads":
            return self.reply(200, jobs.leads_csv(raw_csv), "text/csv; charset=utf-8",
                              [("Content-Disposition", 'attachment; filename="saved-leads.csv"')])
        if fmt != "csv":
            return self.fail(400, "format must be csv, leads or json")
        return self.reply(200, jobs.guard_csv(raw_csv), "text/csv; charset=utf-8",
                          [("Content-Disposition", 'attachment; filename="saved-leads-full.csv"')])

    def do_GET(self):
        if not self.guard():
            return
        path, _, query = self.path.partition("?")
        store = self.server.store
        if path == "/api/v1/auth/me":
            user, sess = self.require_auth(csrf=False)
            if not user:
                return
            csrf = session_csrf(store, sess["token_hash"])
            return self.reply(200, {"user": jobs.Store.public_user(user), "csrf_token": csrf})
        if path == "/api/v1/leads":
            user, _ = self.require_auth(csrf=False)
            if not user:
                return
            leads = store.list_saved_leads(user["id"])
            return self.reply(200, {"leads": leads, "total": len(leads)})
        if path == "/api/v1/leads/download":
            user, _ = self.require_auth(csrf=False)
            if not user:
                return
            return self.download_saved_leads(user, query)
        if path == "/api/v1/jobs":  # null when empty, as before: the docs' health check
            owner = self.job_owner()
            if owner is None:
                return
            return self.reply(200, [jobs.public(j) for j in store.all(owner)] or None)
        m = JOB_PATH.match(path)
        if m:
            owner = self.job_owner()
            if owner is None:
                return
            if m.group(2):
                return self.download(m.group(1), query, owner)
            job = store.get(m.group(1), owner)
            return self.reply(200, jobs.public(job)) if job else self.fail(404, "job not found")
        if path == "/download":  # the old web UI's download link
            owner = self.job_owner()
            if owner is None:
                return
            return self.download(urllib.parse.parse_qs(query).get("id", [""])[0], query, owner)
        if path == "/api/docs":
            nonce = secrets.token_urlsafe(16)
            csp = f"default-src 'none'; style-src 'nonce-{nonce}'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
            return self.reply(200, docs_page(nonce).encode(), "text/html; charset=utf-8",
                              [("Content-Security-Policy", csp)])
        if path == "/api/v1/cities":
            return self.reply(200, find_cities(urllib.parse.parse_qs(query).get("q", [""])[0][:100]))
        if path == "/api/openapi.json":
            return self.reply(200, OPENAPI)
        if path == "/":
            nonce = secrets.token_urlsafe(16)
            csp = (f"default-src 'none'; script-src 'nonce-{nonce}'; style-src 'nonce-{nonce}'; "
                   "connect-src 'self' https://raw.githubusercontent.com https://api.github.com; img-src 'self' data: https:; "
                   "form-action 'self'; base-uri 'none'; "
                   "frame-ancestors 'none'")
            page = PAGE.format(nonce=nonce, version=VERSION, repo=REPO, releases=RELEASES, types=TYPES_JS,
                               categories=CATEGORIES).encode()
            return self.reply(200, page, "text/html; charset=utf-8", [("Content-Security-Policy", csp)])
        self.fail(404, "not found")

    do_HEAD = do_GET  # the same headers (X-Engine included), no body

    def do_POST(self):
        if not self.guard():
            return
        path = self.path.split("?")[0]
        store = self.server.store
        if path == "/api/v1/auth/register":
            body = self.body()
            if body is _REPLIED:
                return
            if not isinstance(body, dict):
                return self.fail(422, "JSON object expected")
            try:
                name = validate_name(body.get("name"))
                email = validate_email(body.get("email"))
                password = validate_password(body.get("password"))
            except ValueError as e:
                return self.fail(422, str(e))
            remember = bool(body.get("remember", True))
            salt, digest = hash_password(password)
            try:
                uid = store.create_user(email, name, salt, digest)
            except sqlite3.IntegrityError:
                return self.fail(409, "já existe uma conta com este e-mail")
            csrf, headers = self.issue_session(uid, remember=remember)
            user = store.get_user(uid)
            log(f"account {uid} registered")
            return self.reply(201, {"user": jobs.Store.public_user(user), "csrf_token": csrf}, headers=headers)
        if path == "/api/v1/auth/login":
            client_key = self.client_address[0] if self.client_address else "local"
            locked = login_locked_seconds(client_key)
            if locked:
                return self.fail(429, f"muitas tentativas; aguarde {locked} s")
            body = self.body()
            if body is _REPLIED:
                return
            if not isinstance(body, dict):
                return self.fail(422, "JSON object expected")
            email = str(body.get("email") or "").strip().casefold()
            password = body.get("password")
            remember = bool(body.get("remember", True))
            user = store.get_user_by_email(email) if email else None
            if not user or not isinstance(password, str) or not verify_password(password, user["password_salt"], user["password_hash"]):
                wait_s = record_login_fail(client_key)
                if wait_s:
                    return self.fail(429, f"muitas tentativas; aguarde {wait_s} s")
                return self.fail(401, "e-mail ou senha incorretos")
            clear_login_fail(client_key)
            old_tok = self.session_cookie_token()
            if old_tok:
                store.revoke_session(hash_token(old_tok))
            csrf, headers = self.issue_session(user["id"], remember=remember)
            return self.reply(200, {"user": jobs.Store.public_user(user), "csrf_token": csrf}, headers=headers)
        if path == "/api/v1/auth/logout":
            user, sess = self.require_auth(csrf=True)
            if not user:
                return
            store.revoke_session(sess["token_hash"])
            return self.reply(200, {"message": "logged out"}, headers=self.clear_session_headers())
        if path == "/api/v1/auth/password":
            user, sess = self.require_auth(csrf=True)
            if not user:
                return
            body = self.body()
            if body is _REPLIED:
                return
            if not isinstance(body, dict):
                return self.fail(422, "JSON object expected")
            cur_pw = body.get("current_password")
            if not isinstance(cur_pw, str) or not verify_password(cur_pw, user["password_salt"], user["password_hash"]):
                return self.fail(401, "senha atual incorreta")
            try:
                new_pw = validate_password(body.get("new_password"))
            except ValueError as e:
                return self.fail(422, str(e))
            salt, digest = hash_password(new_pw)
            store.update_user_password(user["id"], salt, digest)
            store.revoke_other_sessions(user["id"], sess["token_hash"])
            return self.reply(200, {"message": "password updated"})
        if path == "/api/v1/auth/email":
            user, sess = self.require_auth(csrf=True)
            if not user:
                return
            body = self.body()
            if body is _REPLIED:
                return
            if not isinstance(body, dict):
                return self.fail(422, "JSON object expected")
            cur_pw = body.get("current_password")
            if not isinstance(cur_pw, str) or not verify_password(cur_pw, user["password_salt"], user["password_hash"]):
                return self.fail(401, "senha atual incorreta")
            try:
                new_email = validate_email(body.get("new_email"))
            except ValueError as e:
                return self.fail(422, str(e))
            try:
                updated = store.update_user_email(user["id"], new_email)
                store.revoke_other_sessions(user["id"], sess["token_hash"])
            except sqlite3.IntegrityError:
                return self.fail(409, "já existe uma conta com este e-mail")
            return self.reply(200, {"user": jobs.Store.public_user(updated)})
        if path == "/api/v1/leads":
            user, _ = self.require_auth(csrf=True)
            if not user:
                return
            body = self.body()
            if body is _REPLIED:
                return
            if not isinstance(body, dict) or not isinstance(body.get("leads"), list):
                return self.fail(422, "leads list expected")
            rows = body.get("leads")[:1000]
            res = store.save_leads(user["id"], rows, job_id=str(body.get("job_id") or ""),
                                   job_name=str(body.get("job_name") or ""))
            res["leads"] = store.list_saved_leads(user["id"])
            return self.reply(200, res)
        if path != "/api/v1/jobs":
            return self.fail(404, "not found")
        owner = self.job_owner(csrf=True)
        if owner is None:
            return
        body = self.body()
        if body is _REPLIED:
            return
        try:
            name, data = jobs.validate(body)
        except ValueError as e:
            return self.fail(422, str(e))
        try:
            jid = store.create(name, data, owner)
        except (UnicodeEncodeError, ValueError) as e:  # validate() keeps these out; a belt for the braces
            return self.fail(422, f"invalid body: {e}")
        except sqlite3.Error as e:  # a full disk or a locked database: answer, do not drop the connection
            return self.fail(500, f"could not store the job: {e}")
        self.server.worker.wake.set()
        log(f"job {jid} created: {len(data['keywords'])} keyword(s)")
        self.reply(201, {"id": jid})

    def do_PATCH(self):
        if not self.guard():
            return
        path = self.path.split("?")[0]
        store = self.server.store
        if path == "/api/v1/auth/profile":
            user, _ = self.require_auth(csrf=True)
            if not user:
                return
            body = self.body()
            if body is _REPLIED:
                return
            if not isinstance(body, dict):
                return self.fail(422, "JSON object expected")
            try:
                name = validate_name(body.get("name", user["name"]))
                company = str(body.get("company", user.get("company", "")) or "").strip()[:120]
                color = validate_avatar_color(body.get("avatar_color", user.get("avatar_color", "")))
                photo = validate_avatar_photo(body["avatar_photo"]) if "avatar_photo" in body else None
            except ValueError as e:
                return self.fail(422, str(e))
            updated = store.update_user_profile(user["id"], name, company, color, photo)
            return self.reply(200, {"user": jobs.Store.public_user(updated)})
        if path == "/api/v1/auth/preferences":
            user, _ = self.require_auth(csrf=True)
            if not user:
                return
            body = self.body()
            if body is _REPLIED:
                return
            try:
                prefs = validate_prefs(body)
            except ValueError as e:
                return self.fail(422, str(e))
            updated = store.update_user_prefs(user["id"], prefs)
            return self.reply(200, {"user": jobs.Store.public_user(updated)})
        self.fail(404, "not found")

    def do_DELETE(self):
        if not self.guard():
            return
        path = self.path.split("?")[0]
        store = self.server.store
        if path == "/api/v1/auth/account":
            user, _ = self.require_auth(csrf=True)
            if not user:
                return
            body = self.body()
            if body is _REPLIED:
                return
            pw = body.get("password") if isinstance(body, dict) else None
            if not isinstance(pw, str) or not verify_password(pw, user["password_salt"], user["password_hash"]):
                return self.fail(401, "senha incorreta")
            store.delete_user(user["id"])
            log(f"account {user['id']} deleted")
            return self.reply(200, {"message": "account deleted"}, headers=self.clear_session_headers())
        if path == "/api/v1/leads":
            user, _ = self.require_auth(csrf=True)
            if not user:
                return
            removed = store.clear_saved_leads(user["id"])
            return self.reply(200, {"deleted": removed, "total": 0})
        lm = LEAD_PATH.match(path)
        if lm:
            user, _ = self.require_auth(csrf=True)
            if not user:
                return
            if not store.delete_saved_lead(user["id"], lm.group(1)):
                return self.fail(404, "lead not found")
            return self.reply(200, {"message": "deleted"})
        m = JOB_PATH.match(path)
        if not m or m.group(2):
            return self.fail(404, "not found")
        owner = self.job_owner(csrf=True)
        if owner is None:
            return
        if not store.delete(m.group(1), owner):  # delete first: a job claimed after the cancel sees it is gone
            return self.fail(404, "job not found")
        self.server.worker.cancel(m.group(1))
        log(f"job {m.group(1)} deleted")
        self.reply(200, {"message": "deleted"})


class Server(ThreadingHTTPServer):
    allow_reuse_address = os.name != "nt"  # on Windows SO_REUSEADDR would let a second server share the port
    daemon_threads = True

    def server_bind(self):
        # HTTPServer.server_bind also calls socket.getfqdn(), a reverse DNS lookup that took over
        # 30 s on a macOS runner before the engine could answer. The name is never used here.
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = "localhost", self.server_address[1]


def port_taken(port):
    """True if something answers on 127.0.0.1:port. With SO_REUSEADDR, macOS lets a new server bind
    127.0.0.1:port while another listens on *:port (the Docker engine), and takes its traffic."""
    try:
        socket.create_connection(("127.0.0.1", port), timeout=1).close()
        return True
    except OSError:
        return False


class Server6(Server):
    address_family = socket.AF_INET6


def lock_data(folder):
    """An exclusive lock on <folder>/engine.lock, held for the engine's life: a second engine on the same
    data (serve.py --port N by hand) would flip the first one's job to pending and cut its CSV."""
    os.makedirs(folder, exist_ok=True)
    f = open(os.path.join(folder, "engine.lock"), "a+")
    try:
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        f.close()
        raise OSError("its engine.lock is held")
    return f


def in_container():
    """True inside a Docker or Podman container (each leaves its marker file at the root)."""
    return os.path.exists("/.dockerenv") or os.path.exists("/run/.containerenv")


def make_servers(port, store, worker, api_key="", host="127.0.0.1"):
    """The server on host:port. On 127.0.0.1 also one on [::1]:port when this machine has IPv6
    loopback (Windows tries ::1 first for "localhost" and waits ~2 s before falling back)."""
    if port and port_taken(port):
        raise OSError(f"something already listens on port {port}")
    servers = [Server((host, port), Handler)]
    if host == "127.0.0.1":
        try:
            servers.append(Server6(("::1", servers[0].server_address[1]), Handler))
        except OSError:
            pass
    for s in servers:
        s.store, s.worker, s.api_key = store, worker, api_key
    return servers


def main():
    ap = argparse.ArgumentParser(description="The kit's Google Maps engine (local HTTP API and web UI).")
    ap.add_argument("--port", type=int, help="default: SCRAPER_PORT from the environment or .env, else 8080")
    ap.add_argument("--data", default=os.path.join(browser.HOME, "data"), help="jobs and results folder")
    ap.add_argument("--host", default="127.0.0.1", choices=("127.0.0.1", "0.0.0.0"),
                    help="0.0.0.0 is for the Docker image only, where Docker publishes the port on the "
                         "host's 127.0.0.1 (default: 127.0.0.1)")
    a = ap.parse_args()
    if a.host != "127.0.0.1" and not in_container():
        # On a laptop or server 0.0.0.0 opens the engine to the network: the Host check stops DNS
        # rebinding from a browser, not a machine that sends "Host: localhost" itself.
        sys.exit("✗ --host 0.0.0.0 is for the Docker image only. On this machine the engine listens on "
                 "127.0.0.1, which keeps other machines out.")
    env = read_env()
    try:
        port = a.port or int(env["SCRAPER_PORT"] or 8080)
    except ValueError:
        sys.exit(f"✗ SCRAPER_PORT is not a number: {env['SCRAPER_PORT']!r}")
    browser.make_home()
    browser.sweep_profiles()
    try:
        hold = lock_data(a.data)  # noqa: F841 - held for the engine's life
    except OSError as e:
        sys.exit(f"✗ Another engine already uses {a.data}: {e}. Stop it first (python3 scripts/engine.py stop, "
                 "or docker compose stop).")
    store = jobs.Store(a.data)
    store.purge_sessions()
    headless = env["SCRAPER_HEADLESS"].strip().lower() not in ("0", "false", "no", "off")
    worker = jobs.Worker(store, log, headless=headless)
    try:
        servers = make_servers(port, store, worker, env["SCRAPER_API_KEY"], a.host)
    except OSError as e:
        sys.exit(f"✗ Cannot listen on {a.host}:{port}: {e}")
    # Only now: an engine that cannot bind (another one runs on this data) must not touch its jobs.
    resumed, failed = store.recover()
    if resumed:
        log(f"{resumed} job(s) were still working when the engine last stopped: they resume from their last "
            "finished keyword")
    if failed:
        log(f"{failed} job(s) stopped mid-run {jobs.MAX_RESUMES + 1} times: marked failed, rows kept")
    try:
        imported = store.import_kit1(os.path.join(browser.HOME, "kit1"), log)
    except Exception as e:  # the old jobs never stop the engine from starting
        imported = 0
        log(f"kit 1.x jobs not imported, tried again on the next start: {type(e).__name__}: {e}")
    if imported:
        log(f"{imported} job(s) from kit 1.x imported with their results")
    worker.start()
    chrome = browser.find_chrome()
    where = f"http://localhost:{port}" if a.host == "127.0.0.1" else \
        f"{a.host}:{port} in this container, published on the host's 127.0.0.1"
    log(f"engine {VERSION} on {where} (browser: {chrome or 'none found'}{'' if headless else ', as a window'}"
        f"{', API key required' if env['SCRAPER_API_KEY'] else ''})")
    if not headless and browser.always_headless(chrome):
        log("SCRAPER_HEADLESS=0 is set, but the only browser is the downloaded headless shell, which cannot "
            "open a window: install Google Chrome (or Chromium, Edge, Brave) for window mode")
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    if hasattr(signal, "SIGBREAK"):  # Windows: scripts/engine.py stop sends Ctrl-Break to the engine's group
        signal.signal(signal.SIGBREAK, lambda *_: sys.exit(0))
    for s in servers[1:]:
        threading.Thread(target=s.serve_forever, daemon=True).start()
    code = 0
    try:
        servers[0].serve_forever()
    except KeyboardInterrupt:
        pass
    except Exception as e:  # noqa: BLE001
        log(f"engine crashed: {type(e).__name__}: {e}")
        code = 1
    finally:
        worker.shutdown(wait=8)  # the job in progress saves its place and resumes on the next start
        log("engine stopped")
        # Website-pass threads may still be inside a fetch (up to SITE_HARD s each); the interpreter
        # would wait for them before closing the socket. The job is already saved: leave now.
        os._exit(code)


from ui_extra import patch  # visual v3: login, conta e gráficos
PAGE = patch(PAGE)


if __name__ == "__main__":
    main()
