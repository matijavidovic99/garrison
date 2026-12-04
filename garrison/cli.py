"""Command-line tasks: `flask --app garrison <command>`."""
import click

from . import acled, db, jobs, sample_data


def register(app):
    cfg = app.config["GARRISON"]

    def conn():
        c = db.connect(cfg.DATABASE_PATH)
        db.init(c)
        return c

    @app.cli.command("load-sample")
    def load_sample():
        """Load synthetic incidents for testing (refused once real ACLED data is present)."""
        click.echo(f"Loaded {sample_data.load(conn())} sample incidents.")

    @app.cli.command("ingest")
    def ingest():
        """Download ACLED incidents for the configured countries."""
        click.echo(f"Ingested {acled.ingest(conn(), cfg, log=click.echo)} events.")

    @app.cli.command("nightly")
    def nightly():
        """Run the nightly job now: ingest, re-score, alerts, digest email."""
        click.echo(jobs.nightly(conn(), cfg, log=click.echo))
