from datetime import date

from garrison import sample_data, scoring

TODAY = date(2026, 12, 4)


def _site(**kw):
    s = dict(lat=37.9838, lon=23.7275, country="Greece", asset_type="office", tiv=20e6, headcount=80, visibility="medium")
    s.update(kw)
    return s


def test_bands_and_weights():
    assert abs(sum(scoring.WEIGHTS.values()) - 1.0) < 1e-9
    assert scoring.band(10) == "Low" and scoring.band(50) == "Moderate" and scoring.band(80) == "Severe"


def test_distance_and_recency_weights():
    assert scoring.distance_weight(0.5) == 1.0
    assert scoring.distance_weight(3) < 1.0
    assert scoring.distance_weight(30) == 0.0
    assert scoring.recency_weight(100) > scoring.recency_weight(500) > scoring.recency_weight(900) > 0
    assert scoring.recency_weight(2000) == 0


def test_no_incidents_gives_zero_threat(conn):
    r = scoring.score_site(conn, _site(), [], asof=TODAY)
    assert r["drivers"]["t"] == 0
    assert 0 <= r["index"] <= 100


def test_busy_centre_scores_higher_than_remote(conn):
    sample_data.load(conn, today=TODAY)
    centre = scoring.score_site(conn, _site(), [], asof=TODAY)
    remote = scoring.score_site(conn, _site(lat=35.2, lon=24.4), [], asof=TODAY)
    assert centre["drivers"]["t"] > remote["drivers"]["t"]
    assert centre["index"] > remote["index"]


def test_asset_adjustments():
    base = scoring.asset({"asset_type": "office", "visibility": "medium"})["score"]
    hi = scoring.asset({"asset_type": "office", "visibility": "high", "symbolic": 1, "near_sensitive": 1})["score"]
    assert hi > base


def test_concentration_counts_neighbours():
    a = {"lat": 37.98, "lon": 23.72, "tiv": 10e6, "headcount": 10}
    b = {"lat": 37.9805, "lon": 23.7205, "tiv": 50e6, "headcount": 100}
    far = {"lat": 38.5, "lon": 23.72, "tiv": 50e6, "headcount": 100}
    alone = scoring.concentration(a, [far])
    stacked = scoring.concentration(a, [b])
    assert stacked["score"] > alone["score"]
    assert stacked["other_sites_in_footprint"] == 1


def test_missing_values_flagged(conn):
    r = scoring.score_site(conn, _site(tiv=None, headcount=None), [], asof=TODAY)
    assert r["concentration"]["assumed"]
    assert any("concentration assumed" in f for f in r["flags"])


def test_controls_are_never_insurance_advice():
    ctl = scoring.recommend_controls({"t": 90, "a": 90, "j": 90, "c": 90}, limit=20)
    text = " ".join(c["title"] + " " + c["detail"] for c in ctl).lower()
    for word in ("insurer", "policy", "premium", "limit of", "cover "):
        assert word not in text
