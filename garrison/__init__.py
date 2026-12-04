"""Garrison Index: website, free-score intake and founder console in one Flask app."""
import logging
import os

from flask import Flask, g

from . import db
from .config import Config


def create_app(config=None):
    config = config or Config()
    here = os.path.dirname(__file__)
    app = Flask(__name__, static_folder=os.path.join(here, "static", "site"), static_url_path="",
                template_folder=os.path.join(here, "templates"))
    app.config["GARRISON"] = config
    app.secret_key = config.SECRET_KEY
    app.config.update(
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=(not config.TESTING) and config.PUBLIC_URL.startswith("https"),
        MAX_CONTENT_LENGTH=10 * 1024 * 1024,
        PERMANENT_SESSION_LIFETIME=60 * 60 * 12,
    )
    if not config.TESTING and config.SECRET_KEY == "dev-only-change-me" and os.environ.get("RENDER"):
        raise RuntimeError("Set SECRET_KEY before running in production.")

    os.makedirs(config.FILES_DIR, exist_ok=True)
    conn = db.connect(config.DATABASE_PATH)
    db.init(conn)
    conn.close()

    logging.basicConfig(level=logging.INFO)

    @app.before_request
    def _open_db():
        g.db = db.connect(config.DATABASE_PATH)

    @app.teardown_request
    def _close_db(exc):
        conn = g.pop("db", None)
        if conn is not None:
            conn.close()

    @app.after_request
    def _headers(resp):
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        resp.headers.setdefault("X-Frame-Options", "DENY")
        return resp

    from .web import bp as public_bp
    from .console import bp as console_bp
    app.register_blueprint(public_bp)
    app.register_blueprint(console_bp)

    from .cli import register
    register(app)

    if os.environ.get("RUN_SCHEDULER", "1") == "1" and not config.TESTING:
        from .jobs import start_scheduler
        start_scheduler(config)
    return app
