"""
Snag
====

A small web app that wraps the `yt-dlp` command-line tool so you can
download videos, playlists, channels and audio from YouTube — plus any
other site yt-dlp supports (Vimeo, Twitter/X, TikTok, podcasts, direct
media links, …) — from a browser.

How it works:
    1. The browser (frontend/) sends a download request to this Flask app.
    2. The app starts `yt-dlp` in a background thread.
    3. The browser polls /api/status/<job_id> to show live progress.

Run it:
    pip install -r requirements.txt
    python snag.py          # then open http://localhost:6909

Requires: yt-dlp and ffmpeg on your PATH.
"""

import os
import re
import sys
import json
import uuid
import hmac
import secrets
import hashlib
import subprocess
import threading
import time
import urllib.parse
import shutil
import tempfile
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from functools import wraps

import requests
from flask import Flask, request, jsonify, send_from_directory, session, redirect, url_for

# When the app started (used by /health to report uptime).
STARTED_AT = time.time()


def _safe_int(value, default=0, lo=None, hi=None):
    """Best-effort int coercion with optional clamping (never raises)."""
    try:
        n = int(value)
    except (TypeError, ValueError):
        n = default
    if lo is not None:
        n = max(lo, n)
    if hi is not None:
        n = min(hi, n)
    return n


def _as_bool(value, default=False):
    """Coerce a JSON-ish value to bool, tolerating strings/numbers."""
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    return str(value).strip().lower() not in ('0', 'false', 'no', 'off', '')


def _validate_ai_endpoint(endpoint):
    """Return (endpoint, error). Reject non-http(s) endpoints (SSRF guard)."""
    endpoint = (endpoint or '').strip()
    try:
        parsed = urllib.parse.urlparse(endpoint)
    except Exception:
        return None, 'Invalid endpoint URL'
    if parsed.scheme not in ('http', 'https') or not parsed.netloc:
        return None, 'Endpoint must be an http(s) URL (e.g. http://localhost:8080/v1)'
    return endpoint, None


# Max videos per collection fetch: a hard cap so a huge playlist can't
# stall the request thread (and the whole app) indefinitely.
MAX_COLLECTION_VIDEOS = 50

# ---------------------------------------------------------------------------
# Setup
# ---------------------------------------------------------------------------

# Absolute path of the folder this file lives in (so the app works from any CWD).
BASE = os.path.dirname(os.path.abspath(__file__))

# Where finished downloads are saved.
# Override with the DOWNLOAD_DIR environment variable (used by Docker to
# point at a mounted volume). Defaults to ./downloads next to this file.
DOWNLOADS_DIR = os.environ.get('DOWNLOAD_DIR') or os.path.join(BASE, 'downloads')
os.makedirs(DOWNLOADS_DIR, exist_ok=True)

# Flask app. Static files (HTML/CSS/JS) live in the frontend/ folder.
app = Flask(__name__, static_folder=os.path.join(BASE, 'frontend'), static_url_path='/static')

# How many downloads may run at the same time.
MAX_CONCURRENT = 2

# Downloads waiting for a free slot when MAX_CONCURRENT is reached. Instead
# of rejecting with 429, the job is queued and started by the dispatcher
# thread below as soon as a slot frees up. Capped so a flood of requests
# can't grow memory without bound.
MAX_QUEUE = 8
job_queue = []  # (job_id, run_job args) in FIFO order

# In-memory table of running downloads: job_id -> job info dict.
# (Lost on restart - that's fine, downloads live on disk.)
jobs = {}

# Lock so the jobs dict is only read/written by one thread at a time.
jobs_lock = threading.Lock()

# How long a finished/cancelled job stays in the table after it completes.
# The browser polls once a second; if it navigates away or refreshes right as
# a job finishes, its next status poll would otherwise hit a job that has
# already been deleted and report "Job not found". Keeping finished jobs for
# a short window lets a late or re-attached poll still read the final status.
FINISHED_JOB_TTL = 120

# How many /api/preview lookups may run at the same time (each one spawns
# its own yt-dlp process, so an unbounded number would be a cheap DoS).
MAX_PREVIEWS = 2
previews_active = 0
previews_lock = threading.Lock()


@app.after_request
def set_security_headers(response):
    """Add a basic set of security headers to every response.

    CSP is deliberately strict: the app is fully self-contained (no external
    scripts or stylesheets except the Google Fonts the HTML pages load).
    'unsafe-inline' for style is required because the pages use inline style
    attributes (e.g. style="display:none").
    """
    response.headers['X-Content-Type-Options'] = 'nosniff'
    response.headers['X-Frame-Options'] = 'DENY'
    response.headers['Referrer-Policy'] = 'no-referrer'
    response.headers['Permissions-Policy'] = 'camera=(), microphone=(), geolocation=()'
    # Mark the session cookie Secure whenever the request arrived over HTTPS,
    # so it can't leak over plain HTTP. Flask saves the session after
    # after_request handlers run, so adjusting the config here takes effect
    # for this response.
    app.config['SESSION_COOKIE_SECURE'] = request.is_secure
    response.headers['Content-Security-Policy'] = (
        "default-src 'self'; "
        "script-src 'self'; "
        "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
        "font-src 'self' https://fonts.gstatic.com; "
        "img-src 'self' data:; "
        "connect-src 'self'; "
        "object-src 'none'; "
        "base-uri 'none'; "
        "frame-ancestors 'none'"
    )
    return response

# ---------------------------------------------------------------------------
# Authentication (SQLite)
# ---------------------------------------------------------------------------

# All auth data (users + session secret) lives in a single SQLite database.
# This keeps it out of the downloads folder entirely — no visibility, no
# accidental download/delete, no permission dance.
#
# Location: $SNAG_CONFIG_DIR/snag.db
#   Docker:  /config/snag.db  (mounted volume, persists across rebuilds)
#   Local:   ./data/snag.db   (created automatically)
CONFIG_DIR = os.environ.get('SNAG_CONFIG_DIR') or os.path.join(BASE, 'data')
DB_PATH = os.path.join(CONFIG_DIR, 'snag.db')
try:
    os.makedirs(CONFIG_DIR, exist_ok=True)
    _probe = os.path.join(CONFIG_DIR, '.write_test')
    with open(_probe, 'w') as _f:
        _f.write('ok')
    os.remove(_probe)
except (PermissionError, OSError):
    _fallback = os.path.join(BASE, 'data')
    print(f"WARNING: {CONFIG_DIR} is not writable, falling back to {_fallback}", file=sys.stderr)
    CONFIG_DIR = _fallback
    os.makedirs(CONFIG_DIR, exist_ok=True)
    DB_PATH = os.path.join(CONFIG_DIR, 'snag.db')

import sqlite3

def _get_db():
    """Open a SQLite connection (one per call, closed after use).

    WAL mode + a generous busy timeout so concurrent threads (status polls,
    history writes, meta reads under Gunicorn's worker threads) can share the
    database without hitting 'database is locked'.
    """
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.execute('PRAGMA journal_mode=WAL')
    conn.row_factory = sqlite3.Row
    return conn

def _init_db():
    """Create tables if they don't exist."""
    conn = _get_db()
    conn.execute('''CREATE TABLE IF NOT EXISTS users (
        username TEXT PRIMARY KEY,
        salt     TEXT NOT NULL,
        hash     TEXT NOT NULL
    )''')
    conn.execute('''CREATE TABLE IF NOT EXISTS meta (
        key   TEXT PRIMARY KEY,
        value TEXT NOT NULL
    )''')
    conn.execute('''CREATE TABLE IF NOT EXISTS history (
        id         INTEGER PRIMARY KEY AUTOINCREMENT,
        url        TEXT NOT NULL,
        title      TEXT,
        status     TEXT NOT NULL,
        files      TEXT,
        size_bytes INTEGER DEFAULT 0,
        created_at TEXT NOT NULL,
        finished_at TEXT
    )''')
    conn.commit()
    conn.close()

_init_db()

# Session signing key: env var wins, otherwise generate once and store in DB
# so sessions survive container restarts.
def _load_secret():
    env = os.environ.get('SNAG_SECRET')
    if env:
        return env
    conn = _get_db()
    row = conn.execute("SELECT value FROM meta WHERE key='secret'").fetchone()
    conn.close()
    if row:
        return row['value']
    key = secrets.token_urlsafe(32)
    conn = _get_db()
    conn.execute("INSERT INTO meta (key, value) VALUES ('secret', ?)", (key,))
    conn.commit()
    conn.close()
    return key

app.secret_key = _load_secret()
app.config['SESSION_COOKIE_HTTPONLY'] = True
app.config['SESSION_COOKIE_SAMESITE'] = 'Lax'
app.config['PERMANENT_SESSION_LIFETIME'] = 86400 * 7  # 7 days

# PBKDF2 parameters for password hashing.
PBKDF2_ITERATIONS = 200_000

def hash_password(password, salt=None):
    """Hash a password with PBKDF2-SHA256. Returns (salt_hex, hash_hex)."""
    if salt is None:
        salt = secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac('sha256', password.encode(), salt, PBKDF2_ITERATIONS)
    return salt.hex(), dk.hex()

def verify_password(password, salt_hex, hash_hex):
    """Constant-time check of a password against a stored salt+hash."""
    _, computed = hash_password(password, bytes.fromhex(salt_hex))
    return hmac.compare_digest(computed, hash_hex)

def get_user(username):
    """Fetch a user row from the DB. Returns None if not found."""
    conn = _get_db()
    row = conn.execute(
        "SELECT username, salt, hash FROM users WHERE username = ?",
        (username,)
    ).fetchone()
    conn.close()
    return dict(row) if row else None

def user_count():
    """Number of registered users."""
    conn = _get_db()
    n = conn.execute("SELECT COUNT(*) as n FROM users").fetchone()['n']
    conn.close()
    return n

def add_user(username, salt_hex, hash_hex):
    """Insert a new user."""
    conn = _get_db()
    conn.execute(
        "INSERT INTO users (username, salt, hash) VALUES (?, ?, ?)",
        (username, salt_hex, hash_hex)
    )
    conn.commit()
    conn.close()

def delete_user(username):
    """Remove a user."""
    conn = _get_db()
    conn.execute("DELETE FROM users WHERE username = ?", (username,))
    conn.commit()
    conn.close()

def clear_all_users():
    """Remove all users (resets auth to first-run state)."""
    conn = _get_db()
    conn.execute("DELETE FROM users")
    conn.commit()
    conn.close()

def get_meta(key, default=None):
    """Read a value from the meta key-value table. Returns default if absent."""
    conn = _get_db()
    row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    conn.close()
    return row['value'] if row else default

def set_meta(key, value):
    """Insert or update a value in the meta key-value table."""
    conn = _get_db()
    conn.execute(
        "INSERT INTO meta (key, value) VALUES (?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, value)
    )
    conn.commit()
    conn.close()

def log_history(url, title, status, files, size_bytes, created_at=None):
    """Insert a row into the download history table.

    created_at: the job's actual start time (ISO string). Falls back to the
    current time when not provided.
    """
    now = datetime.now().isoformat()
    conn = _get_db()
    conn.execute(
        "INSERT INTO history (url, title, status, files, size_bytes, created_at, finished_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (url, title, status, json.dumps(files), size_bytes,
         created_at or now, now)
    )
    conn.commit()
    conn.close()

def get_history(limit=100):
    """Return the most recent download history entries."""
    conn = _get_db()
    rows = conn.execute(
        "SELECT id, url, title, status, files, size_bytes, created_at, finished_at "
        "FROM history ORDER BY id DESC LIMIT ?", (limit,)
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]

def clear_history():
    """Delete all download history rows."""
    conn = _get_db()
    conn.execute("DELETE FROM history")
    conn.commit()
    conn.close()

def auth_enabled():
    """True if credentials are configured (env var or saved user store)."""
    if os.environ.get('SNAG_USER') and os.environ.get('SNAG_PASSWORD'):
        return True
    return user_count() > 0

def check_credentials(username, password):
    """Verify credentials against env vars first, then the user store."""
    env_user = os.environ.get('SNAG_USER')
    env_pass = os.environ.get('SNAG_PASSWORD')
    if env_user and env_pass:
        return hmac.compare_digest(username, env_user) and hmac.compare_digest(password, env_pass)
    entry = get_user(username)
    if not entry:
        # Burn the same CPU time as a real check to prevent timing attacks.
        verify_password(password, '00' * 16, '00' * 64)
        return False
    return verify_password(password, entry['salt'], entry['hash'])

# Simple in-memory rate limiting for auth attempts. The app runs as a single
# process (gunicorn workers=1), so per-process state is sufficient.
AUTH_MAX_ATTEMPTS = 10
AUTH_WINDOW_SECONDS = 300
_auth_attempts = {}   # key -> list of attempt timestamps
_auth_lock = threading.Lock()

def _auth_rate_limited(key):
    """True if `key` made AUTH_MAX_ATTEMPTS attempts within the window."""
    now = time.time()
    with _auth_lock:
        recent = [t for t in _auth_attempts.get(key, [])
                  if now - t < AUTH_WINDOW_SECONDS]
        _auth_attempts[key] = recent
        return len(recent) >= AUTH_MAX_ATTEMPTS

def _auth_record(key):
    """Record one auth attempt for `key`."""
    with _auth_lock:
        _auth_attempts.setdefault(key, []).append(time.time())

def login_required(f):
    """Decorator: require a valid session. 401 for APIs, redirect for pages.

    When no credentials are configured yet (first run), redirects to the
    login page so the user sees the "create account" setup form.
    """
    @wraps(f)
    def wrapper(*args, **kwargs):
        if not auth_enabled():
            if request.path.startswith('/api/'):
                return f(*args, **kwargs)
            return redirect(url_for('login_page'))
        if session.get('authed'):
            return f(*args, **kwargs)
        if request.path.startswith('/api/'):
            return jsonify(success=False, error='unauthorized'), 401
        return redirect(url_for('login_page'))
    return wrapper

# ---------------------------------------------------------------------------
# yt-dlp option lookup tables
# ---------------------------------------------------------------------------

# UI "quality" choice -> yt-dlp format selector.
# We ask for the best video + best audio stream and let yt-dlp merge them.
FORMATS = {
    'best': 'bestvideo+bestaudio/best',
    '1080': 'bestvideo[height<=1080]+bestaudio/best[height<=1080]',
    '720': 'bestvideo[height<=720]+bestaudio/best[height<=720]',
    '480': 'bestvideo[height<=480]+bestaudio/best[height<=480]',
    'audio': 'bestaudio',
    'video': 'bestvideo',
}

# UI "audio bitrate" choice -> yt-dlp --audio-quality value.
# '0' means "highest quality" (VBR), the rest are fixed bitrates.
AUDIO_QUALITY = {'0': '0', '1': '128k', '2': '192k', '3': '256k', '4': '320k'}

# Output formats the user can pick. For video we merge into a single file
# (mp4/webm/mkv/mov); for audio we re-encode to the chosen format.
VIDEO_FORMATS = {'mp4', 'webm', 'mkv', 'mov'}
AUDIO_FORMATS = {'mp3', 'm4a', 'wav', 'ogg', 'flac'}

# Matches common YouTube URL shapes (watch, playlist, channel, user, etc.).
# Used only for YouTube-specific hints (bulk detection in the UI). Any
# http(s) URL is accepted for downloading - yt-dlp supports thousands of
# sites beyond YouTube.
YT_RE = re.compile(
    r'^(https?://)?(www\.|m\.|music\.)?'
    r'(youtube\.com/(watch|playlist|shorts|v|embed|live|channel|user|c|@)'
    r'|youtu\.be/)[^<>"\'\s]+$',
    re.I,
)

# Strict clip-timestamp validation (plain seconds, MM:SS, H:MM:SS).
# Minutes and hours may be any number (yt-dlp accepts 90:00, 1:5, etc.),
# but seconds must be < 60 (plain seconds are capped at 9999).

# Matches the playlist-item picker, e.g. '1,3,5-10' (indices and ranges).
PLAYLIST_ITEMS_RE = re.compile(r'^\d+(?:-\d+)?(?:,\d+(?:-\d+)?)*$')

# Browsers yt-dlp can import cookies from (keep in sync with yt-dlp's list).
COOKIE_BROWSERS = {'chrome', 'firefox', 'edge', 'safari', 'brave', 'chromium', 'vivaldi', 'whale', 'opera', 'samsunginternet', 'qutebrowser', 'falkon', 'shadowfox', 'midori', 'konqueror', 'librewolf', 'waterfox', 'floorp', 'floorpce', 'bat', 'ungoogled-chromium', 'google-chrome', 'brave-browser', 'microsoft-edge', 'tor'}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def is_valid_url(url):
    """Return True if the string is an http(s) URL yt-dlp can fetch.

    yt-dlp supports YouTube plus thousands of other sites, so any http(s)
    link is accepted. Characters that could smuggle markup into pages that
    render the URL (History) are rejected.
    """
    u = (url or '').strip()
    if not u.lower().startswith(('http://', 'https://')):
        return False
    return not any(c in u for c in '<>"\' \n\r\t')


def is_youtube_url(url):
    """Return True if the string looks like a YouTube URL (for UI hints)."""
    return bool(YT_RE.match((url or '').strip()))


def is_valid_time(s):
    """Return True if s is '' or a valid clip timestamp (seconds / MM:SS / H:MM:SS).

    True is returned only when the value parses AND seconds < 60 (and so
    for H:MM:SS the minutes too).
    """
    s = (s or '').strip()
    if not s:
        return True
    if s.isdigit():
        return 0 <= int(s) <= 9999
    parts = s.split(':')
    if len(parts) not in (2, 3):
        return False
    try:
        nums = [int(p) for p in parts]
    except ValueError:
        return False
    if any(n < 0 for n in nums):
        return False
    if len(parts) == 2:
        _, secs = nums
        return secs < 60
    _, minutes, secs = nums
    return minutes < 60 and secs < 60


def is_valid_playlist_items(s):
    """Return True if s is '' or a valid playlist-item picker like '1,3,5-10'."""
    s = (s or '').strip()
    return True if not s else bool(PLAYLIST_ITEMS_RE.match(s))


def is_valid_cookies(s):
    """Return True if s is '' or a recognised browser name for --cookies-from-browser."""
    s = (s or '').strip().lower()
    return True if not s else s in COOKIE_BROWSERS


def is_inside_downloads(path):
    """Return True if the resolved path is strictly inside DOWNLOADS_DIR.

    Uses commonpath() rather than startswith() so a sibling directory named
    e.g. 'downloads-evil' can't slip past a naive prefix check.
    """
    base = os.path.realpath(DOWNLOADS_DIR)
    target = os.path.realpath(path)
    try:
        return os.path.commonpath([base, target]) == base and target != base
    except ValueError:
        return False


def is_bulk(url):
    """
    Return True if the URL points at a collection (playlist, channel or
    user profile) rather than a single video.

    Single-video URLs are the only ones that get the "output template"
    option - bulk downloads always use the default per-file naming.
    """
    u = url.strip().lower()
    return ('/playlist' in u) or ('/channel/' in u) or ('/user/' in u) \
        or ('/c/' in u) or ('/@' in u)


def build_args(url, d, audio_only, audio_format, audio_quality,
               output_format, output_template, resume, fragments, metadata,
               playlist_index='', subtitles=False, sub_langs='en',
               sub_embed=False, trim_start='', trim_end='',
               playlist_items='', cookies='', thumbnails=False):
    """
    Build the full `yt-dlp` command-line argument list for a download.

    Args:
        url:             the URL to download (YouTube or any yt-dlp site)
        d:               the raw request body (has 'type' and 'format')
        audio_only:      True if the user wants audio extraction (mp3, etc.)
        audio_format:    target audio format, e.g. 'mp3'
        audio_quality:   audio quality key into AUDIO_QUALITY (0-4)
        output_format:   target video container, e.g. 'mp4'
        output_template: custom -o template (single downloads only)
        resume:          True to resume/interruptible + skip finished files
        fragments:       number of concurrent fragment downloads (0 = off)
        metadata:        True to embed tags/thumbnail/chapters (off by default)
        playlist_index:  output mode for bulk downloads ('' | 'm3u' | 'mkv' | 'mp4')
        subtitles:       True to download subtitles
        sub_langs:       subtitle language list, e.g. 'en' or 'en,fr' ('all' = every lang)
        sub_embed:       True to embed the subtitles into the media file
        trim_start:      clip start timestamp, e.g. '00:00:30' ('' = off)
        trim_end:        clip end timestamp, e.g. '00:01:15' ('' = off)
        playlist_items:  which playlist items to grab, e.g. '1,3,5-10' ('' = all)
        cookies:         cookie source, e.g. 'chrome' / 'firefox' ('' = off)
        thumbnails:      True to grab only each video's thumbnail (no media)

    Returns:
        list of strings, ready to pass to subprocess.Popen.
    """
    # Pick the audio format (for audio-only) or video container (for video),
    # falling back to sensible defaults if the value isn't recognised.
    if audio_only:
        out_fmt = audio_format if audio_format in AUDIO_FORMATS else 'mp3'
    else:
        out_fmt = output_format if output_format in VIDEO_FORMATS else 'mp4'

    # Bulk = playlist / channel / user profile. Single videos allow a custom
    # output template; bulk downloads always use the default per-file name.
    bulk = d.get('type') == 'bulk' or is_bulk(url)

    # Thumbnail-only mode: grab just each video's thumbnail image, no media.
    # This is the fast way to collect covers for a whole channel/playlist.
    # We skip the normal format selection and let yt-dlp fetch only the thumb.
    if thumbnails:
        # %s = the thumbnail's own extension (jpg/png). Name each file after
        # the video title so a channel's thumbs are easy to tell apart.
        out_path = os.path.join(DOWNLOADS_DIR, '%(title)s.%(ext)s')
        args = ['yt-dlp', '--write-thumbnail', '--skip-download',
                '-o', out_path, '--restrict-filenames']
        if bulk:
            args += ['--yes-playlist']
            if playlist_items:
                args += ['--playlist-items', playlist_items]
        args.append(url)
        return args

    if audio_only:
        # Audio-only: grab the best audio stream and convert to the chosen format.
        fmt = 'bestaudio'
        extra = ['-x', '--audio-format', out_fmt,
                 '--audio-quality', AUDIO_QUALITY.get(str(audio_quality), '192k')]
    else:
        # Video: pick the chosen quality and merge video+audio into a single
        # file of the chosen container.
        quality = FORMATS.get(d.get('format', 'best'), 'best')
        fmt = f'{quality}/best'
        extra = ['--merge-output-format', out_fmt]

    # Output path. Single downloads may use a custom template; bulk and the
    # default both save into downloads/ named by title. A custom template is
    # only honoured if it stays inside the downloads folder - otherwise we
    # fall back to the default so a crafted template can't write elsewhere.
    # Relative templates are resolved against DOWNLOADS_DIR first, so the
    # documented "%(title)s.%(ext)s" works as expected.
    if (not bulk) and output_template:
        if not os.path.isabs(output_template):
            output_template = os.path.join(DOWNLOADS_DIR, output_template)
        if is_inside_downloads(output_template):
            out_path = output_template
        else:
            out_path = os.path.join(DOWNLOADS_DIR, '%(title)s.%(ext)s')
    else:
        out_path = os.path.join(DOWNLOADS_DIR, '%(title)s.%(ext)s')

    # Assemble the base command: yt-dlp -f <fmt> -o <output>
    args = ['yt-dlp', '-f', fmt, '-o', out_path]

    # Always keep filenames safe on every OS (no ':', '/', etc.).
    args += ['--restrict-filenames']

    # Bulk: download every item in the collection.
    if bulk:
        args += ['--yes-playlist']

        # Playlist index - let the user merge a bulk download into one file
        # or write an M3U playlist. Only meaningful for bulk downloads.
        if playlist_index == 'm3u':
            args += ['--playlist-index', 'm3u']
        elif playlist_index in ('mkv', 'mp4'):
            args += ['--playlist-index', playlist_index]

        # Playlist item picker - grab only specific items (e.g. '1,3,5-10').
        if playlist_items:
            args += ['--playlist-items', playlist_items]

    # Metadata embedding - opt-in. Only added when the user asks for it.
    if metadata:
        args += ['--embed-metadata', '--embed-thumbnail', '--embed-chapters']

    # Subtitles - opt-in. Download (and optionally embed) captions.
    if subtitles:
        langs = 'all' if sub_langs in ('', 'all') else sub_langs
        args += ['--write-subs', '--sub-langs', langs]
        if sub_embed:
            args += ['--embed-subs']

    # Clip trimming - download only a [start, end] section of the video.
    # Both ends are optional: 'start', 'end', or 'start-end'.
    if trim_start or trim_end:
        section = f'{trim_start or "0"}-{trim_end or ""}'.strip('-')
        # --download-sections <start-end> grabs just that slice; --force-
        # keyframes-at-cuts gives clean cut points. (There is no bare --trim
        # flag - it would be parsed as --trim-filenames, an integer option.)
        args += ['--download-sections', section, '--force-keyframes-at-cuts']

    # Resume: make downloads interruptible and skip files already on disk.
    if resume:
        args += ['--continue', '--break-on-existing']

    # Multithreaded fragment downloads (DASH/HLS only; 0/None = off).
    if fragments and int(fragments) > 1:
        args += ['-N', str(int(fragments))]

    # Cookies - import from a browser for age-restricted / members-only content.
    if cookies:
        args += ['--cookies-from-browser', cookies]

    args += extra
    args.append(url)
    return args


def parse_progress(line):
    """
    Parse one line of yt-dlp output.

    yt-dlp prints progress like:
        [download]  42.5% of  9.42MiB at 5.72MiB/s ETA 00:01

    Returns the progress percentage for progress lines, or None otherwise.
    """
    m = re.match(r'\[download\]\s+([\d.]+)%', line)
    return float(m.group(1)) if m else None


# Matches the line yt-dlp prints when it starts a new file in a bulk download:
#   [info] Extracting URL: https://...
# Each such line marks the start of a new item, so counting them gives the
# current file index. The item's title is the next bare "[info] <title>" line.
NEW_ITEM_RE = re.compile(r'\[info\]\s+Extracting URL:')
# The lines yt-dlp prints with the file it is about to write:
#   [download] Destination: /path/to/file.f397.mp4
#   [download] Destination: /path/to/file.f251.webm
#   [Merger] Merging formats into "/path/to/file.mp4"
#   [ExtractAudio] Destination: /path/to/file.mp3
# Capturing these lets the UI show the exact file(s) a job produced.
DEST_RE = re.compile(
    r'\[(?:download|ExtractAudio)\]\s+Destination:\s+(.+)$'
    r'|\[Merger\]\s+Merging formats into\s+"(.+)"'
)
# A bare "[info] <title>" line (not a known sub-status message).
INFO_TITLE_RE = re.compile(
    r'^\[info\]\s+'
    r'(?!Extracting URL|Downloading|Starting download|Merging|Destination'
    r'|has already|Writing|Converting|Embedding|Building|Post-processing'
    r'|already|Downloading subtitles)'
    r'[^\[]+$'
)


def run_job(job_id, url, d, audio_only, audio_format, audio_quality,
            output_format, output_template, resume, fragments, metadata,
            playlist_index='', subtitles=False, sub_langs='en',
            sub_embed=False, trim_start='', trim_end='',
            playlist_items='', cookies='', thumbnails=False):
    """
    Run one download in the background (called in its own thread).

    Starts yt-dlp, streams its output line by line, updates the job's
    progress as it goes, and records the final status. On failure the last
    few lines of yt-dlp output are kept in job['error'] so the UI can show
    the real reason the download failed.
    """
    with jobs_lock:
        job = jobs[job_id]
    # Keep a short rolling tail of yt-dlp output to surface on failure.
    tail = []
    # Output files this job has written (paths relative to DOWNLOADS_DIR).
    files = []
    # Bulk-download tracking: how many files we've seen start, the current
    # file's title, and the latest per-file progress (index -> percent).
    file_index = 0          # 1-based count of files that have started
    current_title = None    # title of the file currently downloading
    first_title = None      # title of the first file (used for history)
    file_progress = {}      # file_index -> last seen percent
    try:
        # Start yt-dlp. stderr is merged into stdout so we see everything.
        proc = subprocess.Popen(
            build_args(url, d, audio_only, audio_format, audio_quality,
                       output_format, output_template, resume, fragments,
                       metadata, playlist_index, subtitles, sub_langs,
                       sub_embed, trim_start, trim_end, playlist_items,
                       cookies, thumbnails),
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
        )
        # Expose the process so /api/cancel can terminate it directly (the
        # flag check below only runs when a new output line arrives, which a
        # stalled yt-dlp never produces).
        with jobs_lock:
            job['proc'] = proc
        with jobs_lock:
            already_cancelled = jobs.get(job_id, {}).get('cancelled')
        if already_cancelled:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
            with jobs_lock:
                job['status'], job['message'] = 'cancelled', 'Cancelled by user'
            return

        # Read output line by line (live, as the download happens).
        for line in proc.stdout:
            # If the user hit cancel, stop yt-dlp and stop. terminate() lets
            # yt-dlp clean up (and take its ffmpeg child with it); kill() is
            # the fallback if it ignores the first signal.
            with jobs_lock:
                if jobs.get(job_id, {}).get('cancelled'):
                    proc.terminate()
                    try:
                        proc.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait()
                    with jobs_lock:
                        job['status'], job['message'] = 'cancelled', 'Cancelled by user'
                    return

            line = line.rstrip('\n')
            if line.strip():
                # Keep the last ~15 non-empty lines for error reporting.
                tail.append(line.strip())
                if len(tail) > 15:
                    tail.pop(0)

            # Bulk: a new "Extracting URL" line means a new file has started.
            if NEW_ITEM_RE.search(line):
                file_index += 1
                current_title = None  # the title line follows next

            # Bulk: a bare "[info] <title>" line right after a new item is the
            # file's title. Record it for the current file index.
            if current_title is None and file_index > 0:
                m = INFO_TITLE_RE.match(line)
                if m:
                    current_title = m.group(0)[len('[info] '):].strip()
                    if first_title is None:
                        first_title = current_title

            # Remember the file yt-dlp is writing so the UI can show the
            # exact result after completion. Intermediate files (e.g.
            # .f397.mp4, .f251.webm) are replaced by the final merged/
            # converted file once that line appears.
            m = DEST_RE.search(line)
            if m:
                raw = m.group(1) or m.group(2)
                path = os.path.abspath(raw.strip())
                rel = os.path.relpath(path, DOWNLOADS_DIR)
                # Strip yt-dlp's format suffix (.f397, .f251, etc.) so
                # intermediate streams and the final file share a key.
                base = re.sub(r'\.f\d+$', '', os.path.splitext(os.path.basename(rel))[0])
                files[:] = [f for f in files
                            if re.sub(r'\.f\d+$', '', os.path.splitext(os.path.basename(f))[0]) != base]
                files.append(rel)
                with jobs_lock:
                    job['files'] = list(files)

            # Update progress if this line carries progress info.
            progress = parse_progress(line)
            if progress is not None:
                # Remember this file's latest percent for the bulk list.
                if file_index > 0:
                    file_progress[file_index] = progress
                with jobs_lock:
                    job['progress'] = progress
                    job['message'] = f"Downloading... {progress:.0f}%"
            elif line.strip():
                # Otherwise show the most recent yt-dlp message (truncated).
                with jobs_lock:
                    job['message'] = line.strip()[-120:]

            # Publish bulk progress so the UI can show "file 1, file 2, ...".
            if file_index > 0:
                with jobs_lock:
                    job['file_index'] = file_index
                    if current_title:
                        job['current_file'] = current_title
                    job['file_progress'] = dict(file_progress)

        # yt-dlp finished. Decide success vs failure from its exit code.
        proc.wait()
        # A cancel that landed after the last output line (or came from the
        # cancel route directly) must win over the exit code: a terminated
        # process exits non-zero, which would otherwise be recorded as an error.
        with jobs_lock:
            cancelled = jobs.get(job_id, {}).get('cancelled')
        if cancelled:
            with jobs_lock:
                job['status'], job['message'] = 'cancelled', 'Cancelled by user'
        elif proc.returncode == 0:
            with jobs_lock:
                job['status'] = 'completed'
                job['progress'] = 100
                job['message'] = 'Download completed!'
        else:
            with jobs_lock:
                job['status'] = 'error'
                job['progress'] = job.get('progress', 0)
                # Surface the real yt-dlp error (the meaningful lines are usually
                # near the end: ERROR: ..., unable to download, etc.).
                job['message'] = 'Download failed'
                job['error'] = '\n'.join(tail[-10:])

    except FileNotFoundError:
        # The yt-dlp executable isn't on PATH.
        with jobs_lock:
            job['status'], job['message'] = 'error', 'yt-dlp not found. Install it first.'
            job['error'] = 'The yt-dlp executable is not on your PATH.'
    except Exception as e:
        # Any other unexpected failure.
        with jobs_lock:
            job['status'], job['message'] = 'error', str(e)
            job['error'] = str(e)
    finally:
        # Mark the job finished but keep it in the table for FINISHED_JOB_TTL
        # seconds so a late or re-attached poll can still read its final
        # status (a refresh or page change right at completion would otherwise
        # race the cleanup and see "Job not found"). prune_finished_jobs()
        # drops it once the window has passed.
        with jobs_lock:
            job['finished_at'] = time.time()
        # Record this job in the persistent download history.
        try:
            status = job.get('status', 'error')
            files = job.get('files', [])
            # Sum up the sizes of the files this job produced.
            total_size = 0
            for f in files:
                p = os.path.join(DOWNLOADS_DIR, f)
                if os.path.isfile(p):
                    total_size += os.path.getsize(p)
            # Prefer the first file's title: for bulk downloads current_file
            # is the LAST started file, which mislabels the history entry.
            log_history(url, first_title or job.get('current_file') or '',
                        status, files, total_size, job.get('started_at'))
        except Exception:
            pass  # never let a history write break the job


def prune_finished_jobs():
    """Drop finished/cancelled jobs that are older than FINISHED_JOB_TTL.

    Called on every status poll AND by the background reaper thread below, so
    the in-memory table is pruned even when no polls happen (e.g. the browser
    tab was closed right after a job finished). Running jobs (no 'finished_at')
    are left alone.
    """
    now = time.time()
    with jobs_lock:
        stale = [jid for jid, j in jobs.items()
                 if j.get('finished_at') and now - j['finished_at'] > FINISHED_JOB_TTL]
        for jid in stale:
            jobs.pop(jid, None)


def _job_reaper():
    """Background thread: prune finished jobs every 60s.

    The table only grows by one entry per download; this daemon thread keeps
    it from growing without bound even when nobody polls status.
    """
    while True:
        time.sleep(60)
        try:
            prune_finished_jobs()
        except Exception:
            pass  # never let the reaper kill the process


threading.Thread(target=_job_reaper, daemon=True, name='snag-job-reaper').start()


def _queue_dispatcher():
    """Start queued jobs as running slots free up (checked every second).

    Queued jobs carry status 'queued'; the dispatcher flips them to 'running'
    and spawns run_job in its own thread. Cancelled or vanished jobs are
    skipped so a cancelled request never starts downloading.
    """
    while True:
        time.sleep(1)
        try:
            with jobs_lock:
                active = sum(1 for j in jobs.values() if j.get('status') == 'running')
                if active >= MAX_CONCURRENT or not job_queue:
                    continue
                job_id, args = job_queue.pop(0)
                job = jobs.get(job_id)
                if job is None or job.get('cancelled') or job.get('finished_at'):
                    continue
                job['status'] = 'running'
                job['message'] = 'Starting download...'
            threading.Thread(target=run_job, args=args, daemon=True,
                             name=f'snag-job-{job_id[:8]}').start()
        except Exception:
            pass  # never let the dispatcher kill the process


threading.Thread(target=_queue_dispatcher, daemon=True, name='snag-job-queue').start()


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------

@app.route('/api/auth-status')
def auth_status():
    """Tell the login page whether to show setup or sign-in."""
    return jsonify(
        auth_enabled=auth_enabled(),
        needs_setup=not auth_enabled(),
        authed=bool(session.get('authed')),
    )


@app.route('/login')
def login_page():
    """Serve the login / first-setup page."""
    if session.get('authed'):
        return redirect(url_for('index'))
    return send_from_directory(app.static_folder, 'login.html')


@app.route('/api/setup', methods=['POST'])
def api_setup():
    """First-run: create the initial account. Only works when no users exist."""
    if auth_enabled():
        return jsonify(success=False, error='account already exists'), 400
    key = request.remote_addr or 'unknown'
    if _auth_rate_limited(key):
        return jsonify(success=False,
                       error='Too many attempts. Try again in a few minutes.'), 429
    d = request.get_json(silent=True) or {}
    username = (d.get('username') or '').strip()
    password = d.get('password') or ''
    if not username or not password:
        return jsonify(success=False, error='username and password required'), 400
    if len(password) < 8:
        return jsonify(success=False, error='password must be at least 8 characters'), 400
    salt, h = hash_password(password)
    add_user(username, salt, h)
    _auth_record(key)
    session['authed'] = True
    session['user'] = username
    session.permanent = True
    return jsonify(success=True)


@app.route('/api/login', methods=['POST'])
def api_login():
    """Verify credentials and start a session."""
    key = request.remote_addr or 'unknown'
    if _auth_rate_limited(key):
        return jsonify(success=False,
                       error='Too many attempts. Try again in a few minutes.'), 429
    d = request.get_json(silent=True) or {}
    username = (d.get('username') or '').strip()
    password = d.get('password') or ''
    if not username or not password:
        return jsonify(success=False, error='username and password required'), 400
    if not check_credentials(username, password):
        _auth_record(key)
        return jsonify(success=False, error='invalid credentials'), 401
    session['authed'] = True
    session['user'] = username
    session.permanent = True
    return jsonify(success=True)


@app.route('/api/logout', methods=['POST'])
def api_logout():
    """End the current session."""
    session.clear()
    return jsonify(success=True)


@app.route('/')
@login_required
def index():
    """Serve the main UI page."""
    return send_from_directory(app.static_folder, 'index.html')


@app.route('/docs')
@login_required
def docs():
    """Serve the in-app API documentation page."""
    return send_from_directory(app.static_folder, 'docs.html')


@app.route('/settings')
@login_required
def settings():
    """Serve the settings page (theme options)."""
    return send_from_directory(app.static_folder, 'settings.html')


@app.route('/downloads')
@login_required
def downloads_page():
    """Serve the downloads page (file manager)."""
    return send_from_directory(app.static_folder, 'downloads.html')


@app.route('/history')
@login_required
def history_page():
    """Serve the download history page."""
    return send_from_directory(app.static_folder, 'history.html')


@app.route('/summarize')
@login_required
def summarize_page():
    """Serve the YouTube -> transcript -> AI summary page."""
    return send_from_directory(app.static_folder, 'summarize.html')


# ---------------------------------------------------------------------------
# AI summarize (YouTube -> transcript -> AI article)
# ---------------------------------------------------------------------------
#
# The pipeline is two plain scripts in the yt_summarize/ folder, run as
# subprocesses (no hardcoded endpoint / port / key anywhere):
#   - yt-transcribe.py  : YouTube URL -> transcript markdown
#   - summarize.py      : transcript + system prompt -> AI article
#
# All endpoint / model / key values come from the user's saved settings
# (stored in the meta table). Local AI is encouraged, but any OpenAI-
# compatible endpoint (including a cloud one) works.

# Folder holding the two pipeline scripts (run as subprocesses).
YT_SUMMARIZE_DIR = os.path.join(BASE, 'yt_summarize')
YT_TRANSCRIBE_SCRIPT = os.path.join(YT_SUMMARIZE_DIR, 'yt-transcribe.py')
SUMMARIZE_SCRIPT = os.path.join(YT_SUMMARIZE_DIR, 'summarize.py')

# Hard cap on how long a single subprocess may run (30 min).
AI_SUBPROCESS_TIMEOUT = 1800

# Per-video cap when fetching a transcript inside a collection (playlist /
# channel). A video that has no captions should fail fast, but a couple of
# videos occasionally hang on the transcript API - we don't want one stuck
# video to consume the full 30-min budget and stall the whole collection.
# 90s is plenty for a normal transcript fetch.
AI_PER_VIDEO_TIMEOUT = 90

# How many collection videos to fetch transcripts for in parallel.
AI_TRANSCRIPT_WORKERS = 4

# The AI settings keys (stored in the meta table) and their defaults.
# The endpoint intentionally has NO default - the user must configure it.
# ai_system_prompt and ai_setup_done are managed separately (see below).
AI_SETTINGS = {
    'ai_endpoint': '',
    'ai_model': '',
    'ai_api_key': '',
    'ai_temperature': '0.4',
    'ai_timeout': '300',
    'ai_langs': 'en',
    'ai_timestamps': '1',          # '1' = include timestamps, '0' = plain
}

# A basic, self-explanatory default system prompt. Seeded into the DB on first
# start so the user always has an editable prompt; they can change it any time
# from Settings (or the Summarize page). Stored in the meta table, not a file.
DEFAULT_AI_SYSTEM_PROMPT = (
    "You are a careful summarizer. You are given the transcript of a YouTube "
    "video (or a playlist / channel of videos). Turn it into a clean, "
    "well-structured Markdown article for a reader who wants the substance "
    "without watching.\n"
    "\n"
    "Follow these rules exactly:\n"
    "- Start with a single H1 title that captures the topic.\n"
    "- Then a short '## Summary' section: 3-6 sentences capturing the main idea.\n"
    "- Then a '## Key Points' section: a bulleted list of the most important "
    "takeaways.\n"
    "- Then one or more '## ' sections that break the content down in detail, "
    "in the order it appears. Use H3 (###) sub-sections where it helps.\n"
    "- End with a '## Takeaway' section: 1-3 sentences on what matters most.\n"
    "\n"
    "Write in clear, neutral prose. Do not invent facts that are not in the "
    "transcript. If the transcript covers multiple videos, cover each one and "
    "label them. Output Markdown only - no commentary about these instructions."
)


def _seed_ai_defaults():
    """Seed the AI system prompt (and setup flag) into the DB on first start."""
    if get_meta('ai_system_prompt') is None:
        set_meta('ai_system_prompt', DEFAULT_AI_SYSTEM_PROMPT)
    if get_meta('ai_setup_done') is None:
        set_meta('ai_setup_done', '0')


_seed_ai_defaults()


def get_ai_settings():
    """Return the current AI settings, falling back to defaults for missing keys."""
    out = {}
    for key, default in AI_SETTINGS.items():
        out[key] = get_meta(key, default)
    # The system prompt is stored separately (seeded on startup, editable).
    out['ai_system_prompt'] = get_meta('ai_system_prompt', DEFAULT_AI_SYSTEM_PROMPT)
    return out


def save_ai_settings(d):
    """Persist the provided AI settings (only the known keys + system prompt)."""
    for key in AI_SETTINGS:
        if key in d:
            set_meta(key, str(d[key]).strip())
    if 'ai_system_prompt' in d:
        set_meta('ai_system_prompt', str(d['ai_system_prompt']))


def _ai_headers(api_key=''):
    """Build request headers for the AI endpoint (Bearer auth only when a key is set)."""
    headers = {'Content-Type': 'application/json'}
    if api_key:
        headers['Authorization'] = f'Bearer {api_key}'
    return headers


def _clean_ansi(s):
    """Strip ANSI color codes from subprocess output."""
    return re.sub(r'\x1b\[[0-9;]*m', '', s or '')


@app.route('/api/ai/settings', methods=['GET', 'POST'])
@login_required
def ai_settings():
    """Read (GET) or update (POST) the AI summarize settings."""
    if request.method == 'POST':
        d = request.get_json(silent=True) or {}
        save_ai_settings(d)
        # Saving real settings counts as having done the (optional) setup.
        if (d.get('ai_endpoint') or '').strip():
            set_meta('ai_setup_done', '1')
        return jsonify(success=True, settings=get_ai_settings())
    return jsonify(
        success=True,
        settings=get_ai_settings(),
        has_endpoint=bool((get_meta('ai_endpoint', '') or '').strip()),
        setup_done=get_meta('ai_setup_done', '0') == '1',
    )


@app.route('/api/ai/setup-done', methods=['POST'])
@login_required
def ai_setup_done():
    """Mark the one-time AI setup prompt as handled (skipped or completed)."""
    set_meta('ai_setup_done', '1')
    return jsonify(success=True)


@app.route('/api/ai/models', methods=['GET'])
@login_required
def ai_models():
    """List the models available at the configured (or requested) endpoint."""
    endpoint = (request.args.get('endpoint') or get_meta('ai_endpoint', '')).strip()
    if not endpoint:
        return jsonify(success=False, error='No endpoint configured. Set it in Settings.', models=[])
    endpoint, endpoint_err = _validate_ai_endpoint(endpoint)
    if endpoint_err:
        return jsonify(success=False, error=endpoint_err, models=[])
    api_key = get_meta('ai_api_key', '')
    try:
        base = endpoint.rstrip('/')
        r = requests.get(base + '/models', headers=_ai_headers(api_key), timeout=15)
        # Local servers often serve the OpenAI API under /v1 - if the
        # endpoint is missing the prefix the first request 404s, so retry
        # once with it.
        if r.status_code == 404 and not base.endswith('/v1'):
            r = requests.get(base + '/v1/models',
                             headers=_ai_headers(api_key), timeout=15)
        r.raise_for_status()
        data = r.json()
        models = sorted({m.get('id') for m in data.get('data', []) if m.get('id')})
        return jsonify(success=True, models=models)
    except Exception as e:
        return jsonify(success=False, error=str(e), models=[])


def _enumerate_videos(url):
    """
    List the video ids (+ titles) under a playlist / channel / user URL.

    Uses `yt-dlp -J --flat-playlist` (fast, no per-item formats). Returns a
    list of {'id', 'title'} dicts, or raises on failure.
    """
    cmd = ['yt-dlp', '-J', '--flat-playlist', url]
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          text=True, timeout=120)
    if proc.returncode != 0:
        raise RuntimeError((proc.stderr or 'Could not read this URL').strip()[-300:])
    data = json.loads(proc.stdout)
    out = []
    for e in (data.get('entries') or []):
        vid = e.get('id')
        if not vid:
            continue
        out.append({'id': vid, 'title': e.get('title') or vid})
    return out


@app.route('/api/ai/transcript', methods=['POST'])
@login_required
def ai_transcript():
    """
    Fetch a transcript by running yt-transcribe.py.

    Accepts a single video, or a playlist / channel / user URL. For collections
    it enumerates the videos (via yt-dlp) and fetches each transcript,
    combining them into one Markdown document. `count` limits how many videos
    are fetched (blank/0 = all). `timestamps` toggles the timestamped section.
    """
    d = request.get_json(silent=True) or {}
    url = (d.get('url') or '').strip()
    if not url:
        return jsonify(success=False, error='Missing URL'), 400

    # Decide single video vs collection.
    collection = is_bulk(url)
    # 'timestamps' arrives as a JSON boolean from the UI (or a '1'/'0'
    # string from hand-crafted requests). Handle both - note that
    # str(False) == 'False' would never match '0', so booleans need a
    # dedicated branch.
    ts = d.get('timestamps')
    if ts is None:
        ts = get_meta('ai_timestamps', '1')
    if isinstance(ts, bool):
        timestamps = ts
    else:
        timestamps = str(ts).strip().lower() not in ('0', 'false', 'no', 'off')

    langs_raw = (d.get('languages') or get_meta('ai_langs', 'en')).strip()
    langs = [x.strip() for x in re.split(r'[,\s]+', langs_raw) if x.strip()] or ['en']

    # Optional cap on how many videos to fetch (blank/0 = all).
    count = 0
    try:
        count = int(d.get('count') or 0)
    except (TypeError, ValueError):
        count = 0

    tmpdir = tempfile.mkdtemp(prefix='snag_ai_')
    try:
        # --- Single video -------------------------------------------------
        if not collection:
            out_file = os.path.join(tmpdir, 'transcript.md')
            cmd = [sys.executable, YT_TRANSCRIBE_SCRIPT, url, '-o', out_file, '-l', *langs]
            if not timestamps:
                cmd.append('--no-timestamps')
            proc = _run_transcribe(cmd)
            if proc is _NO_SCRIPT:
                return jsonify(success=False, error='yt-transcribe.py not found'), 500
            if proc is None:
                return jsonify(success=False,
                               error=f'Transcript fetch timed out after {AI_SUBPROCESS_TIMEOUT}s'), 500
            if proc.returncode != 0 or not os.path.isfile(out_file):
                err = _clean_ansi(proc.stderr) or _clean_ansi(proc.stdout) or 'transcript fetch failed'
                return jsonify(success=False, error=err.strip()[-1200:]), 500
            text = open(out_file, encoding='utf-8').read()
            m = re.search(r'\*\*Video ID:\*\*\s*`([^`]+)`', text)
            return jsonify(success=True, transcript=text,
                           video_id=m.group(1) if m else '', count=1)

        # --- Collection (playlist / channel / user) -----------------------
        try:
            videos = _enumerate_videos(url)
        except subprocess.TimeoutExpired:
            return jsonify(success=False, error='Timed out reading this URL'), 500
        except FileNotFoundError:
            return jsonify(success=False, error='yt-dlp not found. Install it first.'), 500
        except Exception as e:
            return jsonify(success=False, error=str(e)[:300]), 400

        if not videos:
            return jsonify(success=False, error='No videos found at that URL'), 400
        # A hard cap on how many videos we fetch per collection, so a huge
        # playlist can't stall the request thread (and the whole app, by
        # holding a thread) indefinitely. Users must pass an explicit count.
        if count > MAX_COLLECTION_VIDEOS:
            return jsonify(success=False,
                           error=f'Too many videos ({len(videos)} available). Fetch at most {MAX_COLLECTION_VIDEOS} per collection (pass an explicit count).'), 400
        if count > 0:
            videos = videos[:count]
        elif len(videos) > MAX_COLLECTION_VIDEOS:
            return jsonify(success=False,
                           error=f'Too many videos ({len(videos)}). Pass an explicit count of at most {MAX_COLLECTION_VIDEOS}.'), 400

        # Fetch each video's transcript in parallel (4 workers), skipping any
        # that have no captions (or that time out / fail) so one bad video
        # never blocks the rest. Results are reassembled in original order.
        def _fetch_one(v):
            vfile = os.path.join(tmpdir, f"v_{v['id']}.md")
            cmd = [sys.executable, YT_TRANSCRIBE_SCRIPT, v['id'], '-o', vfile, '-l', *langs]
            if not timestamps:
                cmd.append('--no-timestamps')
            proc = _run_transcribe(cmd, timeout=AI_PER_VIDEO_TIMEOUT)
            if proc is _NO_SCRIPT:
                return ('noscript', None)
            if proc is None or proc.returncode != 0 or not os.path.isfile(vfile):
                # No captions, unavailable, or hung - mark as skipped.
                return ('skip', None)
            body = open(vfile, encoding='utf-8').read()
            # Drop the per-video header block (the "# YouTube Transcript" block
            # up to and including the first '---') so the combined doc stays
            # clean; keep the transcript body (timestamped + continuous).
            if '---' in body:
                body = body.split('---', 1)[1].strip()
            return ('ok', f"## {v['title']}\n\n{body}\n")

        with ThreadPoolExecutor(max_workers=AI_TRANSCRIPT_WORKERS) as ex:
            results = list(ex.map(_fetch_one, videos))

        # A missing script is a hard error - surface it immediately.
        if any(r[0] == 'noscript' for r in results):
            return jsonify(success=False, error='yt-transcribe.py not found'), 500

        sections = [r[1] for r in results if r[0] == 'ok']
        skipped = sum(1 for r in results if r[0] == 'skip')
        done = len(sections)

        if not sections:
            return jsonify(success=False,
                           error=f'No transcripts found ({skipped} video(s) had no captions).'), 400

        header = [
            "# Combined Transcript",
            "",
            f"- **Source:** {url}",
            f"- **Videos included:** {done}",
            f"- **Skipped (no captions):** {skipped}",
            f"- **Languages:** {', '.join(langs)}",
            f"- **Extracted on:** {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
            "",
            "---",
            "",
        ]
        combined = "\n".join(header) + "\n\n".join(sections)
        return jsonify(success=True, transcript=combined, count=done, skipped=skipped)
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


# Sentinel returned by _run_transcribe when the script is missing.
_NO_SCRIPT = object()


def _run_transcribe(cmd, timeout=AI_SUBPROCESS_TIMEOUT):
    """
    Run a yt-transcribe.py command.
    Returns a CompletedProcess, or the _NO_SCRIPT sentinel if the script is
    missing, or None on timeout.
    """
    try:
        return subprocess.run(cmd, cwd=YT_SUMMARIZE_DIR,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return None
    except FileNotFoundError:
        return _NO_SCRIPT


@app.route('/api/ai/summarize', methods=['POST'])
@login_required
def ai_summarize():
    """Summarize a transcript by running summarize.py against the configured endpoint."""
    d = request.get_json(silent=True) or {}
    transcript = (d.get('transcript') or '').strip()
    if not transcript:
        return jsonify(success=False, error='Empty transcript'), 400

    settings = get_ai_settings()
    endpoint = (d.get('endpoint') or settings['ai_endpoint']).strip()
    if not endpoint:
        return jsonify(success=False, error='No endpoint configured. Set it in Settings.'), 400
    endpoint, endpoint_err = _validate_ai_endpoint(endpoint)
    if endpoint_err:
        return jsonify(success=False, error=endpoint_err), 400
    model = (d.get('model') or settings['ai_model']).strip()
    if not model:
        return jsonify(success=False, error='No model selected. Pick one or set it in Settings.'), 400

    api_key = settings['ai_api_key']
    # Coerce user-supplied values instead of crashing on a bad one.
    try:
        timeout = int(d.get('timeout', settings['ai_timeout']) or 300)
    except (TypeError, ValueError):
        timeout = 300
    timeout = max(10, min(timeout, AI_SUBPROCESS_TIMEOUT))
    try:
        temperature = float(d.get('temperature', settings['ai_temperature']) or 0.4)
    except (TypeError, ValueError):
        temperature = 0.4
    temperature = max(0.0, min(temperature, 2.0))
    # System prompt comes from the DB (editable in Settings), not a file.
    system_prompt = (d.get('system_prompt') or settings['ai_system_prompt']
                     or DEFAULT_AI_SYSTEM_PROMPT)

    tmpdir = tempfile.mkdtemp(prefix='snag_ai_')
    try:
        transcript_file = os.path.join(tmpdir, 'transcript.md')
        output_file = os.path.join(tmpdir, 'summary.md')
        with open(transcript_file, 'w', encoding='utf-8') as f:
            f.write(transcript)

        cmd = [
            sys.executable, SUMMARIZE_SCRIPT,
            transcript_file,
            '--system-prompt', system_prompt,
            '--endpoint', endpoint,
            '--model', model,
            '--output', output_file,
            '--timeout', str(timeout),
            '--temperature', str(temperature),
            '--api-key', api_key,
        ]
        try:
            proc = subprocess.run(cmd, cwd=YT_SUMMARIZE_DIR,
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                  text=True, timeout=timeout + 120)
        except subprocess.TimeoutExpired:
            return jsonify(success=False,
                           error=f'Summarize timed out after {timeout + 120}s'), 500
        except FileNotFoundError:
            return jsonify(success=False, error='summarize.py not found'), 500

        if proc.returncode != 0 or not os.path.isfile(output_file):
            err = _clean_ansi(proc.stderr) or _clean_ansi(proc.stdout) or 'summarize failed'
            return jsonify(success=False, error=err.strip()[-1800:]), 500

        article = open(output_file, encoding='utf-8').read()
        return jsonify(success=True, article=article)
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


@app.route('/api/validate', methods=['POST'])
@login_required
def validate():
    """Check whether the submitted string is a usable download URL."""
    url = (request.get_json(silent=True) or {}).get('url', '').strip()
    return jsonify(valid=is_valid_url(url), url=url, bulk=is_bulk(url),
                   youtube=is_youtube_url(url))


@app.route('/api/download', methods=['POST'])
@login_required
def download():
    """
    Start a download.

    Validates the URL, enforces the concurrency limit, registers a new job,
    kicks off a background thread to run yt-dlp, and returns the job id.
    """
    d = request.get_json(silent=True) or {}
    url = d.get('url', '').strip()

    # Reject anything that isn't an http(s) URL.
    if not is_valid_url(url):
        return jsonify(success=False, error='Invalid URL (must start with http:// or https://)'), 400

    # Resolve and validate every user-supplied value before they reach yt-dlp.
    url_type = str(d.get('type', 'video') or 'video').strip().lower()
    audio_only = _as_bool(d.get('audio_only')) or url_type == 'mp3'
    fragments = _safe_int(d.get('fragments'), 0, 0, 16)
    audio_quality = _safe_int(d.get('audio_quality'), 2, 0, 4)
    if str(audio_quality) not in AUDIO_QUALITY:
        audio_quality = 2

    # Reject malformed user-supplied values before they reach yt-dlp.
    if not (is_valid_time(d.get('trim_start', '')) and is_valid_time(d.get('trim_end', ''))):
        return jsonify(success=False, error='Invalid clip start/end (use seconds, MM:SS or HH:MM:SS)'), 400
    if not is_valid_playlist_items(d.get('playlist_items', '')):
        return jsonify(success=False, error='Invalid playlist items (use e.g. 1,3,5-10)'), 400
    if not is_valid_cookies(d.get('cookies', '')):
        return jsonify(success=False, error='Invalid cookie browser (e.g. chrome, firefox, edge)'), 400

    # Register the job under the lock and queue it. The dispatcher thread
    # starts it immediately when a slot is free, or as soon as one frees up
    # if MAX_CONCURRENT is already reached — so no request is ever rejected
    # for being "too early" (only a full queue gets a 429).
    args = (url, d,
            audio_only,
            str(d.get('audio_format', 'mp3') or 'mp3'),
            audio_quality,
            str(d.get('output_format', 'mp4') or 'mp4'),
            str(d.get('output_template', '') or ''),
            _as_bool(d.get('resume'), True),
            fragments,
            _as_bool(d.get('metadata')),
            str(d.get('playlist_index', '') or ''),
            _as_bool(d.get('subtitles')),
            str(d.get('sub_langs', 'en') or 'en'),
            _as_bool(d.get('sub_embed')),
            str(d.get('trim_start', '') or ''),
            str(d.get('trim_end', '') or ''),
            str(d.get('playlist_items', '') or ''),
            str(d.get('cookies', '') or ''),
            _as_bool(d.get('thumbnails')))
    with jobs_lock:
        if len(job_queue) >= MAX_QUEUE:
            return jsonify(success=False, error='Download queue is full, try again shortly'), 429
        job_id = uuid.uuid4().hex
        jobs[job_id] = {
            'id': job_id,
            'url': url,
            'status': 'queued',
            'progress': 0,
            'message': 'Waiting for a free slot...',
            'started_at': datetime.now().isoformat(),
            'cancelled': False,
        }
        job_queue.append((job_id, (job_id,) + args))

    return jsonify(success=True, job_id=job_id)


@app.route('/api/status/<job_id>')
@login_required
def status(job_id):
    """Return the current progress/status of a job (polled by the browser)."""
    prune_finished_jobs()
    job = jobs.get(job_id)
    if not job:
        return jsonify(success=False, error='Job not found'), 404
    return jsonify(success=True, job=job)


@app.route('/api/cancel/<job_id>', methods=['POST'])
@login_required
def cancel(job_id):
    """Flag a running job and stop its yt-dlp process immediately.

    The worker thread only notices the flag when a new output line arrives,
    so a stalled process (network hang, frozen ffmpeg) would otherwise ignore
    the cancel indefinitely. Terminating here unblocks it right away; the
    worker's post-loop check records the final 'cancelled' status.
    """
    with jobs_lock:
        job = jobs.get(job_id)
        if not job:
            return jsonify(success=False, error='Job not found'), 404
        job['cancelled'] = True
        proc = job.get('proc')
        if proc is None and job.get('status') == 'queued':
            # Queued job: cancel it now so it never starts, and mark it
            # finished so the reaper prunes it and the UI stops polling.
            job['status'] = 'cancelled'
            job['message'] = 'Cancelled by user'
            job['finished_at'] = time.time()
    if proc is not None and proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()
    return jsonify(success=True, job_id=job_id)


@app.route('/api/downloads')
@login_required
def list_downloads():
    """List all files currently in the downloads folder (with sizes + mtime)."""
    files = []
    for root, _, names in os.walk(DOWNLOADS_DIR):
        for name in names:
            path = os.path.join(root, name)
            try:
                st = os.stat(path)
            except OSError:
                continue  # file was deleted between walk and stat - skip it
            files.append({
                'name': os.path.relpath(path, DOWNLOADS_DIR),
                'size': st.st_size,
                'mtime': st.st_mtime,
            })
    return jsonify(success=True, downloads=files)


@app.route('/api/preview', methods=['POST', 'GET'])
@login_required
def preview():
    """
    Show what's available for a URL before downloading.

    Runs `yt-dlp -J` (no download) and returns the title plus the distinct
    video resolutions and audio codecs yt-dlp can see.

    - Single video: full format list is available, so we report the real
      resolutions and codecs.
    - Collection (playlist / channel / user): we use --flat-playlist so it is
      fast; entries don't carry per-item formats, so we report the item count
      and the collection title instead.
    """
    url = (request.get_json(silent=True) or {}).get('url', '').strip() \
        or (request.args.get('url', '') or '').strip()
    if not url:
        return jsonify(success=False, error='No URL provided'), 400
    if not is_valid_url(url):
        return jsonify(success=False, error='Invalid URL (must start with http:// or https://)'), 400

    # Enforce the preview concurrency limit (each preview spawns a yt-dlp
    # process, so an unbounded number of them would be a cheap DoS).
    global previews_active
    with previews_lock:
        if previews_active >= MAX_PREVIEWS:
            return jsonify(success=False, error='Too many previews running, try again shortly'), 429
        previews_active += 1

    # Collections are large; read them flat (fast, no per-item formats).
    # Single videos get the full (slower) format dump.
    flat = is_bulk(url)
    cmd = ['yt-dlp', '-J', url] + (['--flat-playlist'] if flat else [])

    # Wrap everything after the counter is taken so it is always released,
    # even when we return early on an error.
    try:
        try:
            # stderr goes to its own pipe (discarded) so stdout stays pure JSON -
            # yt-dlp writes warnings to stderr and merging them would break parsing.
            proc = subprocess.run(
                cmd,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                timeout=90,
            )
        except subprocess.TimeoutExpired:
            return jsonify(success=False, error='Timed out reading this URL'), 400
        except FileNotFoundError:
            return jsonify(success=False, error='yt-dlp not found. Install it first.'), 500
        except Exception as e:
            return jsonify(success=False, error=f'Could not read this URL: {e}'), 500

        if proc.returncode != 0:
            # yt-dlp printed the real reason to stderr - surface it.
            return jsonify(success=False, error=(proc.stderr or 'Could not read this URL').strip()[-300:]), 400

        try:
            data = json.loads(proc.stdout)
        except json.JSONDecodeError:
            return jsonify(success=False, error='Could not parse this URL'), 400
        if not data:
            return jsonify(success=False, error='Could not read this URL'), 400

        # Collect the distinct resolutions and audio codecs we can offer.
        heights, formats = set(), set()
        entries = data.get('entries') or []
        # For a single video the top-level object holds the formats; for a flat
        # collection the entries hold them (usually empty).
        nodes = [data] if not entries else entries
        for e in nodes:
            for f in (e.get('formats') or []):
                if f.get('height'):
                    heights.add(int(f['height']))
                if f.get('acodec') not in (None, 'none'):
                    formats.add(f['acodec'])

        return jsonify(
            success=True,
            title=data.get('title', ''),
            count=len(entries) or 1,
            bulk=flat,
            heights=sorted(heights, reverse=True),
            formats=sorted(formats),
        )
    finally:
        # Release the preview slot no matter how we got here.
        with previews_lock:
            previews_active -= 1


@app.route('/downloads/<path:name>')
@login_required
def download_file(name):
    """Serve a finished file from the downloads folder.

    Streams the file in chunks so large downloads don't hold a thread for
    the entire transfer or load the whole file into memory.
    """
    # Block access to the .config/ folder (auth data) even if it somehow
    # ends up inside DOWNLOADS_DIR.
    if name.startswith('.config') or '/.config/' in name:
        return jsonify(success=False, error='File not found'), 404
    try:
        response = send_from_directory(DOWNLOADS_DIR, name, as_attachment=True)
        # Prevent reverse proxies (nginx, etc.) from buffering the entire
        # response before forwarding it to the client.
        response.headers['X-Accel-Buffering'] = 'no'
        return response
    except Exception:
        return jsonify(success=False, error='File not found'), 404


@app.route('/api/delete/<path:name>', methods=['POST'])
@login_required
def delete_file(name):
    """Delete a file from the downloads folder."""
    # Block deletion of the .config/ folder (auth data).
    if name.startswith('.config') or '/.config/' in name:
        return jsonify(success=False, error='Invalid path'), 400
    # Resolve the real path and make sure it's strictly inside DOWNLOADS_DIR
    # so a crafted name can't delete files elsewhere on disk.
    target = os.path.realpath(os.path.join(DOWNLOADS_DIR, name))
    if not is_inside_downloads(target):
        return jsonify(success=False, error='Invalid path'), 400
    if os.path.isfile(target):
        os.remove(target)
        return jsonify(success=True)
    return jsonify(success=False, error='File not found'), 404


@app.route('/api/history')
@login_required
def api_history():
    """Return the download history (most recent first)."""
    return jsonify(success=True, history=get_history())


@app.route('/api/history/clear', methods=['POST'])
@login_required
def api_history_clear():
    """Delete all download history entries."""
    clear_history()
    return jsonify(success=True)


@app.route('/api/auth/clear', methods=['POST'])
@login_required
def api_auth_clear():
    """Delete all stored credentials (resets to first-run state)."""
    clear_all_users()
    session.clear()
    return jsonify(success=True)


@app.route('/health')
def health():
    """Liveness probe: reports that the app is up and how many jobs are running."""
    # Finished jobs linger in the table for FINISHED_JOB_TTL (so a late poll
    # can still read their status), so count only the ones still running.
    with jobs_lock:
        running = sum(1 for j in jobs.values() if not j.get('finished_at'))
    return jsonify(
        status='ok',
        app='snag',
        time=datetime.now().isoformat(),
        uptime_seconds=round(time.time() - STARTED_AT, 1),
        active_jobs=running,
    )


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

if __name__ == '__main__':
    # Local development only. In production, run with Gunicorn instead:
    #   gunicorn -c gunicorn.conf.py snag:app
    # (This block is skipped when Gunicorn imports the module.)
    port = int(os.environ.get('PORT', 6909))
    print(f"Snag -> http://localhost:{port}")
    app.run(host='0.0.0.0', port=port, debug=False)
