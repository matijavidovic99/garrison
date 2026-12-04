"""Founder console: requests, portfolios, scoring, Risk Files, data and alerts. Password-protected."""
import csv
import hmac
import io
import json
import os
import secrets
import time
from functools import wraps

from flask import (Blueprint, Response, abort, current_app, flash, g, redirect, render_template, request,
                   send_file, session, url_for)

from . import db, importer, jobs, notify, riskfile, sample_data, scoring

bp = Blueprint("console", __name__, url_prefix="/console")
_fails = {}


def _cfg():
    return current_app.config["GARRISON"]


def login_required(fn):
    @wraps(fn)
    def wrapper(*a, **kw):
        if not session.get("admin"):
            return redirect(url_for("console.login", next=request.path))
        return fn(*a, **kw)
    return wrapper


@bp.before_request
def _csrf():
    if request.method == "POST" and request.endpoint != "console.login":
        token = request.form.get("csrf") or request.headers.get("X-CSRF")
        if not token or not hmac.compare_digest(token, session.get("csrf", "")):
            abort(400, "Form expired. Go back, reload the page and try again.")


@bp.app_context_processor
def _inject():
    if not request.path.startswith("/console"):
        return {}
    if "csrf" not in session:
        session["csrf"] = secrets.token_urlsafe(24)
    return {"csrf": session.get("csrf"), "data_source": _source_safe()}


def _source_safe():
    try:
        return db.data_source(g.db)
    except Exception:
        return "none"


# ---------------------------------------------------------------------------------------- auth

@bp.route("/login", methods=["GET", "POST"])
def login():
    cfg = _cfg()
    error = None
    if request.method == "POST":
        ip = request.headers.get("X-Forwarded-For", request.remote_addr or "")
        n, first = _fails.get(ip, (0, time.time()))
        if time.time() - first > 900:
            n, first = 0, time.time()
        if n >= 8:
            error = "Too many attempts. Wait 15 minutes."
        elif not cfg.ADMIN_PASSWORD:
            error = "ADMIN_PASSWORD is not set on the server."
        elif hmac.compare_digest(request.form.get("password", ""), cfg.ADMIN_PASSWORD):
            _fails.pop(ip, None)
            session.clear()
            session.permanent = True
            session["admin"] = True
            session["csrf"] = secrets.token_urlsafe(24)
            nxt = request.args.get("next") or url_for("console.dashboard")
            if not nxt.startswith("/console"):
                nxt = url_for("console.dashboard")
            return redirect(nxt)
        else:
            _fails[ip] = (n + 1, first)
            error = "Wrong password."
    return render_template("admin/login.html", error=error)


@bp.post("/logout")
def logout():
    session.clear()
    return redirect(url_for("console.login"))


# ---------------------------------------------------------------------------------------- dashboard

@bp.get("/")
@login_required
def dashboard():
    c = g.db
    stats = {
        "new_requests": c.execute("SELECT COUNT(*) FROM requests WHERE status = 'new'").fetchone()[0],
        "portfolios": c.execute("SELECT COUNT(*) FROM portfolios").fetchone()[0],
        "sites": c.execute("SELECT COUNT(*) FROM sites").fetchone()[0],
        "incidents": c.execute("SELECT COUNT(*) FROM incidents").fetchone()[0],
        "alerts_7d": c.execute("SELECT COUNT(*) FROM alerts WHERE created_at >= datetime('now','-7 days')").fetchone()[0],
    }
    requests_ = c.execute("SELECT * FROM requests ORDER BY id DESC LIMIT 5").fetchall()
    alerts = c.execute("SELECT a.*, s.ref, s.name, s.portfolio_id FROM alerts a JOIN sites s ON s.id = a.site_id"
                       " ORDER BY a.id DESC LIMIT 8").fetchall()
    return render_template("admin/dashboard.html", stats=stats, requests=requests_, alerts=alerts,
                           last_ingest=db.get_setting(c, "acled_last_ingest_at"),
                           last_nightly=db.get_setting(c, "nightly_last_at"),
                           cfg=_cfg())


# ---------------------------------------------------------------------------------------- requests

@bp.get("/requests")
@login_required
def requests_list():
    rows = g.db.execute("SELECT * FROM requests ORDER BY CASE status WHEN 'new' THEN 0 ELSE 1 END, id DESC").fetchall()
    return render_template("admin/requests.html", rows=rows)


@bp.post("/requests/<int:rid>/score")
@login_required
def request_score(rid):
    c = g.db
    r = c.execute("SELECT * FROM requests WHERE id = ?", (rid,)).fetchone() or abort(404)
    if r["portfolio_id"]:
        return redirect(url_for("console.portfolio", pid=r["portfolio_id"]))
    cur = c.execute("INSERT INTO portfolios(name, client, prepared_for, contact_email, kind, created_at)"
                    " VALUES(?,?,?,?,?,?)",
                    (f"Site score — {r['address'][:80]}", None, r["email"], r["email"], "free_score", db.now_iso()))
    pid = cur.lastrowid
    importer.add_sites(c, pid, [{
        "ref": "S01", "name": None, "address": r["address"], "country": None, "lat": None, "lon": None,
        "asset_type": r["asset_type"] or "other", "tiv": None, "bi": None, "headcount": None,
        "visibility": "medium", "near_sensitive": 0, "symbolic": 0, "controls_declared": None}])
    c.execute("UPDATE requests SET portfolio_id = ?, status = 'scored' WHERE id = ?", (pid, rid))
    c.commit()
    done, failed = importer.geocode_missing(c, pid, _cfg())
    if failed:
        flash("Could not locate that address automatically. Add coordinates on the site page, then score.", "warn")
    else:
        scoring.rescore_portfolio(c, pid)
        flash("Located and scored. Check the result, then generate the Risk File.", "ok")
    return redirect(url_for("console.portfolio", pid=pid))


@bp.post("/requests/<int:rid>/status")
@login_required
def request_status(rid):
    status = request.form.get("status")
    if status not in ("new", "scored", "sent", "rejected"):
        abort(400)
    g.db.execute("UPDATE requests SET status = ? WHERE id = ?", (status, rid))
    g.db.commit()
    return redirect(url_for("console.requests_list"))


# ---------------------------------------------------------------------------------------- portfolios

def _portfolio_rows(pid):
    out = []
    for s in g.db.execute("SELECT * FROM sites WHERE portfolio_id = ? ORDER BY id", (pid,)).fetchall():
        sc = scoring.latest_score(g.db, s["id"])
        out.append({"site": s, "score": sc})
    return out


@bp.get("/portfolios")
@login_required
def portfolios():
    rows = g.db.execute(
        "SELECT p.*, (SELECT COUNT(*) FROM sites s WHERE s.portfolio_id = p.id) AS n_sites FROM portfolios p"
        " ORDER BY p.id DESC").fetchall()
    return render_template("admin/portfolios.html", rows=rows)


@bp.post("/portfolios")
@login_required
def portfolio_create():
    name = (request.form.get("name") or "").strip()
    if not name:
        flash("Give the portfolio a name.", "warn")
        return redirect(url_for("console.portfolios"))
    cur = g.db.execute("INSERT INTO portfolios(name, client, prepared_for, contact_email, kind, created_at)"
                       " VALUES(?,?,?,?,?,?)",
                       (name, request.form.get("client") or None, request.form.get("prepared_for") or None,
                        request.form.get("contact_email") or None, "portfolio", db.now_iso()))
    g.db.commit()
    return redirect(url_for("console.portfolio", pid=cur.lastrowid))


@bp.get("/portfolios/<int:pid>")
@login_required
def portfolio(pid):
    pf = g.db.execute("SELECT * FROM portfolios WHERE id = ?", (pid,)).fetchone() or abort(404)
    rows = sorted(_portfolio_rows(pid), key=lambda r: (r["score"] is None, -(r["score"]["idx"] if r["score"] else 0)))
    files = g.db.execute("SELECT * FROM riskfiles WHERE portfolio_id = ? ORDER BY id DESC", (pid,)).fetchall()
    map_points = [{"ref": r["site"]["ref"], "name": r["site"]["name"] or r["site"]["address"] or "",
                   "lat": r["site"]["lat"], "lon": r["site"]["lon"],
                   "idx": r["score"]["idx"] if r["score"] else None,
                   "band": r["score"]["details"]["band"] if r["score"] else None,
                   "url": url_for("console.site", sid=r["site"]["id"])}
                  for r in rows if r["site"]["lat"] is not None]
    return render_template("admin/portfolio.html", pf=pf, rows=rows, files=files,
                           map_points=json.dumps(map_points), asset_types=importer.ASSET_TYPES)


@bp.post("/portfolios/<int:pid>/edit")
@login_required
def portfolio_edit(pid):
    g.db.execute("UPDATE portfolios SET name = ?, client = ?, prepared_for = ?, contact_email = ? WHERE id = ?",
                 ((request.form.get("name") or "Untitled").strip(), request.form.get("client") or None,
                  request.form.get("prepared_for") or None, request.form.get("contact_email") or None, pid))
    g.db.commit()
    flash("Saved.", "ok")
    return redirect(url_for("console.portfolio", pid=pid))


@bp.post("/portfolios/<int:pid>/delete")
@login_required
def portfolio_delete(pid):
    for f in g.db.execute("SELECT pdf_path, csv_path FROM riskfiles WHERE portfolio_id = ?", (pid,)).fetchall():
        for path in (f["pdf_path"], f["csv_path"]):
            if path and os.path.exists(path):
                os.remove(path)
    g.db.execute("UPDATE requests SET portfolio_id = NULL WHERE portfolio_id = ?", (pid,))
    g.db.execute("DELETE FROM portfolios WHERE id = ?", (pid,))
    g.db.commit()
    flash("Portfolio deleted.", "ok")
    return redirect(url_for("console.portfolios"))


@bp.post("/portfolios/<int:pid>/upload")
@login_required
def portfolio_upload(pid):
    f = request.files.get("file")
    if not f or not f.filename:
        flash("Choose a CSV or Excel file.", "warn")
        return redirect(url_for("console.portfolio", pid=pid))
    try:
        rows = importer.read_rows(f.filename, f.read())
    except Exception as e:
        flash(f"Could not read that file: {e}", "warn")
        return redirect(url_for("console.portfolio", pid=pid))
    n = importer.add_sites(g.db, pid, rows)
    flash(f"Added {n} site(s). Locate any without coordinates, then score.", "ok")
    return redirect(url_for("console.portfolio", pid=pid))


@bp.post("/portfolios/<int:pid>/sites")
@login_required
def site_add(pid):
    form = request.form
    row = {
        "ref": form.get("ref") or None, "name": form.get("name") or None, "address": form.get("address") or None,
        "country": form.get("country") or None,
        "lat": importer._num(form.get("lat")), "lon": importer._num(form.get("lon")),
        "asset_type": importer.normalise_asset_type(form.get("asset_type")),
        "tiv": importer._num(form.get("tiv")), "bi": importer._num(form.get("bi")),
        "headcount": int(importer._num(form.get("headcount"))) if importer._num(form.get("headcount")) else None,
        "visibility": form.get("visibility") or "medium", "near_sensitive": 1 if form.get("near_sensitive") else 0,
        "symbolic": 1 if form.get("symbolic") else 0, "controls_declared": form.get("controls_declared") or None,
    }
    if not row["ref"]:
        n = g.db.execute("SELECT COUNT(*) FROM sites WHERE portfolio_id = ?", (pid,)).fetchone()[0]
        row["ref"] = f"S{n + 1:02d}"
    if not row["address"] and (row["lat"] is None or row["lon"] is None):
        flash("A site needs an address, or both latitude and longitude.", "warn")
        return redirect(url_for("console.portfolio", pid=pid))
    importer.add_sites(g.db, pid, [row])
    flash("Site added.", "ok")
    return redirect(url_for("console.portfolio", pid=pid))


@bp.post("/portfolios/<int:pid>/geocode")
@login_required
def portfolio_geocode(pid):
    done, failed = importer.geocode_missing(g.db, pid, _cfg())
    msg = f"Located {done} site(s)."
    if failed:
        msg += f" Could not locate: {', '.join(failed)}. Add their coordinates by hand."
    flash(msg, "warn" if failed else "ok")
    return redirect(url_for("console.portfolio", pid=pid))


@bp.post("/portfolios/<int:pid>/score")
@login_required
def portfolio_score(pid):
    missing = g.db.execute("SELECT COUNT(*) FROM sites WHERE portfolio_id = ? AND lat IS NULL", (pid,)).fetchone()[0]
    res = scoring.rescore_portfolio(g.db, pid)
    msg = f"Scored {len(res)} site(s)."
    if missing:
        msg += f" {missing} site(s) skipped: no coordinates yet."
    if db.data_source(g.db) in ("sample", "mixed"):
        msg += " Scores use SAMPLE data."
    flash(msg, "warn" if missing else "ok")
    return redirect(url_for("console.portfolio", pid=pid))


@bp.post("/portfolios/<int:pid>/riskfile")
@login_required
def portfolio_riskfile(pid):
    try:
        riskfile.build(g.db, pid, os.path.join(_cfg().FILES_DIR, "riskfiles"))
        flash("Risk File generated. Open the PDF and check it before sending.", "ok")
    except ValueError as e:
        flash(str(e), "warn")
    return redirect(url_for("console.portfolio", pid=pid))


@bp.get("/portfolios/<int:pid>/export.csv")
@login_required
def portfolio_export(pid):
    rows = _portfolio_rows(pid)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(importer.TEMPLATE_COLUMNS + ["index", "band"])
    for r in rows:
        s, sc = r["site"], r["score"]
        w.writerow([s["ref"], s["name"], s["address"], s["country"], s["lat"], s["lon"], s["asset_type"], s["tiv"],
                    s["bi"], s["headcount"], s["visibility"], s["near_sensitive"], s["symbolic"], s["controls_declared"],
                    sc["idx"] if sc else "", sc["details"]["band"] if sc else ""])
    return Response(buf.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": f"attachment; filename=portfolio-{pid}.csv"})


# ---------------------------------------------------------------------------------------- sites

@bp.get("/sites/<int:sid>")
@login_required
def site(sid):
    s = g.db.execute("SELECT * FROM sites WHERE id = ?", (sid,)).fetchone() or abort(404)
    pf = g.db.execute("SELECT * FROM portfolios WHERE id = ?", (s["portfolio_id"],)).fetchone()
    sc = scoring.latest_score(g.db, sid)
    history = g.db.execute("SELECT computed_at, idx, data_source FROM scores WHERE site_id = ? ORDER BY id DESC LIMIT 12",
                           (sid,)).fetchall()
    points = json.dumps(sc["details"]["threat"]["points"][:200]) if sc else "[]"
    return render_template("admin/site.html", s=s, pf=pf, sc=sc, history=history, points=points,
                           asset_types=importer.ASSET_TYPES)


@bp.post("/sites/<int:sid>")
@login_required
def site_update(sid):
    s = g.db.execute("SELECT * FROM sites WHERE id = ?", (sid,)).fetchone() or abort(404)
    f = request.form
    lat, lon = importer._num(f.get("lat")), importer._num(f.get("lon"))
    moved = (lat != s["lat"] or lon != s["lon"])
    g.db.execute(
        "UPDATE sites SET ref=?, name=?, address=?, country=?, lat=?, lon=?, asset_type=?, tiv=?, bi=?, headcount=?,"
        " visibility=?, near_sensitive=?, symbolic=?, controls_declared=?, geocode_note=? WHERE id=?",
        (f.get("ref") or s["ref"], f.get("name") or None, f.get("address") or None, f.get("country") or None, lat, lon,
         importer.normalise_asset_type(f.get("asset_type")), importer._num(f.get("tiv")), importer._num(f.get("bi")),
         int(importer._num(f.get("headcount"))) if importer._num(f.get("headcount")) else None,
         f.get("visibility") if f.get("visibility") in ("low", "medium", "high") else "medium",
         1 if f.get("near_sensitive") else 0, 1 if f.get("symbolic") else 0, f.get("controls_declared") or None,
         None if moved else s["geocode_note"], sid))
    g.db.commit()
    if lat is not None and lon is not None:
        scoring.rescore_portfolio(g.db, s["portfolio_id"])
        flash("Saved and re-scored.", "ok")
    else:
        flash("Saved. Add coordinates to score this site.", "warn")
    return redirect(url_for("console.site", sid=sid))


@bp.post("/sites/<int:sid>/delete")
@login_required
def site_delete(sid):
    s = g.db.execute("SELECT portfolio_id FROM sites WHERE id = ?", (sid,)).fetchone() or abort(404)
    g.db.execute("DELETE FROM sites WHERE id = ?", (sid,))
    g.db.commit()
    flash("Site deleted.", "ok")
    return redirect(url_for("console.portfolio", pid=s["portfolio_id"]))


# ---------------------------------------------------------------------------------------- risk files

def _riskfile(fid):
    return g.db.execute("SELECT * FROM riskfiles WHERE id = ?", (fid,)).fetchone() or abort(404)


def _safe_path(path):
    root = os.path.realpath(_cfg().FILES_DIR)
    real = os.path.realpath(path or "")
    if not real.startswith(root + os.sep) or not os.path.exists(real):
        abort(404)
    return real


@bp.get("/riskfiles/<int:fid>.pdf")
@login_required
def riskfile_pdf(fid):
    f = _riskfile(fid)
    return send_file(_safe_path(f["pdf_path"]), mimetype="application/pdf",
                     download_name=f"Garrison-Risk-File-{f['portfolio_id']}-{fid}.pdf")


@bp.get("/riskfiles/<int:fid>.csv")
@login_required
def riskfile_csv(fid):
    f = _riskfile(fid)
    return send_file(_safe_path(f["csv_path"]), mimetype="text/csv", as_attachment=True,
                     download_name=f"Garrison-Risk-File-{f['portfolio_id']}-{fid}-data.csv")


@bp.post("/riskfiles/<int:fid>/send")
@login_required
def riskfile_send(fid):
    f = _riskfile(fid)
    cfg = _cfg()
    to = (request.form.get("to") or "").strip()
    if f["data_source"] in ("sample", "mixed", "none"):
        flash("This file was built on sample data. It cannot be sent to anyone.", "warn")
        return redirect(url_for("console.portfolio", pid=f["portfolio_id"]))
    if not request.form.get("checked"):
        flash("Tick the box to confirm you have read the file before sending.", "warn")
        return redirect(url_for("console.portfolio", pid=f["portfolio_id"]))
    if "@" not in to:
        flash("Enter the recipient's email.", "warn")
        return redirect(url_for("console.portfolio", pid=f["portfolio_id"]))
    if not cfg.smtp_configured:
        flash("Email sending is not set up yet (SMTP). Download the files and send them from your mailbox.", "warn")
        return redirect(url_for("console.portfolio", pid=f["portfolio_id"]))
    pf = g.db.execute("SELECT * FROM portfolios WHERE id = ?", (f["portfolio_id"],)).fetchone()
    body = (request.form.get("message") or "").strip() or (
        "Hello,\n\nAttached is the Garrison Risk File you requested, with its data annex.\n\n"
        "The Index scores political violence, terrorism and civil-unrest exposure on evidence; the method and sources "
        "are set out at the end of the file. It is information, not insurance advice.\n\n"
        "Reply to this email with any questions.\n\nMatija Vidovic\nGarrison Special Risks")
    with open(_safe_path(f["pdf_path"]), "rb") as fh:
        pdf = fh.read()
    with open(_safe_path(f["csv_path"]), "rb") as fh:
        data = fh.read()
    notify.send(cfg, to, f"Garrison Risk File: {pf['name']}", body,
                attachments=[("Garrison-Risk-File.pdf", pdf, "application/pdf"),
                             ("Garrison-Risk-File-data.csv", data, "text/csv")])
    g.db.execute("UPDATE riskfiles SET approved_at = ?, sent_to = ?, sent_at = ? WHERE id = ?",
                 (db.now_iso(), to, db.now_iso(), fid))
    g.db.execute("UPDATE requests SET status = 'sent' WHERE portfolio_id = ?", (f["portfolio_id"],))
    g.db.commit()
    flash(f"Sent to {to}.", "ok")
    return redirect(url_for("console.portfolio", pid=f["portfolio_id"]))


# ---------------------------------------------------------------------------------------- data

@bp.get("/data")
@login_required
def data():
    c = g.db
    by_country = c.execute("SELECT country, source, COUNT(*) n, MAX(event_date) latest FROM incidents"
                           " GROUP BY country, source ORDER BY n DESC").fetchall()
    juris = c.execute("SELECT * FROM jurisdiction ORDER BY country").fetchall()
    return render_template("admin/data.html", by_country=by_country, juris=juris, cfg=_cfg(),
                           job=db.get_setting(c, "job_status"),
                           last_ingest=db.get_setting(c, "acled_last_ingest_at"),
                           last_count=db.get_setting(c, "acled_last_ingest_count"),
                           last_nightly=db.get_setting(c, "nightly_last_summary"))


@bp.post("/data/ingest")
@login_required
def data_ingest():
    cfg = _cfg()
    if not cfg.acled_configured:
        flash("ACLED_EMAIL and ACLED_PASSWORD are not set on the server.", "warn")
    elif jobs.run_in_background(cfg, "ingest"):
        flash("ACLED download started. Refresh this page in a few minutes.", "ok")
    else:
        flash("A job is already running.", "warn")
    return redirect(url_for("console.data"))


@bp.post("/data/nightly")
@login_required
def data_nightly():
    if jobs.run_in_background(_cfg(), "nightly"):
        flash("Nightly run started: download, re-score, alerts. Refresh in a few minutes.", "ok")
    else:
        flash("A job is already running.", "warn")
    return redirect(url_for("console.data"))


@bp.post("/data/sample")
@login_required
def data_sample():
    try:
        n = sample_data.load(g.db)
        flash(f"Loaded {n} synthetic incidents. Everything built on them is marked SAMPLE and cannot be sent.", "ok")
    except RuntimeError as e:
        flash(str(e), "warn")
    return redirect(url_for("console.data"))


@bp.post("/data/sample/clear")
@login_required
def data_sample_clear():
    n = g.db.execute("DELETE FROM incidents WHERE source = 'sample'").rowcount
    g.db.commit()
    flash(f"Removed {n} sample incidents.", "ok")
    return redirect(url_for("console.data"))


@bp.post("/data/jurisdiction")
@login_required
def data_jurisdiction():
    f = request.files.get("file")
    source = (request.form.get("source") or "stability percentile").strip()[:80]
    if not f or not f.filename:
        flash("Choose a CSV with columns: country, percentile.", "warn")
        return redirect(url_for("console.data"))
    text = f.read().decode("utf-8-sig", errors="replace")
    reader = csv.DictReader(io.StringIO(text))
    n = 0
    for row in reader:
        keys = {k.strip().lower(): v for k, v in row.items() if k}
        country = (keys.get("country") or "").strip()
        pct = importer._num(keys.get("percentile") or keys.get("stability_percentile"))
        if country and pct is not None and 0 <= pct <= 100:
            g.db.execute("INSERT OR REPLACE INTO jurisdiction(country, stability_percentile, source, updated_at)"
                         " VALUES(?,?,?,?)", (country, pct, source, db.now_iso()))
            n += 1
    g.db.commit()
    flash(f"Loaded stability percentiles for {n} countries. Re-score portfolios to apply them.", "ok")
    return redirect(url_for("console.data"))


@bp.get("/template.csv")
@login_required
def template():
    return Response(importer.template_csv(), mimetype="text/csv",
                    headers={"Content-Disposition": "attachment; filename=garrison-schedule-template.csv"})


# ---------------------------------------------------------------------------------------- alerts

@bp.get("/alerts")
@login_required
def alerts():
    rows = g.db.execute("SELECT a.*, s.ref, s.name, s.address, s.portfolio_id, p.name AS pname FROM alerts a"
                        " JOIN sites s ON s.id = a.site_id JOIN portfolios p ON p.id = s.portfolio_id"
                        " ORDER BY a.id DESC LIMIT 300").fetchall()
    return render_template("admin/alerts.html", rows=rows)
