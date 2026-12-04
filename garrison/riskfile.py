"""Risk File: the PDF a broker sends with a submission, plus a CSV data annex.

Built from stored scores only, so the file always matches what the console shows.
"""
import csv
import io
import math
import os
from datetime import date

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
from reportlab.lib import colors  # noqa: E402
from reportlab.lib.enums import TA_LEFT  # noqa: E402
from reportlab.lib.pagesizes import A4  # noqa: E402
from reportlab.lib.styles import ParagraphStyle  # noqa: E402
from reportlab.lib.units import mm  # noqa: E402
from reportlab.platypus import (BaseDocTemplate, Frame, Image, KeepTogether, NextPageTemplate,  # noqa: E402
                                PageBreak, PageTemplate, Paragraph, Spacer, Table, TableStyle)

from .db import now_iso, data_source  # noqa: E402
from .scoring import INDEX_VERSION, WEIGHTS, DRIVER_NAMES, BANDS, latest_score, band  # noqa: E402

NAVY = colors.HexColor("#1B1C57")
NAVY_DEEP = colors.HexColor("#0D0E33")
INK = colors.HexColor("#14152E")
MUTED = colors.HexColor("#4F5170")
MIST = colors.HexColor("#C9CAE6")
LINE = colors.HexColor("#D6D7E0")
PAPER = colors.HexColor("#F4F4F2")
AMBER = colors.HexColor("#C98A2B")
RED = colors.HexColor("#A3352B")

BAND_COLOURS = {"Low": "#5B8C6A", "Guarded": "#8A9A5B", "Moderate": "#C9A43B", "Elevated": "#C9772B", "Severe": "#A3352B"}

W, H = A4
MARGIN = 18 * mm

ST = {
    "h1": ParagraphStyle("h1", fontName="Helvetica", fontSize=22, leading=27, textColor=INK, spaceAfter=4),
    "h2": ParagraphStyle("h2", fontName="Helvetica", fontSize=15, leading=19, textColor=INK, spaceBefore=8, spaceAfter=6),
    "h3": ParagraphStyle("h3", fontName="Helvetica-Bold", fontSize=9.5, leading=13, textColor=INK, spaceBefore=6, spaceAfter=3),
    "eyebrow": ParagraphStyle("eyebrow", fontName="Helvetica", fontSize=7.5, leading=10, textColor=MUTED, spaceAfter=3),
    "body": ParagraphStyle("body", fontName="Helvetica", fontSize=9, leading=13, textColor=INK),
    "muted": ParagraphStyle("muted", fontName="Helvetica", fontSize=8.5, leading=12, textColor=MUTED),
    "small": ParagraphStyle("small", fontName="Helvetica", fontSize=7.5, leading=10, textColor=MUTED),
    "cell": ParagraphStyle("cell", fontName="Helvetica", fontSize=8, leading=10.5, textColor=INK, alignment=TA_LEFT),
    "cellm": ParagraphStyle("cellm", fontName="Helvetica", fontSize=8, leading=10.5, textColor=MUTED),
}


def _p(text, style="body"):
    return Paragraph(text, ST[style])


def _esc(s):
    return (str(s) if s is not None else "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _eur(v):
    if v is None:
        return "Not supplied"
    v = float(v)
    if v >= 1e9:
        return f"€{v / 1e9:.1f}bn"
    if v >= 1e6:
        return f"€{v / 1e6:.1f}m"
    if v >= 1e3:
        return f"€{v / 1e3:.0f}k"
    return f"€{v:.0f}"


def _band_colour(b):
    return colors.HexColor(BAND_COLOURS.get(b, "#4F5170"))


# ---------------------------------------------------------------------------- charts

def _fig_to_image(fig, width_mm):
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=200, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    buf.seek(0)
    img = Image(buf)
    ratio = img.imageHeight / img.imageWidth
    img.drawWidth = width_mm * mm
    img.drawHeight = width_mm * mm * ratio
    return img


def _site_map(lat, lon, points, width_mm=66):
    fig, ax = plt.subplots(figsize=(3.4, 3.4))
    kx = 111.32 * math.cos(math.radians(lat))
    ky = 110.57
    view = 6.0
    groups = {"Low severity (protest, arrests)": ([], [], "#B9BBD6", 9),
              "Medium (riots, property damage)": ([], [], "#C9A43B", 16),
              "High (attacks, explosives, armed clashes)": ([], [], "#A3352B", 22)}
    for p in points:
        x = (p["lon"] - lon) * kx
        y = (p["lat"] - lat) * ky
        if abs(x) > view or abs(y) > view:
            continue
        key = ("High (attacks, explosives, armed clashes)" if p["sev"] >= 0.8 else
               "Medium (riots, property damage)" if p["sev"] >= 0.3 else "Low severity (protest, arrests)")
        groups[key][0].append(x)
        groups[key][1].append(y)
    for label, (xs, ys, col, size) in groups.items():
        ax.scatter(xs, ys, s=size, c=col, alpha=0.75, edgecolors="none", label=f"{label} ({len(xs)})")
    for r in (1, 5):
        ax.add_patch(plt.Circle((0, 0), r, fill=False, ls="--", lw=0.7, ec="#4F5170"))
        ax.text(r * 0.72, r * 0.72, f"{r} km", fontsize=6.5, color="#4F5170")
    ax.scatter([0], [0], marker="s", s=60, c="#1B1C57", zorder=5)
    ax.set_xlim(-view, view)
    ax.set_ylim(-view, view)
    ax.set_aspect("equal")
    ax.set_xticks([-5, 0, 5])
    ax.set_yticks([-5, 0, 5])
    ax.tick_params(labelsize=6, colors="#4F5170")
    ax.set_xlabel("km east", fontsize=6.5, color="#4F5170")
    ax.set_ylabel("km north", fontsize=6.5, color="#4F5170")
    for s in ax.spines.values():
        s.set_color("#D6D7E0")
    ax.grid(color="#EEEEF2", lw=0.5)
    ax.legend(fontsize=5.6, loc="upper center", bbox_to_anchor=(0.5, -0.16), frameon=False, ncol=1)
    return _fig_to_image(fig, width_mm)


def _trend_chart(monthly, width_mm=86):
    fig, ax = plt.subplots(figsize=(4.2, 1.7))
    xs = list(range(len(monthly)))
    cols = ["#C9CAE6"] * 24 + ["#1B1C57"] * 12
    ax.bar(xs, monthly, color=cols[-len(monthly):], width=0.8)
    ax.set_xticks([0, 12, 24, 35])
    ax.set_xticklabels(["36m ago", "24m", "12m", "Now"], fontsize=6, color="#4F5170")
    ax.tick_params(axis="y", labelsize=6, colors="#4F5170")
    ax.set_ylabel("Weighted incidents", fontsize=6.5, color="#4F5170")
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax.spines[side].set_color("#D6D7E0")
    ax.grid(axis="y", color="#EEEEF2", lw=0.5)
    ax.set_axisbelow(True)
    return _fig_to_image(fig, width_mm)


def _portfolio_map(rows, width_mm=170):
    fig, ax = plt.subplots(figsize=(7.2, 3.6))
    lats = [r["lat"] for r in rows]
    lons = [r["lon"] for r in rows]
    offsets = [(5, 4), (5, -10), (-22, 4), (-22, -10)]
    for n, r in enumerate(rows):
        ax.scatter([r["lon"]], [r["lat"]], s=70, c=BAND_COLOURS.get(r["band"], "#4F5170"),
                   edgecolors="white", linewidths=0.8, zorder=3)
        ax.annotate(r["ref"], (r["lon"], r["lat"]), xytext=offsets[n % 4], textcoords="offset points",
                    fontsize=6.5, color="#14152E")
    pad_lat = max(0.5, (max(lats) - min(lats)) * 0.15)
    pad_lon = max(0.5, (max(lons) - min(lons)) * 0.15)
    ax.set_xlim(min(lons) - pad_lon, max(lons) + pad_lon)
    ax.set_ylim(min(lats) - pad_lat, max(lats) + pad_lat)
    ax.set_aspect(1 / max(0.2, math.cos(math.radians(sum(lats) / len(lats)))))
    ax.tick_params(labelsize=6, colors="#4F5170")
    ax.set_xlabel("Longitude", fontsize=6.5, color="#4F5170")
    ax.set_ylabel("Latitude", fontsize=6.5, color="#4F5170")
    for s in ax.spines.values():
        s.set_color("#D6D7E0")
    ax.grid(color="#EEEEF2", lw=0.5)
    handles = [plt.Line2D([0], [0], marker="o", ls="", markersize=6, markerfacecolor=c, markeredgecolor="white", label=b)
               for b, c in BAND_COLOURS.items()]
    ax.legend(handles=handles, fontsize=6, frameon=False, loc="upper center", bbox_to_anchor=(0.5, -0.14), ncol=5)
    return _fig_to_image(fig, width_mm)


# ---------------------------------------------------------------------------- page furniture

class _Doc(BaseDocTemplate):
    def __init__(self, path, meta):
        super().__init__(path, pagesize=A4, leftMargin=MARGIN, rightMargin=MARGIN,
                         topMargin=24 * mm, bottomMargin=20 * mm,
                         title=f"Garrison Risk File — {meta['name']}", author="Garrison Special Risks")
        self.meta = meta
        body = Frame(MARGIN, 20 * mm, W - 2 * MARGIN, H - 44 * mm, id="body", leftPadding=0, rightPadding=0,
                     topPadding=0, bottomPadding=0)
        cover = Frame(MARGIN, 20 * mm, W - 2 * MARGIN, H - 40 * mm, id="cover", leftPadding=0, rightPadding=0)
        self.addPageTemplates([PageTemplate("cover", [cover], onPage=self._cover),
                               PageTemplate("body", [body], onPage=self._body)])

    def _mark(self, c, x, y, s, colour):
        c.setFillColor(colour)
        p = c.beginPath()
        pts = [(4, 4), (44, 4), (44, 44), (28, 44), (28, 24), (20, 24), (20, 44), (4, 44)]
        # SVG y runs down; flip so the notch is at the bottom
        p.moveTo(x + pts[0][0] * s / 48, y + (48 - pts[0][1]) * s / 48)
        for px, py in pts[1:]:
            p.lineTo(x + px * s / 48, y + (48 - py) * s / 48)
        p.close()
        c.drawPath(p, fill=1, stroke=0)

    def _watermark(self, c):
        if self.meta["sample"]:
            c.saveState()
            c.setFillColor(colors.Color(0.64, 0.21, 0.17, alpha=0.10))
            c.setFont("Helvetica-Bold", 46)
            c.translate(W / 2, H / 2)
            c.rotate(35)
            c.drawCentredString(0, 0, "SAMPLE DATA")
            c.setFont("Helvetica-Bold", 16)
            c.drawCentredString(0, -30, "NOT FOR SUBMISSION")
            c.restoreState()

    def _cover(self, c, doc):
        c.saveState()
        c.setFillColor(NAVY_DEEP)
        c.rect(0, 0, W, H, fill=1, stroke=0)
        c.setFillColor(NAVY)
        c.circle(W + 40 * mm, H - 30 * mm, 150 * mm, fill=1, stroke=0)
        self._mark(c, MARGIN, H - 30 * mm, 10 * mm, colors.white)
        c.setFillColor(colors.white)
        c.setFont("Helvetica", 12)
        c.drawString(MARGIN + 14 * mm, H - 23 * mm, "G A R R I S O N")
        c.setFillColor(MIST)
        c.setFont("Helvetica", 6.5)
        c.drawString(MARGIN + 14 * mm, H - 27.5 * mm, "S P E C I A L   R I S K S")
        c.restoreState()
        self._watermark(c)

    def _body(self, c, doc):
        c.saveState()
        self._mark(c, MARGIN, H - 15 * mm, 4.5 * mm, NAVY)
        c.setFont("Helvetica", 7)
        c.setFillColor(NAVY)
        c.drawString(MARGIN + 7 * mm, H - 13.3 * mm, "GARRISON RISK FILE")
        c.setFillColor(MUTED)
        c.drawRightString(W - MARGIN, H - 13.3 * mm, _esc(self.meta["name"])[:70])
        c.setStrokeColor(LINE)
        c.line(MARGIN, H - 17 * mm, W - MARGIN, H - 17 * mm)
        c.line(MARGIN, 14 * mm, W - MARGIN, 14 * mm)
        c.setFont("Helvetica", 6.5)
        c.drawString(MARGIN, 10 * mm, f"Index v{INDEX_VERSION} · Computed {self.meta['computed']} · "
                                      "Information, not insurance advice · Confidential")
        c.drawRightString(W - MARGIN, 10 * mm, f"Page {doc.page}")
        c.restoreState()
        self._watermark(c)


# ---------------------------------------------------------------------------- content blocks

def _driver_table(drivers):
    rows = [[_p("Driver", "cellm"), _p("Weight", "cellm"), _p("Score", "cellm"), _p("", "cellm")]]
    for k in ("t", "a", "j", "c"):
        v = drivers[k]
        bar = Table([["", ""]], colWidths=[max(0.1, 40 * mm * v / 100), max(0.1, 40 * mm * (1 - v / 100))],
                    rowHeights=[2.2 * mm])
        bar.setStyle(TableStyle([("BACKGROUND", (0, 0), (0, 0), NAVY), ("BACKGROUND", (1, 0), (1, 0), LINE),
                                 ("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                                 ("TOPPADDING", (0, 0), (-1, -1), 0), ("BOTTOMPADDING", (0, 0), (-1, -1), 0)]))
        rows.append([_p(DRIVER_NAMES[k], "cell"), _p(f"{int(WEIGHTS[k] * 100)}%", "cellm"),
                     _p(f"<b>{v:.0f}</b>", "cell"), bar])
    t = Table(rows, colWidths=[38 * mm, 15 * mm, 13 * mm, 42 * mm])
    t.setStyle(TableStyle([("LINEBELOW", (0, 0), (-1, -1), 0.4, LINE), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                           ("LEFTPADDING", (0, 0), (-1, -1), 0), ("TOPPADDING", (0, 0), (-1, -1), 4),
                           ("BOTTOMPADDING", (0, 0), (-1, -1), 4)]))
    return t


def _kv_table(pairs, widths=(45 * mm, 125 * mm)):
    rows = [[_p(k, "cellm"), _p(v, "cell")] for k, v in pairs]
    t = Table(rows, colWidths=list(widths))
    t.setStyle(TableStyle([("LINEBELOW", (0, 0), (-1, -1), 0.4, LINE), ("VALIGN", (0, 0), (-1, -1), "TOP"),
                           ("LEFTPADDING", (0, 0), (-1, -1), 0), ("TOPPADDING", (0, 0), (-1, -1), 4),
                           ("BOTTOMPADDING", (0, 0), (-1, -1), 4)]))
    return t


def _score_block(idx, b, label="Garrison Index"):
    big = ParagraphStyle("big", parent=ST["body"], fontSize=34, leading=38)
    t = Table([[_p(label, "eyebrow")],
               [Paragraph(f'<font color="#1B1C57">{idx:.0f}</font>'
                          f'<font size="11" color="#4F5170">  / 100</font>', big)],
               [Paragraph(f'<font color="{BAND_COLOURS.get(b, "#4F5170")}"><b>{b}</b></font>', ST["body"])]],
              colWidths=[55 * mm])
    t.setStyle(TableStyle([("LEFTPADDING", (0, 0), (-1, -1), 0), ("TOPPADDING", (0, 1), (0, 1), 4),
                           ("BOTTOMPADDING", (0, 1), (0, 1), 4)]))
    return t


def _site_section(site, sc):
    d = sc["details"]
    th = d["threat"]
    flow = []
    flow.append(_p(f"SITE · {_esc(site['ref'] or site['id'])}", "eyebrow"))
    flow.append(_p(_esc(site["name"] or site["address"] or f"Site {site['id']}"), "h1"))
    flow.append(_p(_esc(site["address"] or ""), "muted"))
    flow.append(Spacer(1, 3 * mm))

    top = Table([[_score_block(sc["idx"], d["band"]), _driver_table(d["drivers"])]], colWidths=[62 * mm, 112 * mm])
    top.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0)]))
    flow.append(top)
    flow.append(Spacer(1, 2 * mm))

    trend = th["trend_12m_pct"]
    trend_txt = "No incidents in either period" if trend is None else f"{trend:+d}% vs prior 12 months"
    charts = Table([[
        [_p("Incidents within 6 km, last 36 months", "h3"), _site_map(site["lat"], site["lon"], th["points"])],
        [_p("Severity-weighted incidents within 25 km, by month", "h3"), _trend_chart(th["monthly"]),
         Spacer(1, 3 * mm),
         _kv_table([
             ("Within 1 km (12m / 36m)", f"{th['incidents_12m']['1km']} / {th['incidents_36m']['1km']}"),
             ("1–5 km (12m / 36m)", f"{th['incidents_12m']['5km']} / {th['incidents_36m']['5km']}"),
             ("5–25 km (12m / 36m)", f"{th['incidents_12m']['25km']} / {th['incidents_36m']['25km']}"),
             ("Violent, within 5 km, 12m", str(th["violent_12m_within_5km"])),
             ("12-month trend", trend_txt),
         ], widths=(48 * mm, 38 * mm))],
    ]], colWidths=[76 * mm, 98 * mm])
    charts.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0)]))
    flow.append(charts)

    c = d["concentration"]
    profile = [
        ("Asset type", _esc((site["asset_type"] or "Other").capitalize())),
        ("Values in 500 m footprint", "Assumed (not supplied)" if c.get("assumed") else _eur(c["footprint_value_eur"])),
        ("Headcount in footprint", "Not supplied" if c.get("assumed") else str(c["footprint_headcount"])),
        ("Other sites within 500 m", str(c["other_sites_in_footprint"])),
        ("Asset profile basis", _esc("; ".join(d["asset"]["notes"]))),
        ("Jurisdiction basis", _esc(f"{d['jurisdiction']['country']}: {d['jurisdiction']['basis']}")),
    ]
    cells = [[_p(k, "cellm"), _p(v, "cell")] for k, v in profile[:4]]
    grid = [cells[0] + cells[1], cells[2] + cells[3]]
    pt = Table(grid, colWidths=[34 * mm, 53 * mm, 40 * mm, 47 * mm])
    pt.setStyle(TableStyle([("LINEBELOW", (0, 0), (-1, -1), 0.4, LINE), ("VALIGN", (0, 0), (-1, -1), "TOP"),
                            ("LEFTPADDING", (0, 0), (-1, -1), 0), ("TOPPADDING", (0, 0), (-1, -1), 3),
                            ("BOTTOMPADDING", (0, 0), (-1, -1), 3)]))
    flow.append(KeepTogether([_p("Profile", "h3"), pt,
                              _p(f"Asset profile basis: {profile[4][1]}. Jurisdiction basis: {profile[5][1]}.", "small")]))

    ctrl_rows = [[_p("Driver", "cellm"), _p("Control", "cellm"), _p("What it means", "cellm")]]
    for ctl in d["controls"][:4]:
        ctrl_rows.append([_p(ctl["driver"], "cellm"), _p(f"<b>{_esc(ctl['title'])}</b>", "cell"), _p(_esc(ctl["detail"]), "cell")])
    if len(ctrl_rows) == 1:
        ctrl_rows.append([_p("—", "cellm"), _p("No driver above 35", "cell"), _p("No additional controls indicated.", "cell")])
    ct = Table(ctrl_rows, colWidths=[30 * mm, 48 * mm, 96 * mm])
    ct.setStyle(TableStyle([("LINEBELOW", (0, 0), (-1, -1), 0.4, LINE), ("VALIGN", (0, 0), (-1, -1), "TOP"),
                            ("LEFTPADDING", (0, 0), (-1, -1), 0), ("TOPPADDING", (0, 0), (-1, -1), 4),
                            ("BOTTOMPADDING", (0, 0), (-1, -1), 4)]))
    flow.append(KeepTogether([_p("Recommended controls, ranked by impact on the Index", "h3"), ct]))
    flow.append(KeepTogether([_p("Controls in place, as declared by the client", "h3"),
                              _p(_esc(site["controls_declared"]) or "None declared.", "muted")]))
    if d.get("flags"):
        flow.append(KeepTogether([_p("Data notes", "h3")] + [_p("· " + _esc(f), "small") for f in d["flags"]]))
    return flow


def _method_section(src):
    flow = [_p("METHOD AND SOURCES", "eyebrow"), _p("How the Garrison Index is built", "h1"), Spacer(1, 3 * mm)]
    flow.append(_p(f"<b>Index = 0.40 T + 0.20 A + 0.20 J + 0.20 C</b> &nbsp; (version {INDEX_VERSION}). "
                   "Each driver is scored 0 to 100. Weights and constants are versioned; any change produces a new version "
                   "number, and every score in this file records the version and date that produced it."))
    flow.append(Spacer(1, 3 * mm))
    flow.append(_kv_table([
        ("T · Threat environment", "Political violence, terrorism and unrest incidents within 1, 5 and 25 km over 36 months. "
                                   "Each incident is weighted by severity (from peaceful protest to explosive attack), distance "
                                   "(1 km: full weight; 5 km: 0.45; 25 km: 0.12), recency (last 12 months: full; 12–24: half; 24–36: quarter) "
                                   "and fatalities."),
        ("A · Asset profile", "Asset type, visibility, occupancy, symbolic value and proximity to government, diplomatic, energy or military targets."),
        ("J · Jurisdiction", "National incident intensity over 12 months, blended 60/40 with a political-stability percentile where one is loaded."),
        ("C · Concentration", "Insured value and headcount inside a 500 m event footprint, including the portfolio's other sites in that footprint."),
        ("Bands", " · ".join(f"{name} below {limit}" if limit <= 100 else f"{name} 75+" for limit, name in BANDS)),
    ]))
    flow.append(Spacer(1, 4 * mm))
    flow.append(_p("Data sources", "h3"))
    if src == "acled":
        flow.append(_p("Incident data: Armed Conflict Location &amp; Event Data (ACLED), acleddata.com, used under licence. "
                       "This file shows derived counts, distances and locations, not ACLED event records.", "muted"))
    elif src in ("sample", "mixed"):
        flow.append(_p("<b>Incident data in this file is synthetic sample data, generated to demonstrate the format. "
                       "It describes no real events and must not be used to assess any risk.</b>", "muted"))
    else:
        flow.append(_p("No incident data was loaded when this file was generated.", "muted"))
    flow.append(_p("Locations: OpenStreetMap contributors (geocoding), where coordinates were not supplied.", "muted"))
    flow.append(Spacer(1, 4 * mm))
    flow.append(_p("Important", "h3"))
    flow.append(_p("Garrison Special Risks is a risk intelligence provider. This Risk File is information about exposure. "
                   "It is not insurance advice, does not recommend any policy, limit or insurer, and does not arrange insurance. "
                   "Scores reflect data available on the computation date and can change. Controls declared by the client have "
                   "not been independently verified unless stated.", "muted"))
    return flow


# ---------------------------------------------------------------------------- build

def build(conn, portfolio_id, out_dir):
    """Generate the PDF and CSV for a portfolio from its latest scores. Returns (pdf_path, csv_path, source)."""
    pf = conn.execute("SELECT * FROM portfolios WHERE id = ?", (portfolio_id,)).fetchone()
    if not pf:
        raise ValueError("Portfolio not found")
    sites = [dict(r) for r in conn.execute("SELECT * FROM sites WHERE portfolio_id = ? ORDER BY id", (portfolio_id,))]
    scored = []
    for s in sites:
        sc = latest_score(conn, s["id"])
        if sc:
            scored.append((s, sc))
    if not scored:
        raise ValueError("No scored sites. Score the portfolio first.")

    src = data_source(conn)
    sources = {sc["data_source"] for _, sc in scored}
    if "sample" in sources or "mixed" in sources:
        src = "sample"
    is_sample = src in ("sample", "mixed")
    computed = max(sc["computed_at"] for _, sc in scored)[:10]
    os.makedirs(out_dir, exist_ok=True)
    stamp = now_iso().replace(":", "").replace("-", "")[:15]
    base = f"garrison-risk-file-{portfolio_id}-{stamp}"
    pdf_path = os.path.join(out_dir, base + ".pdf")
    csv_path = os.path.join(out_dir, base + ".csv")

    meta = {"name": pf["name"], "sample": is_sample, "computed": computed}
    doc = _Doc(pdf_path, meta)
    story = []

    # Cover
    story.append(Spacer(1, 70 * mm))
    cover_style = ParagraphStyle("cv", parent=ST["h1"], textColor=colors.white, fontSize=30, leading=36)
    story.append(Paragraph("Risk File", ParagraphStyle("cve", parent=ST["eyebrow"], textColor=MIST, fontSize=9)))
    story.append(Paragraph(_esc(pf["name"]), cover_style))
    story.append(Spacer(1, 8 * mm))
    cov = [("Prepared for", pf["prepared_for"] or "—"), ("Client", pf["client"] or "—"),
           ("Sites scored", str(len(scored))), ("Computed", computed), ("Index version", INDEX_VERSION),
           ("Incident data", "SYNTHETIC SAMPLE — NOT FOR SUBMISSION" if is_sample else ("ACLED, under licence" if src == "acled" else "None loaded"))]
    ct = Table([[Paragraph(k, ParagraphStyle("ck", parent=ST["small"], textColor=MIST)),
                 Paragraph(_esc(v), ParagraphStyle("cv2", parent=ST["body"], textColor=colors.white))] for k, v in cov],
               colWidths=[40 * mm, 110 * mm])
    ct.setStyle(TableStyle([("LINEBELOW", (0, 0), (-1, -1), 0.4, colors.Color(1, 1, 1, alpha=0.2)),
                            ("LEFTPADDING", (0, 0), (-1, -1), 0), ("TOPPADDING", (0, 0), (-1, -1), 5),
                            ("BOTTOMPADDING", (0, 0), (-1, -1), 5)]))
    story.append(ct)
    story.append(Spacer(1, 30 * mm))
    story.append(Paragraph("Confidential. Prepared by Garrison Special Risks. Information, not insurance advice.",
                           ParagraphStyle("cf", parent=ST["small"], textColor=MIST)))
    story.append(NextPageTemplate("body"))
    story.append(PageBreak())

    # Summary
    idxs = [sc["idx"] for _, sc in scored]
    vals = [(float(s.get("tiv") or 0) + float(s.get("bi") or 0)) for s, _ in scored]
    if sum(vals) > 0:
        port_idx = sum(i * v for i, v in zip(idxs, vals)) / sum(vals)
        port_basis = "value-weighted average of site scores"
    else:
        port_idx = sum(idxs) / len(idxs)
        port_basis = "simple average of site scores (no values supplied)"
    counts = {}
    for _, sc in scored:
        counts[sc["details"]["band"]] = counts.get(sc["details"]["band"], 0) + 1
    hot = [(s, sc) for s, sc in scored if sc["details"]["concentration"]["other_sites_in_footprint"] > 0]

    story.append(_p("PORTFOLIO SUMMARY", "eyebrow"))
    story.append(_p("Where this portfolio is exposed", "h1"))
    story.append(Spacer(1, 4 * mm))
    elevated = counts.get("Elevated", 0) + counts.get("Severe", 0)
    summary = Table([[
        _score_block(port_idx, band(port_idx), "Portfolio Index"),
        _kv_table([("Basis", port_basis), ("Sites scored", str(len(scored))),
                   ("Elevated or severe", str(elevated)),
                   ("Accumulation hot spots", f"{len(hot)} site(s) share a 500 m footprint with another site"),
                   ("Total values supplied", _eur(sum(vals)) if sum(vals) else "Not supplied")],
                  widths=(42 * mm, 70 * mm)),
    ]], colWidths=[62 * mm, 112 * mm])
    summary.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0)]))
    story.append(summary)
    story.append(Spacer(1, 4 * mm))

    ranked = sorted(scored, key=lambda x: -x[1]["idx"])
    rows = [[_p(h, "cellm") for h in ("Site", "Location", "Index", "Band", "T", "A", "J", "C")]]
    for s, sc in ranked:
        d = sc["details"]["drivers"]
        b = sc["details"]["band"]
        rows.append([_p(_esc(s["ref"] or s["id"]), "cell"), _p(_esc((s["name"] or s["address"] or "")[:48]), "cell"),
                     _p(f"<b>{sc['idx']:.0f}</b>", "cell"),
                     Paragraph(f'<font color="{BAND_COLOURS.get(b)}">{b}</font>', ST["cell"]),
                     _p(f"{d['t']:.0f}", "cellm"), _p(f"{d['a']:.0f}", "cellm"), _p(f"{d['j']:.0f}", "cellm"),
                     _p(f"{d['c']:.0f}", "cellm")])
    st = Table(rows, colWidths=[18 * mm, 70 * mm, 14 * mm, 20 * mm, 13 * mm, 13 * mm, 13 * mm, 13 * mm], repeatRows=1)
    st.setStyle(TableStyle([("LINEBELOW", (0, 0), (-1, -1), 0.4, LINE), ("LINEBELOW", (0, 0), (-1, 0), 0.8, INK),
                            ("VALIGN", (0, 0), (-1, -1), "MIDDLE"), ("LEFTPADDING", (0, 0), (-1, -1), 0),
                            ("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 4)]))
    story.append(_p("Sites by exposure", "h3"))
    story.append(st)
    if len(scored) > 1:
        story.append(Spacer(1, 4 * mm))
        story.append(KeepTogether([_p("Site locations", "h3"), _portfolio_map([
            {"lat": s["lat"], "lon": s["lon"], "ref": str(s["ref"] or s["id"]), "band": sc["details"]["band"]}
            for s, sc in scored])]))

    # Site pages
    for s, sc in ranked:
        story.append(PageBreak())
        story.extend(_site_section(s, sc))

    story.append(PageBreak())
    story.extend(_method_section(src))
    doc.build(story)

    # CSV annex
    with open(csv_path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        if is_sample:
            w.writerow(["# SYNTHETIC SAMPLE DATA - NOT FOR SUBMISSION"])
        w.writerow(["site_ref", "name", "address", "country", "lat", "lon", "asset_type", "tiv_eur", "bi_eur",
                    "headcount", "index", "band", "threat_T", "asset_A", "jurisdiction_J", "concentration_C",
                    "incidents_1km_12m", "incidents_5km_12m", "incidents_25km_12m", "violent_5km_12m",
                    "trend_12m_pct", "index_version", "computed_at", "data_source"])
        for s, sc in ranked:
            d = sc["details"]
            th = d["threat"]
            w.writerow([s["ref"], s["name"], s["address"], s["country"], s["lat"], s["lon"], s["asset_type"],
                        s["tiv"], s["bi"], s["headcount"], sc["idx"], d["band"], d["drivers"]["t"], d["drivers"]["a"],
                        d["drivers"]["j"], d["drivers"]["c"], th["incidents_12m"]["1km"], th["incidents_12m"]["5km"],
                        th["incidents_12m"]["25km"], th["violent_12m_within_5km"], th["trend_12m_pct"],
                        sc["index_version"], sc["computed_at"], sc["data_source"]])

    conn.execute("INSERT INTO riskfiles(portfolio_id, created_at, pdf_path, csv_path, data_source) VALUES(?,?,?,?,?)",
                 (portfolio_id, now_iso(), pdf_path, csv_path, src))
    conn.commit()
    return pdf_path, csv_path, src
