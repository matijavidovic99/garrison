"""Distances, bounding boxes and geocoding."""
import math
import time

import requests

from .db import now_iso

EARTH_KM = 6371.0088


def haversine_km(lat1, lon1, lat2, lon2):
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = p2 - p1
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * EARTH_KM * math.asin(min(1.0, math.sqrt(a)))


def bbox(lat, lon, radius_km):
    dlat = radius_km / 111.32
    dlon = radius_km / (111.32 * max(0.01, math.cos(math.radians(lat))))
    return lat - dlat, lat + dlat, lon - dlon, lon + dlon


_last_call = [0.0]


def geocode(conn, query, config, session=None):
    """Address -> (lat, lon, country, display). Cached. Returns None if not found.

    Uses OpenStreetMap Nominatim, limited to one request per second as their policy requires.
    """
    q = " ".join((query or "").split())
    if not q:
        return None
    row = conn.execute("SELECT * FROM geocache WHERE query = ?", (q.lower(),)).fetchone()
    if row:
        return row["lat"], row["lon"], row["country"], row["display"]

    wait = 1.1 - (time.time() - _last_call[0])
    if wait > 0:
        time.sleep(wait)
    _last_call[0] = time.time()

    http = session or requests
    resp = http.get(
        config.GEOCODER_URL,
        params={"q": q, "format": "jsonv2", "limit": 1, "addressdetails": 1, "accept-language": "en"},
        headers={"User-Agent": config.GEOCODER_USER_AGENT},
        timeout=20,
    )
    resp.raise_for_status()
    results = resp.json()
    if not results:
        return None
    r = results[0]
    lat, lon = float(r["lat"]), float(r["lon"])
    country = (r.get("address") or {}).get("country")
    display = r.get("display_name", q)
    conn.execute(
        "INSERT OR REPLACE INTO geocache(query, lat, lon, country, display, created_at) VALUES(?,?,?,?,?,?)",
        (q.lower(), lat, lon, country, display, now_iso()))
    conn.commit()
    return lat, lon, country, display
