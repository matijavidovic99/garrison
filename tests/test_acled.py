from datetime import date

from garrison import acled, db


class FakeResp:
    def __init__(self, status, body):
        self.status_code = status
        self._body = body

    def json(self):
        return self._body


class FakeSession:
    def __init__(self):
        self.gets = []

    def post(self, url, data=None, timeout=None):
        assert url == acled.TOKEN_URL
        assert data["grant_type"] == "password" and data["client_id"] == "acled"
        return FakeResp(200, {"access_token": "tok", "expires_in": 86400})

    def get(self, url, params=None, headers=None, timeout=None):
        assert headers["Authorization"] == "Bearer tok"
        self.gets.append(params)
        rows = [{"event_id_cnty": f"GRC{params['page']}{i}", "event_date": "2026-11-20", "event_type": "Riots",
                 "sub_event_type": "Violent demonstration", "country": params["country"], "admin1": "Attica",
                 "location": "Athens", "latitude": "37.98", "longitude": "23.72", "fatalities": "0",
                 "civilian_targeting": ""} for i in range(3)]
        return FakeResp(200, {"status": 200, "data": rows})


def test_ingest_upserts_and_records(conn, cfg):
    cfg.ACLED_COUNTRIES = ["Greece"]
    client = acled.AcledClient("a@b.c", "pw", session=FakeSession())
    n = acled.ingest(conn, cfg, client=client, today=date(2026, 12, 4), log=lambda *_: None)
    assert n == 3
    assert conn.execute("SELECT COUNT(*) FROM incidents WHERE source='acled'").fetchone()[0] == 3
    # Second run re-pulls the same events: no duplicates, ingested_at unchanged
    first = conn.execute("SELECT ingested_at FROM incidents LIMIT 1").fetchone()[0]
    acled.ingest(conn, cfg, client=client, today=date(2026, 12, 5), log=lambda *_: None)
    assert conn.execute("SELECT COUNT(*) FROM incidents").fetchone()[0] == 3
    assert conn.execute("SELECT ingested_at FROM incidents LIMIT 1").fetchone()[0] == first
    assert db.get_setting(conn, "acled_last_ingest_date") == "2026-12-05"


def test_real_data_replaces_sample(conn, cfg):
    from garrison import sample_data
    sample_data.load(conn, today=date(2026, 12, 4))
    cfg.ACLED_COUNTRIES = ["Greece"]
    acled.ingest(conn, cfg, client=acled.AcledClient("a@b.c", "pw", session=FakeSession()),
                 today=date(2026, 12, 4), log=lambda *_: None)
    assert db.data_source(conn) == "acled"


def test_sample_refused_once_real_data_present(conn, cfg):
    import pytest
    from garrison import sample_data
    cfg.ACLED_COUNTRIES = ["Greece"]
    acled.ingest(conn, cfg, client=acled.AcledClient("a@b.c", "pw", session=FakeSession()),
                 today=date(2026, 12, 4), log=lambda *_: None)
    with pytest.raises(RuntimeError):
        sample_data.load(conn)
