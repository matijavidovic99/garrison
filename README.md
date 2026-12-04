# Garrison Index

One app that runs the whole of Garrison Stage 1:

- **The website** (garrisonspecialrisks.com), with a free-score form that saves requests and emails you.
- **The scoring engine**: Garrison Index v1.0 (threat, asset, jurisdiction, concentration).
- **Risk Files**: branded PDF plus a CSV data annex, one page per site.
- **The console** at `/console`: requests, portfolios, schedule uploads, maps, Risk Files, alerts, data.
- **A nightly job**: downloads new ACLED incidents, re-scores every site, raises alerts, emails you a digest.

ACLED supplies raw incident data. Everything else is in this code and belongs to Garrison.

---

## Before the ACLED licence: test with sample data

The console has a **Load sample data** button (Data page). It creates invented incidents around 12 cities so you
can test the whole workflow. Everything built on sample data is stamped **SAMPLE DATA — NOT FOR SUBMISSION**, and
the console refuses to email it. When real ACLED data arrives, sample data is deleted automatically.

---

## Going live: about one hour, no coding

You need three accounts: **GitHub** (stores the code), **Render** (runs it) and later an **email sending
service**. Render is a paid service because the app needs a permanent disk; check their current pricing for the
"Starter" web service plus a small disk.

### 1. Put the code on GitHub
1. Create a free account at github.com.
2. Click **New repository**. Name it `garrison-app`. Choose **Private**. Create it.
3. Click **uploading an existing file**. Drag in everything inside this folder (not the folder itself).
   Commit.

### 2. Run it on Render
1. Create an account at render.com and sign in with GitHub.
2. Click **New → Blueprint**. Pick the `garrison-app` repository. Render reads `render.yaml` and sets everything up.
3. It asks for the values marked secret. Fill in:
   - `ADMIN_PASSWORD`: a long password. This protects the console.
   - Leave the ACLED and SMTP fields empty for now.
4. Click **Apply**. The first build takes a few minutes.
5. Open the address Render gives you (like `garrison-xxxx.onrender.com`). You should see the website.
6. Go to `/console`, sign in, open **Data**, press **Load sample data**, and try the workflow.

### 3. Point your domain at it
1. In Render: your service → **Settings → Custom Domains** → add `garrisonspecialrisks.com` and
   `www.garrisonspecialrisks.com`.
2. Render shows the DNS records to create. Add them at your domain registrar, replacing the records that point
   at the current static site.
3. Wait for Render to show the domain as verified. HTTPS is automatic.

### 4. Turn on email (so requests and Risk Files are emailed)
Use any SMTP email sending service that lets you send from office@garrisonspecialrisks.com (they will ask you to
add DNS records to prove you own the domain). Then in Render → **Environment**, set `SMTP_HOST`, `SMTP_PORT`,
`SMTP_USER` and `SMTP_PASSWORD` from that service, and save. Until then, everything works except outgoing email:
you download Risk Files and send them from your own mailbox.

### 5. The day ACLED signs
1. In Render → **Environment**, set `ACLED_EMAIL` and `ACLED_PASSWORD` (the licensed myACLED account). Save.
2. In the console → **Data** → **Download from ACLED**. The first download pulls 36 months for 25 countries and can
   take several minutes. Refresh the page to see progress.
3. Sample data is removed. Re-score your portfolios (Portfolio → **Score**).
4. From then on the nightly job runs by itself at about 02:00 UTC.

Check the ACLED licence covers what this app does: computing scores from ACLED data and selling the scores,
counts and maps (not the raw events) to brokers, underwriters and private clients.

---

## Daily use (works on your phone)

**A free-score request comes in** → you get an email → Console → **Requests** → **Locate and score** → open the site,
check the result makes sense → **Generate Risk File** → open the PDF and read it → **Send by email**, ticking the box
that confirms you've read it.

**A broker sends a schedule** → **Portfolios** → **New portfolio** → upload their CSV or Excel (download the
template from the upload panel; the importer also understands common broker column names) → **Locate addresses** →
**Score** → **Generate Risk File**.

**Alerts** → each morning, if a site's score moved 5+ points or a serious incident happened within 5 km, you get one
digest email. Read it before telling any client.

---

## The method (Index v1.0)

`Index = 0.40 T + 0.20 A + 0.20 J + 0.20 C`, each driver 0–100.

| Driver | What it measures |
| --- | --- |
| T, threat environment | Incidents within 1, 5 and 25 km over 36 months, weighted by severity, distance, recency and fatalities |
| A, asset profile | Asset type, visibility, occupancy, symbolism, proximity to sensitive targets |
| J, jurisdiction | National incident intensity (12 months), blended 60/40 with a stability percentile if you upload one |
| C, concentration | Insured value and headcount inside a 500 m footprint, including the portfolio's other sites |

All constants live at the top of `garrison/scoring.py`. If you change any of them, change `INDEX_VERSION` too, so
every score stays traceable to the method that produced it. Calibrate against real data before relying on the bands.

Controls recommended in Risk Files are physical and operational only. The app never recommends a policy, limit or
insurer, because Garrison does not give insurance advice.

---

## For a developer

```
pip install -r requirements-dev.txt
export ADMIN_PASSWORD=dev SECRET_KEY=dev DATA_DIR=./instance RUN_SCHEDULER=0
flask --app garrison run          # http://127.0.0.1:5000 and /console
flask --app garrison load-sample  # synthetic incidents
flask --app garrison ingest       # ACLED download (needs ACLED_EMAIL / ACLED_PASSWORD)
flask --app garrison nightly      # full nightly job
pytest -q
```

Layout: `garrison/scoring.py` (Index), `acled.py` (API client: OAuth password flow at acleddata.com/oauth/token,
data from acleddata.com/api/acled/read), `riskfile.py` (PDF/CSV), `console.py` (back office), `web.py` (site and
intake), `jobs.py` (nightly job and scheduler), `importer.py` (schedules, geocoding via OpenStreetMap Nominatim).
Storage is one SQLite file on the persistent disk. Back it up regularly: copy `/var/data/garrison.db` out through Render's shell,
and check which disk backups your Render plan includes.

Not built yet (Stage 2): client logins for brokers and underwriters, Stripe billing, public API, broker logos on
Risk Files.
