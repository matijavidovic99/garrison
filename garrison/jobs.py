"""The nightly job: pull new incidents, re-score every site, raise alerts, email a digest to the founder.

Alerts go to the founder first, never straight to clients, so every message a client sees has been read
by a person.
"""
import json
import threading
import traceback
from datetime import date, timedelta

from . import acled, db, notify, scoring
from .geo import haversine_km, bbox

SCORE_MOVE = 5.0          # points
NEARBY_KM = 5.0
NEARBY_MIN_SEVERITY = 0.5


def _alerts_for_new_incidents(conn, since_iso, site):
    lat0, lat1, lon0, lon1 = bbox(site["lat"], site["lon"], NEARBY_KM)
    recent = (date.today() - timedelta(days=30)).isoformat()
    rows = conn.execute(
        "SELECT event_date, event_type, sub_event_type, lat, lon, fatalities FROM incidents"
        " WHERE ingested_at > ? AND event_date >= ? AND lat BETWEEN ? AND ? AND lon BETWEEN ? AND ?",
        (since_iso, recent, lat0, lat1, lon0, lon1)).fetchall()
    out = []
    for r in rows:
        sev = scoring.severity(r["event_type"], r["sub_event_type"])
        if sev < NEARBY_MIN_SEVERITY:
            continue
        d = haversine_km(site["lat"], site["lon"], r["lat"], r["lon"])
        if d <= NEARBY_KM:
            out.append(f"{r['sub_event_type'] or r['event_type']} on {r['event_date']}, {d:.1f} km away"
                       + (f", {r['fatalities']} fatalities" if r["fatalities"] else ""))
    return out


def nightly(conn, config, log=print, client=None):
    started = db.now_iso()
    last_run = db.get_setting(conn, "nightly_last_at", "1970-01-01T00:00:00+00:00")
    summary = {"started": started, "ingested": None, "sites_scored": 0, "alerts": 0, "errors": []}

    if config.acled_configured or client is not None:
        try:
            summary["ingested"] = acled.ingest(conn, config, client=client, log=log)
        except Exception as e:  # keep going: re-scoring on yesterday's data beats nothing
            summary["errors"].append(f"ACLED ingest failed: {e}")
            log(traceback.format_exc())
    else:
        log("ACLED not configured; skipping ingest.")

    digest = []
    for pf in conn.execute("SELECT id, name FROM portfolios").fetchall():
        results = scoring.rescore_portfolio(conn, pf["id"])
        summary["sites_scored"] += len(results)
        for site_id, res in results.items():
            site = dict(conn.execute("SELECT * FROM sites WHERE id = ?", (site_id,)).fetchone())
            prev = scoring.previous_score(conn, site_id)
            label = f"{pf['name']} / {site['ref'] or site_id} {site['name'] or site['address'] or ''}".strip()
            if prev and abs(res["index"] - prev["idx"]) >= SCORE_MOVE:
                msg = f"Index moved {prev['idx']:.0f} -> {res['index']:.0f} ({res['band']})"
                conn.execute("INSERT INTO alerts(site_id, created_at, kind, message) VALUES(?,?,?,?)",
                             (site_id, db.now_iso(), "score_move", msg))
                digest.append(f"{label}: {msg}")
            for line in _alerts_for_new_incidents(conn, last_run, site):
                conn.execute("INSERT INTO alerts(site_id, created_at, kind, message) VALUES(?,?,?,?)",
                             (site_id, db.now_iso(), "incident_nearby", line))
                digest.append(f"{label}: {line}")
    conn.commit()
    summary["alerts"] = len(digest)

    if digest or summary["errors"]:
        body = "Garrison nightly run\n\n"
        if summary["errors"]:
            body += "ERRORS\n" + "\n".join(summary["errors"]) + "\n\n"
        body += "ALERTS (review before telling any client)\n" + ("\n".join(digest) if digest else "None") + "\n"
        try:
            notify.send(config, config.ADMIN_EMAIL, f"Garrison: {len(digest)} alert(s) tonight", body)
            conn.execute("UPDATE alerts SET notified_at = ? WHERE notified_at IS NULL", (db.now_iso(),))
            conn.commit()
        except Exception as e:
            summary["errors"].append(f"Digest email failed: {e}")

    db.set_setting(conn, "nightly_last_at", started)
    db.set_setting(conn, "nightly_last_summary", summary)
    return summary


_lock = threading.Lock()


def run_in_background(config, target_name):
    """Run 'nightly' or 'ingest' in a thread with its own database connection. Returns False if busy."""
    if not _lock.acquire(blocking=False):
        return False

    def work():
        conn = db.connect(config.DATABASE_PATH)
        lines = []
        try:
            db.set_setting(conn, "job_status", {"job": target_name, "state": "running", "at": db.now_iso()})
            if target_name == "ingest":
                n = acled.ingest(conn, config, log=lines.append)
                result = {"ingested": n}
            else:
                result = nightly(conn, config, log=lines.append)
            db.set_setting(conn, "job_status", {"job": target_name, "state": "done", "at": db.now_iso(),
                                                "result": json.loads(json.dumps(result, default=str)),
                                                "log": lines[-30:]})
        except Exception as e:
            db.set_setting(conn, "job_status", {"job": target_name, "state": "failed", "at": db.now_iso(),
                                                "error": str(e), "log": lines[-30:]})
        finally:
            conn.close()
            _lock.release()

    threading.Thread(target=work, daemon=True).start()
    return True


def start_scheduler(config, hour_utc=2):
    """Run the nightly job once a day at about `hour_utc`, inside the web process. No external cron needed.

    Safe with one web worker (the default in the Procfile). Checks every 10 minutes.
    """
    import time as _time
    from datetime import datetime, timezone

    def loop():
        while True:
            try:
                now = datetime.now(timezone.utc)
                conn = db.connect(config.DATABASE_PATH)
                last = db.get_setting(conn, "nightly_last_at")
                conn.close()
                due = now.hour >= hour_utc and (not last or last[:10] < now.date().isoformat())
                if due:
                    run_in_background(config, "nightly")
            except Exception:
                traceback.print_exc()
            _time.sleep(600)

    threading.Thread(target=loop, daemon=True, name="garrison-scheduler").start()
