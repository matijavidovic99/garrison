"""Synthetic incidents for building and demonstrating the product before the ACLED licence.

These are invented. They are scattered around real city centres so maps look plausible, but the
counts, dates and types are random and say nothing about real risk. Every score and Risk File
built on them is stamped SAMPLE DATA and cannot be sent from the console.
"""
import random
from datetime import date, timedelta

from .db import now_iso

# (city, country, lat, lon, relative activity level)
CITIES = [
    ("Athens", "Greece", 37.9838, 23.7275, 1.0),
    ("Thessaloniki", "Greece", 40.6401, 22.9444, 0.5),
    ("Heraklion", "Greece", 35.3387, 25.1442, 0.2),
    ("Nicosia", "Cyprus", 35.1856, 33.3823, 0.3),
    ("Istanbul", "Turkey", 41.0082, 28.9784, 1.2),
    ("Beirut", "Lebanon", 33.8938, 35.5018, 1.6),
    ("Amman", "Jordan", 31.9454, 35.9284, 0.5),
    ("Cairo", "Egypt", 30.0444, 31.2357, 0.9),
    ("Tel Aviv", "Israel", 32.0853, 34.7818, 1.0),
    ("Dubai", "United Arab Emirates", 25.2048, 55.2708, 0.2),
    ("Belgrade", "Serbia", 44.7866, 20.4489, 0.6),
    ("Sarajevo", "Bosnia and Herzegovina", 43.8563, 18.4131, 0.3),
]

# (event_type, sub_event_type, base probability)
TYPES = [
    ("Protests", "Peaceful protest", 0.46),
    ("Protests", "Protest with intervention", 0.10),
    ("Riots", "Violent demonstration", 0.12),
    ("Riots", "Mob violence", 0.05),
    ("Strategic developments", "Looting/property destruction", 0.05),
    ("Strategic developments", "Arrests", 0.06),
    ("Violence against civilians", "Attack", 0.06),
    ("Explosions/Remote violence", "Remote explosive/landmine/IED", 0.03),
    ("Explosions/Remote violence", "Air/drone strike", 0.03),
    ("Battles", "Armed clash", 0.04),
]


def generate(n_per_city=220, seed=7, today=None):
    rng = random.Random(seed)
    today = today or date.today()
    weights = [t[2] for t in TYPES]
    rows = []
    i = 0
    for city, country, lat, lon, level in CITIES:
        n = int(n_per_city * level)
        for _ in range(n):
            i += 1
            et, sub, _w = rng.choices(TYPES, weights=weights)[0]
            # Most events cluster within ~5 km of the centre, some further out.
            spread = rng.choice([0.01, 0.025, 0.05, 0.12])
            elat = lat + rng.gauss(0, spread)
            elon = lon + rng.gauss(0, spread)
            # More recent events are a bit more frequent, to give a visible trend.
            days_ago = int(abs(rng.triangular(0, 36 * 30.5, 0)))
            ev_date = today - timedelta(days=days_ago)
            fat = 0
            if et in ("Explosions/Remote violence", "Battles", "Violence against civilians"):
                fat = rng.choice([0, 0, 0, 1, 1, 2, 3, 5])
            rows.append((
                f"SAMPLE-{i}", "sample", ev_date.isoformat(), et, sub, country, None, city,
                round(elat, 5), round(elon, 5), fat,
                1 if et == "Violence against civilians" else 0, now_iso(),
            ))
    return rows


def load(conn, **kw):
    if conn.execute("SELECT 1 FROM incidents WHERE source = 'acled' LIMIT 1").fetchone():
        raise RuntimeError("Real ACLED data is loaded. Sample data would contaminate it, so it was not loaded.")
    conn.execute("DELETE FROM incidents WHERE source = 'sample'")
    rows = generate(**kw)
    conn.executemany(
        "INSERT INTO incidents(id, source, event_date, event_type, sub_event_type, country, admin1, location,"
        " lat, lon, fatalities, civilian_targeting, ingested_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
    conn.commit()
    return len(rows)
