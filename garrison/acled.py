"""ACLED API client and ingestion.

Authentication follows ACLED's OAuth password flow: the licensed myACLED account's email and
password are exchanged at https://acleddata.com/oauth/token (client_id "acled") for a bearer
token, which is sent with requests to https://acleddata.com/api/acled/read.

Only the fields the Index needs are requested and stored. Raw events are never shown to clients
in full: Risk Files carry counts, distances and map points, not ACLED's event notes.
"""
import time
from datetime import date, timedelta

import requests

from .db import now_iso, set_setting, get_setting

TOKEN_URL = "https://acleddata.com/oauth/token"
READ_URL = "https://acleddata.com/api/acled/read"
FIELDS = [
    "event_id_cnty", "event_date", "event_type", "sub_event_type", "country", "admin1",
    "location", "latitude", "longitude", "fatalities", "civilian_targeting",
]
PAGE_SIZE = 5000


class AcledError(Exception):
    pass


class AcledClient:
    def __init__(self, email, password, session=None):
        if not (email and password):
            raise AcledError("ACLED_EMAIL and ACLED_PASSWORD are not set.")
        self.email = email
        self.password = password
        self.http = session or requests.Session()
        self._token = None
        self._expires = 0

    def token(self):
        if self._token and time.time() < self._expires - 60:
            return self._token
        resp = self.http.post(TOKEN_URL, data={
            "username": self.email,
            "password": self.password,
            "grant_type": "password",
            "client_id": "acled",
        }, timeout=30)
        if resp.status_code != 200:
            raise AcledError(f"ACLED login failed ({resp.status_code}). Check the account email, password and licence.")
        body = resp.json()
        self._token = body["access_token"]
        self._expires = time.time() + int(body.get("expires_in", 3600))
        return self._token

    def read(self, country, start, end):
        """Yield event dicts for one country between two dates (inclusive)."""
        page = 1
        while True:
            params = {
                "_format": "json",
                "country": country,
                "event_date": f"{start.isoformat()}|{end.isoformat()}",
                "event_date_where": "BETWEEN",
                "fields": "|".join(FIELDS),
                "limit": PAGE_SIZE,
                "page": page,
            }
            resp = self.http.get(READ_URL, params=params, timeout=120,
                                 headers={"Authorization": f"Bearer {self.token()}"})
            if resp.status_code == 401:
                self._token = None
                resp = self.http.get(READ_URL, params=params, timeout=120,
                                     headers={"Authorization": f"Bearer {self.token()}"})
            if resp.status_code != 200:
                raise AcledError(f"ACLED read failed for {country} ({resp.status_code}).")
            body = resp.json()
            rows = body.get("data") or []
            for r in rows:
                yield r
            if len(rows) < PAGE_SIZE:
                break
            page += 1


def _to_row(r):
    try:
        lat = float(r["latitude"])
        lon = float(r["longitude"])
    except (KeyError, TypeError, ValueError):
        return None
    ct = r.get("civilian_targeting") or ""
    return (
        str(r["event_id_cnty"]), "acled", r["event_date"], r.get("event_type"), r.get("sub_event_type"),
        r.get("country"), r.get("admin1"), r.get("location"), lat, lon,
        int(r.get("fatalities") or 0), 1 if str(ct).strip() else 0, now_iso(),
    )


UPSERT = """
INSERT INTO incidents(id, source, event_date, event_type, sub_event_type, country, admin1, location,
                      lat, lon, fatalities, civilian_targeting, ingested_at)
VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)
ON CONFLICT(id) DO UPDATE SET
  source=excluded.source, event_date=excluded.event_date, event_type=excluded.event_type,
  sub_event_type=excluded.sub_event_type, country=excluded.country, admin1=excluded.admin1,
  location=excluded.location, lat=excluded.lat, lon=excluded.lon, fatalities=excluded.fatalities,
  civilian_targeting=excluded.civilian_targeting
"""  # ingested_at keeps its first value, so re-pulled events don't trigger alerts twice


def ingest(conn, config, client=None, today=None, log=print):
    """Pull ACLED events for the configured countries.

    First run loads ACLED_HISTORY_MONTHS of history. Later runs re-pull the last 60 days,
    because ACLED revises recent events. Removes any sample data once real data arrives.
    """
    client = client or AcledClient(config.ACLED_EMAIL, config.ACLED_PASSWORD)
    today = today or date.today()
    last = get_setting(conn, "acled_last_ingest_date")
    if last:
        start = date.fromisoformat(last) - timedelta(days=60)
    else:
        start = today - timedelta(days=int(config.ACLED_HISTORY_MONTHS * 30.5))

    removed = conn.execute("DELETE FROM incidents WHERE source = 'sample'").rowcount
    if removed:
        log(f"Removed {removed} sample incidents: real data replaces them.")

    total = 0
    for country in config.ACLED_COUNTRIES:
        batch = []
        for r in client.read(country, start, today):
            row = _to_row(r)
            if row:
                batch.append(row)
        if batch:
            conn.executemany(UPSERT, batch)
            conn.commit()
        total += len(batch)
        log(f"{country}: {len(batch)} events")

    cutoff = (today - timedelta(days=int(config.ACLED_HISTORY_MONTHS * 30.5))).isoformat()
    conn.execute("DELETE FROM incidents WHERE source = 'acled' AND event_date < ?", (cutoff,))
    conn.commit()
    set_setting(conn, "acled_last_ingest_date", today.isoformat())
    set_setting(conn, "acled_last_ingest_at", now_iso())
    set_setting(conn, "acled_last_ingest_count", total)
    return total
