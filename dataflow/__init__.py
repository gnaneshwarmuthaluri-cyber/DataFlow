"""DataFlow application factory."""
import os

from dotenv import load_dotenv
from flask import Flask, redirect, render_template, url_for
from flask_login import current_user, login_required

from .extensions import db, login_manager, oauth

__version__ = "0.1.0"

BASE_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))


def _truthy(value):
    return str(value or "").strip().lower() in ("1", "true", "yes", "on")


def _database_uri(app):
    url = os.environ.get("DATABASE_URL", "").strip()
    if url:
        # SQLAlchemy 2.x wants postgresql:// rather than the legacy postgres://
        if url.startswith("postgres://"):
            url = "postgresql://" + url[len("postgres://"):]
        return url
    # Fallback: local SQLite file, so DataFlow runs without Docker/Postgres.
    os.makedirs(app.instance_path, exist_ok=True)
    return "sqlite:///" + os.path.join(app.instance_path, "dataflow.db")


def create_app(test_config=None):
    load_dotenv(os.path.join(BASE_DIR, ".env"))
    app = Flask(__name__, instance_relative_config=True)
    os.makedirs(app.instance_path, exist_ok=True)

    app.config.update(
        SECRET_KEY=os.environ.get("SECRET_KEY", "dev-secret-change-me"),
        APP_VERSION=__version__,
        GITHUB_CLIENT_ID=os.environ.get("GITHUB_CLIENT_ID", "").strip(),
        GITHUB_CLIENT_SECRET=os.environ.get("GITHUB_CLIENT_SECRET", "").strip(),
        DATAFLOW_TELEMETRY=_truthy(os.environ.get("DATAFLOW_TELEMETRY")),
        DATAFLOW_TELEMETRY_ENDPOINT=os.environ.get("DATAFLOW_TELEMETRY_ENDPOINT", "/api/telemetry").strip(),
        AUTO_SEED=_truthy(os.environ.get("DATAFLOW_AUTO_SEED", "true")),
        SQLALCHEMY_TRACK_MODIFICATIONS=False,
    )
    app.config["SQLALCHEMY_DATABASE_URI"] = _database_uri(app)
    if test_config:
        app.config.update(test_config)

    db.init_app(app)
    login_manager.init_app(app)
    login_manager.login_view = "auth.login"
    oauth.init_app(app)

    if app.config["GITHUB_CLIENT_ID"] and app.config["GITHUB_CLIENT_SECRET"]:
        oauth.register(
            name="github",
            client_id=app.config["GITHUB_CLIENT_ID"],
            client_secret=app.config["GITHUB_CLIENT_SECRET"],
            access_token_url="https://github.com/login/oauth/access_token",
            authorize_url="https://github.com/login/oauth/authorize",
            api_base_url="https://api.github.com/",
            client_kwargs={"scope": "read:user user:email"},
        )

    from .models import User

    @login_manager.user_loader
    def load_user(user_id):
        return db.session.get(User, int(user_id))

    @login_manager.unauthorized_handler
    def unauthorized():
        from flask import jsonify, request
        if request.path.startswith("/api/"):
            return jsonify({"error": "Authentication required"}), 401
        return redirect(url_for("auth.login", next=request.path))

    from .api import api_bp
    from .auth import auth_bp
    app.register_blueprint(auth_bp)
    app.register_blueprint(api_bp)
    from .workspace import workspace_bp
    app.register_blueprint(workspace_bp)

    @app.get("/")
    @login_required
    def index():
        return render_template("home.html", user=current_user, version=__version__)

    @app.get("/builder")
    @login_required
    def builder():
        return render_template("index.html", user=current_user, version=__version__)

    @app.get("/shared/flow/<token>")
    def shared_flow_page(token):
        return render_template("shared.html", kind="flow", token=token, version=__version__)

    @app.get("/shared/folder/<token>")
    def shared_folder_page(token):
        return render_template("shared.html", kind="folder", token=token, version=__version__)

    @app.get("/docs/<path:filename>")
    def docs_file(filename):
        # Serve committed docs assets such as the sample Visio file.
        from flask import send_from_directory
        return send_from_directory(os.path.join(BASE_DIR, "docs"), filename)

    @app.get("/healthz")
    def healthz():
        return {"status": "ok", "version": __version__}

    with app.app_context():
        db.create_all()
        _migrate_schema()
        if app.config["AUTO_SEED"]:
            from .seed import seed_all
            seed_all()
        from . import telemetry
        try:
            telemetry.first_run_ping()
        except Exception:  # noqa: BLE001 - telemetry must never break startup
            db.session.rollback()

    return app


def _migrate_schema():
    """Lightweight additive migrations for databases created by earlier versions."""
    from sqlalchemy import inspect, text

    inspector = inspect(db.engine)
    if "nodes" not in inspector.get_table_names():
        return
    columns = {c["name"] for c in inspector.get_columns("nodes")}
    if "swimlane" not in columns:
        with db.engine.begin() as conn:
            conn.execute(text("ALTER TABLE nodes ADD COLUMN swimlane VARCHAR(120) DEFAULT ''"))
    if "flows" in inspector.get_table_names():
        flow_cols = {c["name"] for c in inspector.get_columns("flows")}
        additions = {
            "folder_id": "INTEGER",
            "share_token": "VARCHAR(64)",
            "is_shared": "BOOLEAN DEFAULT FALSE",
        }
        for col, ddl in additions.items():
            if col not in flow_cols:
                with db.engine.begin() as conn:
                    conn.execute(text("ALTER TABLE flows ADD COLUMN %s %s" % (col, ddl)))

    # Widen nodes.system_type so custom group names fit (older schemas used VARCHAR(20)).
    col = next((c for c in inspector.get_columns("nodes") if c["name"] == "system_type"), None)
    length = getattr(col["type"], "length", None) if col else None
    if length is not None and length < 120:
        dialect = db.engine.dialect.name
        if dialect in ("postgresql", "postgres"):
            with db.engine.begin() as conn:
                conn.execute(text("ALTER TABLE nodes ALTER COLUMN system_type TYPE VARCHAR(120)"))
        elif dialect in ("mysql", "mariadb"):
            with db.engine.begin() as conn:
                conn.execute(text("ALTER TABLE nodes MODIFY COLUMN system_type VARCHAR(120) NOT NULL"))
        # SQLite does not enforce VARCHAR lengths, so existing SQLite databases need no change.
