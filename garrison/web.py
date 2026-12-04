"""Public website and the free-score intake endpoint."""
import hmac
import re
import time
from collections import defaultdict, deque

from flask import Blueprint, current_app, g, jsonify, render_template, request

from . import db, jobs, notify
from .importer import normalise_asset_type

bp = Blueprint("public", __name__)

EMAIL_RE = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")
_hits = defaultdict(deque)
LIMIT_PER_HOUR = 5


def _cfg():
    return current_app.config["GARRISON"]


def _client_ip():
    fwd = request.headers.get("X-Forwarded-For", "")
    return (fwd.split(",")[0].strip() if fwd else request.remote_addr) or "unknown"


def _rate_limited(ip):
    now = time.time()
    q = _hits[ip]
    while q and now - q[0] > 3600:
        q.popleft()
    if len(q) >= LIMIT_PER_HOUR:
        return True
    q.append(now)
    return False


@bp.get("/")
def home():
    return render_template("site_index.html")


@bp.get("/healthz")
def health():
    return {"ok": True}


@bp.post("/api/score-request")
def score_request():
    data = request.get_json(silent=True) or request.form
    # Honeypot: real people never see or fill this field.
    if (data.get("company_website") or "").strip():
        return jsonify(ok=True)
    address = " ".join((data.get("address") or "").split())[:300]
    asset_type = normalise_asset_type(data.get("type") or data.get("asset_type"))
    email = (data.get("email") or "").strip()[:200]
    if not address or not EMAIL_RE.match(email):
        return jsonify(ok=False, error="Please add an address and a valid email."), 400
    ip = _client_ip()
    if _rate_limited(ip):
        return jsonify(ok=False, error="Too many requests. Please email office@garrisonspecialrisks.com."), 429

    g.db.execute("INSERT INTO requests(created_at, address, asset_type, email, status, ip) VALUES(?,?,?,?,?,?)",
                 (db.now_iso(), address, asset_type, email, "new", ip))
    g.db.commit()
    cfg = _cfg()
    try:
        notify.send(cfg, cfg.ADMIN_EMAIL, "New free site score request",
                    f"Address: {address}\nAsset type: {asset_type}\nEmail: {email}\n\n"
                    f"Review it in the console: {cfg.PUBLIC_URL}/console/requests")
    except Exception:
        current_app.logger.exception("Could not send request notification")
    return jsonify(ok=True)


@bp.post("/cron/nightly")
def cron_nightly():
    cfg = _cfg()
    token = request.args.get("token") or request.headers.get("X-Cron-Token")
    if not cfg.CRON_TOKEN or not token or not hmac.compare_digest(token, cfg.CRON_TOKEN):
        return jsonify(ok=False), 403
    started = jobs.run_in_background(cfg, "nightly")
    return jsonify(ok=True, started=started), 202
