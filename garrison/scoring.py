"""The Garrison Index, version 1.0.

    Index = 0.40 T + 0.20 A + 0.20 J + 0.20 C        (each driver 0-100)

T  Threat environment: incidents within 1, 5 and 25 km over 36 months, weighted for severity,
   distance, recency and fatalities.
A  Asset profile: asset type, visibility, occupancy, symbolism, proximity to sensitive targets.
J  Jurisdiction: national incident intensity over 12 months, blended with a political-stability
   percentile (e.g. World Bank WGI) when one has been loaded for the country.
C  Concentration: insured value and people inside a 500 m event footprint, including the
   portfolio's other sites in that footprint.

Every constant below is a v1 judgement call. Change them only by bumping INDEX_VERSION, so every
score stays traceable to the method that produced it.
"""
import json
import math
from datetime import date, timedelta

from .db import now_iso, data_source
from .geo import haversine_km, bbox

INDEX_VERSION = "1.0"
WEIGHTS = {"t": 0.40, "a": 0.20, "j": 0.20, "c": 0.20}

# --- T: threat environment ----------------------------------------------------------------
SEVERITY_BY_SUB = {
    "Peaceful protest": 0.05,
    "Protest with intervention": 0.15,
    "Excessive force against protesters": 0.30,
    "Violent demonstration": 0.55,
    "Mob violence": 0.65,
    "Looting/property destruction": 0.55,
    "Arrests": 0.02,
    "Agreement": 0.0,
    "Change to group/activity": 0.02,
    "Disrupted weapons use": 0.30,
    "Headquarters or base established": 0.05,
    "Non-violent transfer of territory": 0.05,
    "Other": 0.10,
    "Suicide bomb": 1.30,
    "Remote explosive/landmine/IED": 1.10,
    "Grenade": 0.90,
    "Air/drone strike": 1.00,
    "Shelling/artillery/missile attack": 1.00,
    "Chemical weapon": 1.20,
    "Attack": 0.85,
    "Abduction/forced disappearance": 0.90,
    "Sexual violence": 0.70,
    "Armed clash": 0.80,
    "Government regains territory": 0.70,
    "Non-state actor overtakes territory": 0.90,
}
SEVERITY_BY_TYPE = {
    "Protests": 0.08,
    "Riots": 0.60,
    "Strategic developments": 0.10,
    "Violence against civilians": 0.85,
    "Explosions/Remote violence": 1.00,
    "Battles": 0.80,
}
DISTANCE_BANDS = [(1.0, 1.0), (5.0, 0.45), (25.0, 0.12)]   # (max km, weight)
RECENCY_BANDS = [(365, 1.0), (730, 0.5), (1096, 0.25)]       # (max days ago, weight)
T_SCALE = 14.0          # raw weight at which T reaches ~63
WINDOW_DAYS = 1096      # 36 months
RADIUS_KM = 25.0
MAX_POINTS = 300        # incident points kept for maps

# --- A: asset profile ---------------------------------------------------------------------
ASSET_BASE = {
    "office": 45,
    "industrial or logistics": 40,
    "retail": 55,
    "hotel or hospitality": 62,
    "energy or infrastructure": 70,
    "private residence": 35,
    "other": 45,
}
VISIBILITY_ADJ = {"low": -10, "medium": 0, "high": 15}

# --- J: jurisdiction ----------------------------------------------------------------------
J_SCALE = 180.0         # national severity-weighted events (12 months) at which intensity ~63
J_STABILITY_SHARE = 0.6

# --- C: concentration ---------------------------------------------------------------------
FOOTPRINT_KM = 0.5
C_DEFAULT = 30.0

BANDS = [(25, "Low"), (45, "Guarded"), (60, "Moderate"), (75, "Elevated"), (101, "Severe")]


def band(value):
    for limit, name in BANDS:
        if value < limit:
            return name
    return "Severe"


def severity(event_type, sub_event_type):
    if sub_event_type in SEVERITY_BY_SUB:
        return SEVERITY_BY_SUB[sub_event_type]
    return SEVERITY_BY_TYPE.get(event_type, 0.10)


def distance_weight(km):
    for limit, w in DISTANCE_BANDS:
        if km <= limit:
            return w
    return 0.0


def recency_weight(days_ago):
    if days_ago < 0:
        return 1.0
    for limit, w in RECENCY_BANDS:
        if days_ago <= limit:
            return w
    return 0.0


def fatality_mult(f):
    return 1.0 + 0.5 * math.log1p(max(0, f or 0))


def saturate(raw, scale):
    return 100.0 * (1.0 - math.exp(-max(0.0, raw) / scale))


def clamp(v, lo=0.0, hi=100.0):
    return max(lo, min(hi, v))


def threat(conn, lat, lon, asof):
    start = asof - timedelta(days=WINDOW_DAYS)
    lat0, lat1, lon0, lon1 = bbox(lat, lon, RADIUS_KM)
    rows = conn.execute(
        "SELECT id, event_date, event_type, sub_event_type, lat, lon, fatalities FROM incidents"
        " WHERE lat BETWEEN ? AND ? AND lon BETWEEN ? AND ? AND event_date >= ? AND event_date <= ?",
        (lat0, lat1, lon0, lon1, start.isoformat(), asof.isoformat())).fetchall()

    raw = 0.0
    last12 = prev12 = 0.0
    counts = {"1km": 0, "5km": 0, "25km": 0}
    counts_12m = {"1km": 0, "5km": 0, "25km": 0}
    violent_12m_5km = 0
    monthly = [0.0] * 36
    points = []
    for r in rows:
        d = haversine_km(lat, lon, r["lat"], r["lon"])
        dw = distance_weight(d)
        if dw == 0:
            continue
        ev = date.fromisoformat(r["event_date"])
        age = (asof - ev).days
        sev = severity(r["event_type"], r["sub_event_type"])
        base = sev * dw * fatality_mult(r["fatalities"])
        contrib = base * recency_weight(age)
        raw += contrib

        band_key = "1km" if d <= 1 else ("5km" if d <= 5 else "25km")
        counts[band_key] += 1
        if age <= 365:
            last12 += base
            counts_12m[band_key] += 1
            if d <= 5 and sev >= 0.5:
                violent_12m_5km += 1
        elif age <= 730:
            prev12 += base
        m = min(35, age // 30)
        monthly[35 - m] += base
        points.append({"lat": r["lat"], "lon": r["lon"], "km": round(d, 2), "date": r["event_date"],
                       "type": r["event_type"], "sev": round(sev, 2), "w": contrib})

    points.sort(key=lambda p: -p["w"])
    for p in points:
        p.pop("w")
    if prev12 > 0:
        trend_pct = round(100.0 * (last12 - prev12) / prev12)
    else:
        trend_pct = None if last12 == 0 else 100
    return {
        "score": round(saturate(raw, T_SCALE), 1),
        "raw": round(raw, 2),
        "incidents_36m": counts,
        "incidents_12m": counts_12m,
        "violent_12m_within_5km": violent_12m_5km,
        "trend_12m_pct": trend_pct,
        "monthly": [round(x, 2) for x in monthly],
        "points": points[:MAX_POINTS],
    }


def asset(site):
    t = (site.get("asset_type") or "other").strip().lower()
    base = ASSET_BASE.get(t, ASSET_BASE["other"])
    notes = [f"{t.capitalize()} base {base}"]
    v = (site.get("visibility") or "medium").strip().lower()
    adj = VISIBILITY_ADJ.get(v, 0)
    if adj:
        notes.append(f"{v} visibility {adj:+d}")
    score = base + adj
    h = site.get("headcount")
    if h:
        occ = min(15.0, 5.0 * math.log10(1 + float(h)))
        score += occ
        notes.append(f"occupancy {occ:+.0f}")
    if site.get("symbolic"):
        score += 10
        notes.append("symbolic +10")
    if site.get("near_sensitive"):
        score += 10
        notes.append("near sensitive target +10")
    return {"score": round(clamp(score), 1), "notes": notes}


def jurisdiction(conn, country, asof, cache):
    key = (country or "").strip()
    if key in cache:
        return cache[key]
    start = asof - timedelta(days=365)
    rows = conn.execute(
        "SELECT event_type, sub_event_type, fatalities FROM incidents WHERE country = ? AND event_date >= ? AND event_date <= ?",
        (key, start.isoformat(), asof.isoformat())).fetchall()
    intensity_raw = sum(severity(r["event_type"], r["sub_event_type"]) * fatality_mult(r["fatalities"]) for r in rows)
    intensity = saturate(intensity_raw, J_SCALE)
    st = conn.execute("SELECT stability_percentile, source FROM jurisdiction WHERE country = ?", (key,)).fetchone()
    if st and st["stability_percentile"] is not None:
        instability = 100.0 - float(st["stability_percentile"])
        score = J_STABILITY_SHARE * instability + (1 - J_STABILITY_SHARE) * intensity
        src = f"national incident intensity + {st['source'] or 'stability percentile'}"
    else:
        score = intensity
        src = "national incident intensity only (no stability index loaded)"
    out = {"score": round(clamp(score), 1), "national_intensity": round(intensity, 1), "basis": src,
           "country": key or "unknown"}
    cache[key] = out
    return out


def concentration(site, others):
    footprint_value = 0.0
    footprint_heads = 0
    neighbours = 0
    have_value = site.get("tiv") or site.get("bi")
    for o in [site] + others:
        if o is not site:
            if o.get("lat") is None or site.get("lat") is None:
                continue
            if haversine_km(site["lat"], site["lon"], o["lat"], o["lon"]) > FOOTPRINT_KM:
                continue
            neighbours += 1
        footprint_value += float(o.get("tiv") or 0) + float(o.get("bi") or 0)
        footprint_heads += int(o.get("headcount") or 0)
    if not have_value and not site.get("headcount"):
        return {"score": C_DEFAULT, "assumed": True, "footprint_value_eur": None,
                "footprint_headcount": None, "other_sites_in_footprint": neighbours}
    v_m = footprint_value / 1e6
    s_value = clamp(30.0 * math.log10(1 + v_m))
    s_people = clamp(20.0 * math.log10(1 + footprint_heads))
    score = 0.6 * s_value + 0.4 * s_people
    return {"score": round(clamp(score), 1), "assumed": False, "footprint_value_eur": round(footprint_value),
            "footprint_headcount": footprint_heads, "other_sites_in_footprint": neighbours}


CONTROLS = {
    "t": [
        ("Event-triggered lockdown protocol", "Written trigger points, a responsible person and a tested lockdown and evacuation procedure for nearby unrest."),
        ("Live incident alerting", "Garrison alerts on the site, routed to the site manager and security lead."),
        ("Staff movement rules", "Route and timing rules for staff and visitors during demonstrations or heightened threat."),
    ],
    "a": [
        ("Hostile vehicle mitigation", "Bollards, planters or setback to keep vehicles away from the building line and entrances."),
        ("Glazing protection", "Anti-shatter film or laminated glass on street-facing glazing."),
        ("Lower visible profile", "Reduce branding, signage and external indicators of value where operations allow."),
        ("Access control and CCTV", "Controlled entry points, visitor screening and recorded CCTV covering the perimeter."),
    ],
    "j": [
        ("Crisis response retainer", "A named crisis response provider and a pre-agreed escalation path."),
        ("Local security liaison", "Established contact with local police and a vetted local security provider."),
    ],
    "c": [
        ("Split concentrated value", "Spread high-value stock or equipment across sites to cut the value in one event footprint."),
        ("Business continuity plan", "An alternate site and tested recovery plan for the operations this site supports."),
        ("Headcount dispersal", "Shift-based or remote working plans for periods of heightened threat."),
    ],
}
DRIVER_NAMES = {"t": "Threat environment", "a": "Asset profile", "j": "Jurisdiction", "c": "Concentration"}


def recommend_controls(drivers, limit=5):
    """Physical and operational controls only, ranked by how much each driver adds to the Index.

    Never recommends insurance products, limits or insurers: Garrison does not give insurance advice.
    """
    ranked = sorted(drivers, key=lambda k: -WEIGHTS[k] * drivers[k])
    out = []
    per_driver = {k: list(CONTROLS[k]) for k in drivers}
    while len(out) < limit and any(per_driver.values()):
        for k in ranked:
            if drivers[k] < 35 or not per_driver[k]:
                continue
            title, detail = per_driver[k].pop(0)
            out.append({"driver": DRIVER_NAMES[k], "title": title, "detail": detail})
            if len(out) >= limit:
                break
        if all(drivers[k] < 35 or not per_driver[k] for k in ranked):
            break
    return out


def score_site(conn, site, others, asof=None, jcache=None):
    asof = asof or date.today()
    jcache = {} if jcache is None else jcache
    if site.get("lat") is None or site.get("lon") is None:
        raise ValueError(f"Site {site.get('ref') or site.get('id')} has no coordinates.")
    t = threat(conn, site["lat"], site["lon"], asof)
    a = asset(site)
    j = jurisdiction(conn, site.get("country"), asof, jcache)
    c = concentration(site, others)
    drivers = {"t": t["score"], "a": a["score"], "j": j["score"], "c": c["score"]}
    idx = round(sum(WEIGHTS[k] * drivers[k] for k in drivers), 1)
    flags = []
    if c.get("assumed"):
        flags.append("No values or headcount supplied: concentration assumed.")
    if j["basis"].startswith("national incident intensity only"):
        flags.append("No stability index loaded for this country: jurisdiction uses incident intensity only.")
    if site.get("geocode_note"):
        flags.append(site["geocode_note"])
    return {
        "index": idx,
        "band": band(idx),
        "drivers": drivers,
        "threat": t,
        "asset": a,
        "jurisdiction": j,
        "concentration": c,
        "controls": recommend_controls(drivers),
        "flags": flags,
        "asof": asof.isoformat(),
        "version": INDEX_VERSION,
    }


def _site_dicts(conn, portfolio_id):
    return [dict(r) for r in conn.execute("SELECT * FROM sites WHERE portfolio_id = ? ORDER BY id", (portfolio_id,))]


def rescore_portfolio(conn, portfolio_id, asof=None):
    """Score every site with coordinates and store the results. Returns {site_id: result}."""
    sites = _site_dicts(conn, portfolio_id)
    src = data_source(conn)
    jcache = {}
    results = {}
    stamp = now_iso()
    for s in sites:
        if s.get("lat") is None:
            continue
        others = [o for o in sites if o["id"] != s["id"]]
        res = score_site(conn, s, others, asof=asof, jcache=jcache)
        d = res["drivers"]
        conn.execute(
            "INSERT INTO scores(site_id, computed_at, index_version, data_source, idx, t, a, j, c, details)"
            " VALUES(?,?,?,?,?,?,?,?,?,?)",
            (s["id"], stamp, INDEX_VERSION, src, res["index"], d["t"], d["a"], d["j"], d["c"], json.dumps(res)))
        results[s["id"]] = res
    conn.commit()
    return results


def latest_score(conn, site_id):
    row = conn.execute("SELECT * FROM scores WHERE site_id = ? ORDER BY computed_at DESC, id DESC LIMIT 1",
                       (site_id,)).fetchone()
    if not row:
        return None
    out = dict(row)
    out["details"] = json.loads(row["details"])
    return out


def previous_score(conn, site_id):
    rows = conn.execute("SELECT idx, computed_at FROM scores WHERE site_id = ? ORDER BY computed_at DESC, id DESC LIMIT 2",
                        (site_id,)).fetchall()
    return dict(rows[1]) if len(rows) > 1 else None
