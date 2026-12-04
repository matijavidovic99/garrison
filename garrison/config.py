"""Configuration, read from environment variables.

Every setting has a safe default for local use. In production, set them in the
hosting provider's environment settings (see README.md and .env.example).
"""
import os

DEFAULT_COUNTRIES = [
    # Eastern Mediterranean
    "Greece", "Cyprus", "Turkey", "Lebanon", "Israel", "Palestine", "Syria", "Egypt", "Jordan",
    # Middle East / Gulf
    "Iraq", "Saudi Arabia", "United Arab Emirates", "Qatar", "Kuwait", "Bahrain", "Oman",
    # Balkans
    "Serbia", "Bosnia and Herzegovina", "Kosovo", "North Macedonia", "Albania",
    "Montenegro", "Croatia", "Bulgaria", "Romania",
]


def _list(name, default):
    raw = os.environ.get(name)
    if not raw:
        return list(default)
    return [x.strip() for x in raw.split(",") if x.strip()]


class Config:
    def __init__(self, **overrides):
        data_dir = os.environ.get("DATA_DIR", os.path.join(os.getcwd(), "instance"))
        self.DATA_DIR = overrides.get("DATA_DIR", data_dir)
        self.DATABASE_PATH = overrides.get(
            "DATABASE_PATH", os.environ.get("DATABASE_PATH", os.path.join(self.DATA_DIR, "garrison.db")))
        self.FILES_DIR = overrides.get("FILES_DIR", os.path.join(self.DATA_DIR, "files"))

        self.SECRET_KEY = overrides.get("SECRET_KEY", os.environ.get("SECRET_KEY", "dev-only-change-me"))
        self.ADMIN_EMAIL = overrides.get("ADMIN_EMAIL", os.environ.get("ADMIN_EMAIL", "office@garrisonspecialrisks.com"))
        self.ADMIN_PASSWORD = overrides.get("ADMIN_PASSWORD", os.environ.get("ADMIN_PASSWORD", ""))
        self.CRON_TOKEN = overrides.get("CRON_TOKEN", os.environ.get("CRON_TOKEN", ""))
        self.PUBLIC_URL = overrides.get("PUBLIC_URL", os.environ.get("PUBLIC_URL", "https://garrisonspecialrisks.com"))

        # ACLED (OAuth: the email and password of the licensed myACLED account)
        self.ACLED_EMAIL = overrides.get("ACLED_EMAIL", os.environ.get("ACLED_EMAIL", ""))
        self.ACLED_PASSWORD = overrides.get("ACLED_PASSWORD", os.environ.get("ACLED_PASSWORD", ""))
        self.ACLED_COUNTRIES = overrides.get("ACLED_COUNTRIES", _list("ACLED_COUNTRIES", DEFAULT_COUNTRIES))
        self.ACLED_HISTORY_MONTHS = int(overrides.get("ACLED_HISTORY_MONTHS", os.environ.get("ACLED_HISTORY_MONTHS", 36)))

        # Outgoing email (any SMTP provider)
        self.SMTP_HOST = overrides.get("SMTP_HOST", os.environ.get("SMTP_HOST", ""))
        self.SMTP_PORT = int(overrides.get("SMTP_PORT", os.environ.get("SMTP_PORT", 587)))
        self.SMTP_USER = overrides.get("SMTP_USER", os.environ.get("SMTP_USER", ""))
        self.SMTP_PASSWORD = overrides.get("SMTP_PASSWORD", os.environ.get("SMTP_PASSWORD", ""))
        self.MAIL_FROM = overrides.get("MAIL_FROM", os.environ.get("MAIL_FROM", "office@garrisonspecialrisks.com"))

        # Geocoding (OpenStreetMap Nominatim). Their policy requires a contact in the user agent.
        self.GEOCODER_URL = overrides.get("GEOCODER_URL", os.environ.get("GEOCODER_URL", "https://nominatim.openstreetmap.org/search"))
        self.GEOCODER_USER_AGENT = overrides.get(
            "GEOCODER_USER_AGENT",
            os.environ.get("GEOCODER_USER_AGENT", "GarrisonIndex/1.0 (office@garrisonspecialrisks.com)"))

        self.TESTING = overrides.get("TESTING", False)

    @property
    def acled_configured(self):
        return bool(self.ACLED_EMAIL and self.ACLED_PASSWORD)

    @property
    def smtp_configured(self):
        return bool(self.SMTP_HOST)
