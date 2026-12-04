import os
from datetime import date

from garrison import importer, sample_data
from tests.conftest import login


def test_public_site_and_assets(client):
    r = client.get("/")
    assert r.status_code == 200 and b"scored on" in r.data
    for page in ("/terms.html", "/private-clients.html"):
        assert client.get(page).status_code == 200
    assert client.get("/styles.css").status_code == 200
    assert client.get("/privacy.html").status_code == 200
    assert "Set-Cookie" not in r.headers  # no cookies for public visitors


def test_score_request_validation_and_storage(client, conn):
    assert client.post("/api/score-request", json={"address": "", "email": "x"}).status_code == 400
    r = client.post("/api/score-request", json={"address": "Ermou 10, Athens", "type": "Retail", "email": "a@b.co"})
    assert r.get_json()["ok"]
    row = conn.execute("SELECT * FROM requests").fetchone()
    assert row["address"] == "Ermou 10, Athens" and row["asset_type"] == "retail"


def test_honeypot_drops_bots(client, conn):
    client.post("/api/score-request", json={"address": "x", "email": "a@b.co", "company_website": "spam"})
    assert conn.execute("SELECT COUNT(*) FROM requests").fetchone()[0] == 0


def test_console_requires_login(client):
    r = client.get("/console/")
    assert r.status_code == 302 and "/console/login" in r.headers["Location"]
    assert client.post("/console/login", data={"password": "wrong"}).status_code == 200


def test_csrf_enforced(client):
    login(client)
    assert client.post("/console/portfolios", data={"name": "x"}).status_code == 400


def test_full_flow_request_to_riskfile(client, conn, monkeypatch, cfg):
    sample_data.load(conn, today=date.today())
    monkeypatch.setattr(importer, "geocode", lambda c, q, config, session=None: (37.9768, 23.7290, "Greece", "Ermou, Athens"))
    client.post("/api/score-request", json={"address": "Ermou 10, Athens", "type": "Retail", "email": "a@b.co"})
    csrf = login(client)
    for path in ("/console/", "/console/requests", "/console/portfolios", "/console/data", "/console/alerts"):
        assert client.get(path).status_code == 200, path

    r = client.post("/console/requests/1/score", data={"csrf": csrf})
    assert r.status_code == 302
    pid = conn.execute("SELECT portfolio_id FROM requests WHERE id = 1").fetchone()[0]
    assert pid
    assert conn.execute("SELECT COUNT(*) FROM scores").fetchone()[0] == 1
    assert client.get(f"/console/portfolios/{pid}").status_code == 200
    sid = conn.execute("SELECT id FROM sites WHERE portfolio_id = ?", (pid,)).fetchone()[0]
    assert client.get(f"/console/sites/{sid}").status_code == 200

    r = client.post(f"/console/portfolios/{pid}/riskfile", data={"csrf": csrf})
    assert r.status_code == 302
    f = conn.execute("SELECT * FROM riskfiles").fetchone()
    assert f["data_source"] == "sample" and os.path.exists(f["pdf_path"])
    pdf = client.get(f"/console/riskfiles/{f['id']}.pdf")
    assert pdf.status_code == 200 and pdf.data[:4] == b"%PDF"

    # Sample-data files can never be sent
    client.post(f"/console/riskfiles/{f['id']}/send", data={"csrf": csrf, "to": "a@b.co", "checked": "1"})
    assert conn.execute("SELECT sent_at FROM riskfiles WHERE id = ?", (f["id"],)).fetchone()[0] is None


def test_upload_and_score_portfolio(client, conn):
    sample_data.load(conn, today=date.today())
    csrf = login(client)
    client.post("/console/portfolios", data={"csrf": csrf, "name": "Test PV schedule"})
    pid = conn.execute("SELECT id FROM portfolios").fetchone()[0]
    csv_bytes = b"ref,name,lat,lon,country,asset_type,tiv_eur,headcount\nA1,Office,37.98,23.73,Greece,office,10m,50\nA2,Shop,37.981,23.731,Greece,retail,2m,10\n"
    from io import BytesIO
    r = client.post(f"/console/portfolios/{pid}/upload", data={"csrf": csrf, "file": (BytesIO(csv_bytes), "s.csv")},
                    content_type="multipart/form-data")
    assert r.status_code == 302
    client.post(f"/console/portfolios/{pid}/score", data={"csrf": csrf})
    assert conn.execute("SELECT COUNT(*) FROM scores").fetchone()[0] == 2
    assert client.get(f"/console/portfolios/{pid}/export.csv").status_code == 200


def test_cron_requires_token(client):
    assert client.post("/cron/nightly").status_code == 403
    assert client.post("/cron/nightly?token=bad").status_code == 403


def test_nightly_raises_alert_on_score_move(conn, cfg):
    from garrison import jobs, scoring
    sample_data.load(conn, today=date.today())
    conn.execute("INSERT INTO portfolios(name, created_at) VALUES('P', 'x')")
    importer.add_sites(conn, 1, [dict(ref="S1", name=None, address=None, country="Greece", lat=37.9838, lon=23.7275,
                                      asset_type="office", tiv=1e6, bi=None, headcount=5, visibility="medium",
                                      near_sensitive=0, symbolic=0, controls_declared=None)])
    scoring.rescore_portfolio(conn, 1)
    # Make the site far more exposed, then run the nightly job
    conn.execute("UPDATE sites SET visibility='high', symbolic=1, near_sensitive=1, tiv=500e6, headcount=2000")
    conn.commit()
    summary = jobs.nightly(conn, cfg, log=lambda *_: None)
    assert summary["alerts"] >= 1
    assert conn.execute("SELECT COUNT(*) FROM alerts WHERE kind='score_move'").fetchone()[0] == 1
