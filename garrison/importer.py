"""Schedule-of-values import (CSV or XLSX) and geocoding of sites."""
import csv
import io

from .db import now_iso
from .geo import geocode

TEMPLATE_COLUMNS = ["ref", "name", "address", "country", "lat", "lon", "asset_type", "tiv_eur", "bi_eur",
                    "headcount", "visibility", "near_sensitive_target", "symbolic", "controls_declared"]

ALIASES = {
    "ref": ["ref", "site_ref", "site id", "site_id", "id", "location id", "loc"],
    "name": ["name", "site name", "site_name", "location name"],
    "address": ["address", "site address", "street address", "full address"],
    "country": ["country"],
    "lat": ["lat", "latitude"],
    "lon": ["lon", "lng", "long", "longitude"],
    "asset_type": ["asset_type", "asset type", "occupancy", "type", "use"],
    "tiv": ["tiv_eur", "tiv", "total insured value", "pd value", "property value", "building + contents"],
    "bi": ["bi_eur", "bi", "business interruption", "bi value"],
    "headcount": ["headcount", "employees", "staff", "people", "occupants"],
    "visibility": ["visibility"],
    "near_sensitive": ["near_sensitive_target", "near_sensitive", "near sensitive target"],
    "symbolic": ["symbolic", "flagship"],
    "controls_declared": ["controls_declared", "controls", "security controls", "protections"],
}

ASSET_TYPES = ["office", "industrial or logistics", "retail", "hotel or hospitality", "energy or infrastructure",
               "private residence", "other"]
ASSET_SYNONYMS = {
    "industrial": "industrial or logistics", "logistics": "industrial or logistics", "warehouse": "industrial or logistics",
    "factory": "industrial or logistics", "manufacturing": "industrial or logistics",
    "hotel": "hotel or hospitality", "hospitality": "hotel or hospitality", "resort": "hotel or hospitality",
    "energy": "energy or infrastructure", "infrastructure": "energy or infrastructure", "utility": "energy or infrastructure",
    "port": "energy or infrastructure", "residence": "private residence", "residential": "private residence",
    "villa": "private residence", "home": "private residence", "shop": "retail", "store": "retail", "mall": "retail",
}


def normalise_asset_type(v):
    s = (v or "").strip().lower()
    if s in ASSET_TYPES:
        return s
    for k, mapped in ASSET_SYNONYMS.items():
        if k in s:
            return mapped
    if "office" in s:
        return "office"
    return "other"


def _num(v):
    if v is None:
        return None
    s = str(v).strip().replace(",", "").replace("€", "").replace(" ", "")
    if not s:
        return None
    mult = 1
    if s[-1:].lower() == "m":
        mult, s = 1e6, s[:-1]
    elif s[-1:].lower() == "k":
        mult, s = 1e3, s[:-1]
    try:
        return float(s) * mult
    except ValueError:
        return None


def _bool(v):
    return 1 if str(v or "").strip().lower() in ("1", "y", "yes", "true", "x") else 0


def template_csv():
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(TEMPLATE_COLUMNS)
    w.writerow(["S01", "Head office", "Vasilissis Sofias 1, Athens", "Greece", "", "", "office", "25000000",
                "8000000", "120", "medium", "yes", "no", "CCTV, access control, guard 24/7"])
    w.writerow(["S02", "Distribution centre", "", "Greece", "37.9420", "23.6460", "industrial or logistics",
                "40m", "15m", "60", "low", "no", "no", ""])
    return buf.getvalue()


def read_rows(filename, data):
    """Return a list of dicts with canonical keys from CSV or XLSX bytes."""
    name = (filename or "").lower()
    if name.endswith(".xlsx") or name.endswith(".xlsm"):
        from openpyxl import load_workbook
        wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        ws = wb.worksheets[0]
        raw = [[("" if c is None else c) for c in row] for row in ws.iter_rows(values_only=True)]
    else:
        text = data.decode("utf-8-sig", errors="replace")
        dialect = csv.Sniffer().sniff(text[:2048], delimiters=",;\t") if text.strip() else csv.excel
        raw = list(csv.reader(io.StringIO(text), dialect))
    raw = [r for r in raw if any(str(c).strip() for c in r)]
    if not raw:
        return []
    header = [str(h).strip().lower() for h in raw[0]]
    index = {}
    for key, names in ALIASES.items():
        for i, h in enumerate(header):
            if h in names:
                index[key] = i
                break
    if "address" not in index and not ("lat" in index and "lon" in index):
        raise ValueError("The file needs an 'address' column, or 'lat' and 'lon' columns. Download the template.")
    out = []
    for n, r in enumerate(raw[1:], start=1):
        def get(k):
            i = index.get(k)
            return r[i] if i is not None and i < len(r) else None
        lat, lon = _num(get("lat")), _num(get("lon"))
        out.append({
            "ref": str(get("ref") or f"S{n:02d}").strip(),
            "name": str(get("name") or "").strip() or None,
            "address": str(get("address") or "").strip() or None,
            "country": str(get("country") or "").strip() or None,
            "lat": lat, "lon": lon,
            "asset_type": normalise_asset_type(get("asset_type")),
            "tiv": _num(get("tiv")), "bi": _num(get("bi")),
            "headcount": int(_num(get("headcount"))) if _num(get("headcount")) is not None else None,
            "visibility": (str(get("visibility") or "medium").strip().lower() or "medium"),
            "near_sensitive": _bool(get("near_sensitive")), "symbolic": _bool(get("symbolic")),
            "controls_declared": str(get("controls_declared") or "").strip() or None,
        })
    return out


def add_sites(conn, portfolio_id, rows):
    for r in rows:
        if r.get("visibility") not in ("low", "medium", "high"):
            r["visibility"] = "medium"
        conn.execute(
            "INSERT INTO sites(portfolio_id, ref, name, address, country, lat, lon, asset_type, tiv, bi, headcount,"
            " visibility, near_sensitive, symbolic, controls_declared, created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (portfolio_id, r["ref"], r["name"], r["address"], r["country"], r["lat"], r["lon"], r["asset_type"],
             r["tiv"], r["bi"], r["headcount"], r["visibility"], r["near_sensitive"], r["symbolic"],
             r["controls_declared"], now_iso()))
    conn.commit()
    return len(rows)


def geocode_missing(conn, portfolio_id, config, session=None):
    """Fill coordinates for sites that only have an address. Returns (done, failed_refs)."""
    done, failed = 0, []
    rows = conn.execute("SELECT * FROM sites WHERE portfolio_id = ? AND (lat IS NULL OR lon IS NULL)",
                        (portfolio_id,)).fetchall()
    for s in rows:
        q = ", ".join(x for x in (s["address"], s["country"]) if x)
        try:
            res = geocode(conn, q, config, session=session)
        except Exception:
            res = None
        if not res:
            failed.append(s["ref"] or str(s["id"]))
            continue
        lat, lon, country, display = res
        conn.execute("UPDATE sites SET lat = ?, lon = ?, country = COALESCE(country, ?), geocode_note = ? WHERE id = ?",
                     (lat, lon, country, f"Located from address by OpenStreetMap: {display[:120]}", s["id"]))
        done += 1
    conn.commit()
    return done, failed
