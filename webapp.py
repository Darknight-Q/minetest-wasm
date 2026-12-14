import hmac
import ipaddress
import json
import os
import secrets
import sqlite3
import subprocess
import time
from collections import defaultdict, deque
from contextlib import closing
from datetime import date
from functools import wraps
from pathlib import Path

from flask import (
    Flask,
    abort,
    jsonify,
    redirect,
    request,
    send_from_directory,
    session,
    url_for,
)
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.security import check_password_hash, generate_password_hash


ROOT = Path(__file__).resolve().parent
DEFAULT_SERVER_HOST = "127.0.0.1"
GAME_SERVER_PORT = 30000
DEFAULT_HOW_TO_PLAY = (
    "W A S D lopen, spatie springen\n"
    "Muis kijken, links blok breken, rechts plaatsen\n"
    "T chat, I inventaris, Esc menu"
)
DEFAULT_RULES = "Wees aardig, maak niets kapot van anderen, geen scheldwoorden."
DEFAULT_RELEASES = (
    {
        "version": "2026.12",
        "date": "2026-12-03",
        "title": "Wat is er nieuw in Twijncraft?",
        "notes": (
            "• Je ziet of de server online is en hoeveel spelers er zijn.\n"
            "• Valt de verbinding weg? Je krijgt meer uitleg en bij tijdelijke problemen "
            "probeert het spel opnieuw te verbinden.\n"
            "• De laadbalk toont de voortgang; je kunt automatisch opnieuw verbinden "
            "annuleren.\n"
            "• Spelen op telefoon en tablet is prettiger dankzij fullscreen en "
            "touchbediening.\n\n"
            "Kom samen bouwen — wat maken jullie als volgende?"
        ),
    },
    {
        "version": "2026.11",
        "date": "2026-11-30",
        "title": "Tablet update",
        "notes": (
            "Improved iPad and tablet support, fullscreen launch, and touch controls. "
            "Connection notices are clearer, and ordinary chat messages no longer "
            "look like errors."
        ),
    },
)
PLAYER_COUNT_MAX_AGE = 45
PLAYER_COUNT_MAX_VALUE = 10000
ADMIN_IDLE_TIMEOUT_SECONDS = 30 * 60
AVAILABLE_THEMES = {
    "twilight",
    "forest",
    "sunset",
    "ocean",
    "lavender",
    "ember",
}


def _connect(path):
    connection = sqlite3.connect(path, timeout=10)
    connection.row_factory = sqlite3.Row
    return connection


def _initialize_database(path, initial_admin_password_hash):
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(_connect(path)) as connection:
        with connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS app_meta (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS site_settings (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    announcement_enabled INTEGER NOT NULL,
                    announcement_title TEXT NOT NULL,
                    announcement_body TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS releases (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    version TEXT NOT NULL,
                    release_date TEXT NOT NULL,
                    title TEXT NOT NULL,
                    notes TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS player_status (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    players INTEGER NOT NULL,
                    updated_at INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS admin_credentials (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    password_hash TEXT NOT NULL,
                    session_version INTEGER NOT NULL DEFAULT 0
                );
                """
            )
            settings_columns = {
                row["name"]
                for row in connection.execute("PRAGMA table_info(site_settings)")
            }
            for column, default in (
                ("how_to_play", DEFAULT_HOW_TO_PLAY),
                ("rules", DEFAULT_RULES),
                ("join_blocked", "0"),
                ("theme", "twilight"),
                ("site_title", "TWIJNCRAFT"),
                ("server_host", DEFAULT_SERVER_HOST),
            ):
                if column not in settings_columns:
                    escaped_default = default.replace("'", "''")
                    column_type = "INTEGER" if column == "join_blocked" else "TEXT"
                    connection.execute(
                        f"ALTER TABLE site_settings ADD COLUMN {column} "
                        f"{column_type} NOT NULL DEFAULT '{escaped_default}'"
                    )
            seeded = connection.execute(
                "SELECT value FROM app_meta WHERE key = 'content_seeded'"
            ).fetchone()
            if seeded is None:
                connection.execute(
                    """
                    INSERT INTO site_settings
                        (id, announcement_enabled, announcement_title, announcement_body,
                         how_to_play, rules)
                    VALUES (1, 0, '', '', ?, ?)
                    """,
                    (DEFAULT_HOW_TO_PLAY, DEFAULT_RULES),
                )
                connection.executemany(
                    """
                    INSERT INTO releases (version, release_date, title, notes)
                    VALUES (?, ?, ?, ?)
                    """,
                    [
                        (
                            item["version"],
                            item["date"],
                            item["title"],
                            item["notes"],
                        )
                        for item in DEFAULT_RELEASES
                    ],
                )
                connection.execute(
                    "INSERT INTO app_meta (key, value) VALUES ('content_seeded', '1')"
                )
            setup_state = connection.execute(
                "SELECT value FROM app_meta WHERE key = 'browser_setup_completed'"
            ).fetchone()
            if setup_state is None:
                connection.execute(
                    "INSERT INTO app_meta (key, value) VALUES (?, ?)",
                    (
                        "browser_setup_completed",
                        "0" if seeded is None else "1",
                    ),
                )
            release_migration_key = "release_2026_12_student_facing"
            release_migration = connection.execute(
                "SELECT value FROM app_meta WHERE key = ?",
                (release_migration_key,),
            ).fetchone()
            if release_migration is None:
                item = DEFAULT_RELEASES[0]
                older_entry = connection.execute(
                    """
                    SELECT id FROM releases
                    WHERE version = ? AND title = 'Beheer- en verbindingsupdate'
                    LIMIT 1
                    """,
                    (item["version"],),
                ).fetchone()
                if older_entry is not None:
                    connection.execute(
                        """
                        UPDATE releases
                        SET release_date = ?, title = ?, notes = ?
                        WHERE id = ?
                        """,
                        (
                            item["date"],
                            item["title"],
                            item["notes"],
                            older_entry["id"],
                        ),
                    )
                release_exists = connection.execute(
                    "SELECT 1 FROM releases WHERE version = ? LIMIT 1",
                    (item["version"],),
                ).fetchone()
                if release_exists is None:
                    connection.execute(
                        """
                        INSERT INTO releases (version, release_date, title, notes)
                        VALUES (?, ?, ?, ?)
                        """,
                        (item["version"], item["date"], item["title"], item["notes"]),
                    )
                connection.execute(
                    "INSERT INTO app_meta (key, value) VALUES (?, '1')",
                    (release_migration_key,),
                )
            student_post_migration_key = "release_2026_12_student_post_v2"
            student_post_migration = connection.execute(
                "SELECT value FROM app_meta WHERE key = ?",
                (student_post_migration_key,),
            ).fetchone()
            if student_post_migration is None:
                item = DEFAULT_RELEASES[0]
                connection.execute(
                    """
                    UPDATE releases
                    SET release_date = ?, title = ?, notes = ?
                    WHERE version = ? AND title = 'Wat ga jij bouwen?'
                    """,
                    (item["date"], item["title"], item["notes"], item["version"]),
                )
                connection.execute(
                    "INSERT INTO app_meta (key, value) VALUES (?, '1')",
                    (student_post_migration_key,),
                )
            changelog_migration_key = "release_2026_12_player_changelog_v3"
            changelog_migration = connection.execute(
                "SELECT value FROM app_meta WHERE key = ?",
                (changelog_migration_key,),
            ).fetchone()
            if changelog_migration is None:
                item = DEFAULT_RELEASES[0]
                connection.execute(
                    """
                    UPDATE releases
                    SET release_date = ?, title = ?, notes = ?
                    WHERE version = ?
                      AND title IN (
                          'Nieuwe update: bouw samen iets vets!',
                          'Wat ga jij bouwen?',
                          'Beheer- en verbindingsupdate'
                      )
                    """,
                    (item["date"], item["title"], item["notes"], item["version"]),
                )
                connection.execute(
                    "INSERT INTO app_meta (key, value) VALUES (?, '1')",
                    (changelog_migration_key,),
                )
            if initial_admin_password_hash:
                connection.execute(
                    """
                    INSERT OR IGNORE INTO admin_credentials
                        (id, password_hash, session_version)
                    VALUES (1, ?, 0)
                    """,
                    (initial_admin_password_hash,),
                )


def _read_content(path):
    with closing(_connect(path)) as connection:
        settings = connection.execute(
            """
            SELECT announcement_enabled, announcement_title, announcement_body,
                   how_to_play, rules, join_blocked, theme, site_title, server_host
            FROM site_settings WHERE id = 1
            """
        ).fetchone()
        releases = connection.execute(
            """
            SELECT id, version, release_date AS date, title, notes
            FROM releases ORDER BY release_date DESC, id DESC
            """
        ).fetchall()
        setup_state = connection.execute(
            "SELECT value FROM app_meta WHERE key = 'browser_setup_completed'"
        ).fetchone()
    return {
        "announcement": {
            "enabled": bool(settings["announcement_enabled"]),
            "title": settings["announcement_title"],
            "body": settings["announcement_body"],
        },
        "homepage_info": {
            "how_to_play": settings["how_to_play"],
            "rules": settings["rules"],
        },
        "join_blocked": bool(settings["join_blocked"]),
        "theme": settings["theme"],
        "site_title": settings["site_title"],
        "server_host": settings["server_host"],
        "server_port": GAME_SERVER_PORT,
        "show_first_run_guide": setup_state["value"] != "1",
        "releases": [dict(item) for item in releases],
    }


def _validate_content(payload):
    if not isinstance(payload, dict):
        return None, "Expected a JSON object."

    announcement = payload.get("announcement")
    homepage_info = payload.get("homepage_info")
    releases = payload.get("releases")
    if (
        not isinstance(announcement, dict)
        or not isinstance(homepage_info, dict)
        or not isinstance(releases, list)
    ):
        return None, "Announcement, homepage information, and releases are required."

    enabled = announcement.get("enabled")
    title = announcement.get("title")
    body = announcement.get("body")
    if not isinstance(enabled, bool):
        return None, "Announcement enabled must be true or false."
    if not isinstance(title, str) or len(title.strip()) > 100:
        return None, "Announcement title must be a string of at most 100 characters."
    if not isinstance(body, str) or len(body.strip()) > 1000:
        return None, "Announcement text must be a string of at most 1000 characters."
    how_to_play = homepage_info.get("how_to_play")
    rules = homepage_info.get("rules")
    if not isinstance(how_to_play, str) or len(how_to_play.strip()) > 3000:
        return None, (
            "How-to-play information must be a string of at most 3000 characters."
        )
    if not isinstance(rules, str) or len(rules.strip()) > 3000:
        return None, "Rules must be a string of at most 3000 characters."
    if len(releases) > 50:
        return None, "The release log can contain at most 50 entries."

    join_blocked = payload.get("join_blocked")
    if join_blocked is not None and not isinstance(join_blocked, bool):
        return None, "Join blocking must be true or false."
    theme = payload.get("theme")
    if theme is not None and (
        not isinstance(theme, str) or theme not in AVAILABLE_THEMES
    ):
        return None, "Choose one of the available homepage themes."

    clean_releases = []
    for item in releases:
        if not isinstance(item, dict):
            return None, "Each release entry must be an object."
        version = item.get("version")
        release_date = item.get("date")
        release_title = item.get("title")
        notes = item.get("notes")
        if not isinstance(version, str) or not 1 <= len(version.strip()) <= 40:
            return None, "Each release needs a version of at most 40 characters."
        if not isinstance(release_date, str):
            return None, "Each release needs a valid date."
        try:
            parsed_date = date.fromisoformat(release_date)
        except ValueError:
            return None, "Each release needs a valid YYYY-MM-DD date."
        if parsed_date.isoformat() != release_date:
            return None, "Each release needs a valid YYYY-MM-DD date."
        if not isinstance(release_title, str) or not 1 <= len(release_title.strip()) <= 100:
            return None, "Each release needs a title of at most 100 characters."
        if not isinstance(notes, str) or len(notes.strip()) > 1500:
            return None, "Release notes must be at most 1500 characters."
        clean_releases.append(
            {
                "version": version.strip(),
                "date": release_date,
                "title": release_title.strip(),
                "notes": notes.strip(),
            }
        )

    return {
        "announcement": {
            "enabled": enabled,
            "title": title.strip(),
            "body": body.strip(),
        },
        "homepage_info": {
            "how_to_play": how_to_play.strip(),
            "rules": rules.strip(),
        },
        "join_blocked": join_blocked,
        "theme": theme,
        "releases": clean_releases,
    }, None


def create_app(test_config=None):
    app = Flask(__name__, static_folder=None)
    app.config.from_mapping(
        SECRET_KEY=os.environ.get("TW_SECRET_KEY"),
        ADMIN_PASSWORD_HASH=os.environ.get("TW_ADMIN_PASSWORD_HASH"),
        PLAYER_COUNT_TOKEN=os.environ.get("TW_PLAYER_COUNT_TOKEN"),
        PLAYER_COUNT_MAX_AGE=PLAYER_COUNT_MAX_AGE,
        ADMIN_IDLE_TIMEOUT_SECONDS=ADMIN_IDLE_TIMEOUT_SECONDS,
        DATABASE_PATH=os.environ.get(
            "TW_DATABASE_PATH", str(ROOT / "instance" / "twijncraft.sqlite3")
        ),
        APP_VERSION_FILE=os.environ.get(
            "TW_APP_VERSION_FILE", str(ROOT / "APP_VERSION")
        ),
        UPDATE_CONTROL_PATH=os.environ.get(
            "TW_UPDATE_CONTROL_PATH",
            "/usr/local/sbin/twijncraft-update-control",
        ),
        WEB_ROOT=os.environ.get("TW_WEB_ROOT", str(ROOT / "www")),
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SECURE=True,
        SESSION_COOKIE_SAMESITE="Strict",
        MAX_CONTENT_LENGTH=64 * 1024,
    )
    if test_config:
        app.config.update(test_config)
    if not app.config["TESTING"] and (
        not app.config["SECRET_KEY"]
        or not app.config["ADMIN_PASSWORD_HASH"]
        or not app.config["PLAYER_COUNT_TOKEN"]
        or len(app.config["PLAYER_COUNT_TOKEN"]) < 32
    ):
        raise RuntimeError(
            "Set TW_SECRET_KEY, TW_ADMIN_PASSWORD_HASH, and "
            "a 32-character-or-longer TW_PLAYER_COUNT_TOKEN before starting the server."
        )

    database_path = Path(app.config["DATABASE_PATH"])
    app_version_file = Path(app.config["APP_VERSION_FILE"])
    web_root = Path(app.config["WEB_ROOT"])
    _initialize_database(database_path, app.config["ADMIN_PASSWORD_HASH"])

    def installed_app_version():
        try:
            version = app_version_file.read_text(encoding="utf-8").strip()
        except FileNotFoundError:
            return "Not recorded"
        return version or "Not recorded"

    app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1, x_prefix=1)
    login_attempts = defaultdict(deque)

    def csrf_matches(key):
        expected = session.get(key)
        supplied = request.headers.get("X-CSRF-Token", "")
        return (
            isinstance(expected, str)
            and bool(supplied)
            and hmac.compare_digest(expected, supplied)
        )

    def admin_authenticated():
        if session.get("is_admin") is not True:
            return False
        with closing(_connect(database_path)) as connection:
            credential = connection.execute(
                "SELECT session_version FROM admin_credentials WHERE id = 1"
            ).fetchone()
        last_activity = session.get("last_activity")
        if (
            credential is None
            or session.get("admin_version") != credential["session_version"]
            or isinstance(last_activity, bool)
            or not isinstance(last_activity, (int, float))
            or time.time() - last_activity > app.config["ADMIN_IDLE_TIMEOUT_SECONDS"]
        ):
            session.clear()
            return False
        session["last_activity"] = time.time()
        return True

    def admin_required(handler):
        @wraps(handler)
        def wrapped(*args, **kwargs):
            if not admin_authenticated():
                return jsonify(error="Authentication required."), 401
            return handler(*args, **kwargs)

        return wrapped

    def run_update_control(action):
        try:
            result = subprocess.run(
                [
                    "sudo",
                    "-n",
                    app.config["UPDATE_CONTROL_PATH"],
                    action,
                ],
                capture_output=True,
                text=True,
                timeout=20,
                check=False,
            )
        except FileNotFoundError as error:
            raise RuntimeError("The update control is not installed.") from error
        except subprocess.TimeoutExpired as error:
            raise RuntimeError("The update control timed out.") from error
        if result.returncode != 0:
            detail = result.stderr.strip() or result.stdout.strip()
            raise RuntimeError(detail or "The update control failed.")
        try:
            response = json.loads(result.stdout)
        except json.JSONDecodeError as error:
            raise RuntimeError("The update control returned invalid JSON.") from error
        if not isinstance(response, dict):
            raise RuntimeError("The update control returned an invalid response.")
        return response

    def content_response():
        return jsonify(_read_content(database_path))

    @app.after_request
    def add_security_headers(response):
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "same-origin"
        response.headers["X-Frame-Options"] = "DENY"
        if request.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        if request.path == "/sw.js":
            prefix = request.environ.get("SCRIPT_NAME", "").rstrip("/")
            response.headers["Service-Worker-Allowed"] = f"{prefix}/" if prefix else "/"
            response.headers["Cache-Control"] = "no-cache"
        return response

    @app.errorhandler(sqlite3.Error)
    def handle_database_error(error):
        app.logger.exception("Content database operation failed", exc_info=error)
        return jsonify(error="The content store is temporarily unavailable."), 500

    @app.get("/")
    def home():
        if not (web_root / "index.html").is_file():
            abort(503, description="Build the web files before starting the app.")
        return send_from_directory(web_root, "index.html")

    @app.get("/admin")
    def admin_page():
        if not (web_root / "admin.html").is_file():
            abort(503, description="Build the web files before starting the app.")
        return send_from_directory(web_root, "admin.html")

    @app.get("/admin/")
    def admin_page_slash():
        return redirect(url_for("admin_page"), code=308)

    @app.get("/healthz")
    def health():
        return jsonify(status="ok")

    @app.get("/api/content")
    def public_content():
        return content_response()

    @app.get("/api/server-target")
    def public_server_target():
        with closing(_connect(database_path)) as connection:
            row = connection.execute(
                "SELECT server_host FROM site_settings WHERE id = 1"
            ).fetchone()
        return jsonify(host=row["server_host"], port=GAME_SERVER_PORT)

    @app.get("/api/server-status")
    def public_server_status():
        with closing(_connect(database_path)) as connection:
            row = connection.execute(
                "SELECT players, updated_at FROM player_status WHERE id = 1"
            ).fetchone()
        now = int(time.time())
        if row is None or now - row["updated_at"] > app.config["PLAYER_COUNT_MAX_AGE"]:
            return jsonify(online=False, players=None, updated_at=None)
        return jsonify(
            online=True,
            players=row["players"],
            updated_at=row["updated_at"],
        )

    @app.post("/api/player-count")
    def receive_player_count():
        expected_token = app.config["PLAYER_COUNT_TOKEN"]
        authorization = request.headers.get("Authorization", "").split(None, 1)
        supplied_token = (
            authorization[1]
            if len(authorization) == 2 and authorization[0].lower() == "bearer"
            else ""
        )
        if (
            not isinstance(expected_token, str)
            or not expected_token
            or not hmac.compare_digest(supplied_token, expected_token)
        ):
            return jsonify(error="Authentication required."), 401

        payload = request.get_json(silent=True)
        if not isinstance(payload, dict):
            try:
                payload = json.loads(request.get_data(cache=True))
            except (json.JSONDecodeError, UnicodeDecodeError):
                payload = None
        if isinstance(payload, dict):
            players = payload.get("players")
        else:
            form_players = request.form.get("players")
            try:
                players = int(form_players) if form_players is not None else None
            except ValueError:
                players = None
        if (
            isinstance(players, bool)
            or not isinstance(players, int)
            or not 0 <= players <= PLAYER_COUNT_MAX_VALUE
        ):
            return (
                jsonify(error="Player count must be an integer from 0 to 10000."),
                400,
            )

        with closing(_connect(database_path)) as connection:
            with connection:
                connection.execute(
                    """
                    INSERT INTO player_status (id, players, updated_at)
                    VALUES (1, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        players = excluded.players,
                        updated_at = excluded.updated_at
                    """,
                    (players, int(time.time())),
                )
        return jsonify(accepted=True)

    @app.get("/api/admin/session")
    def admin_session():
        if admin_authenticated():
            token = session.get("csrf_token")
            if not token:
                token = secrets.token_urlsafe(32)
                session["csrf_token"] = token
            return jsonify(
                authenticated=True,
                csrfToken=token,
                idleTimeoutSeconds=app.config["ADMIN_IDLE_TIMEOUT_SECONDS"],
                appVersion=installed_app_version(),
            )
        token = session.get("login_csrf")
        if not token:
            token = secrets.token_urlsafe(32)
            session["login_csrf"] = token
        return jsonify(
            authenticated=False,
            csrfToken=token,
            appVersion=installed_app_version(),
        )

    @app.get("/api/admin/setup")
    @admin_required
    def admin_setup_state():
        with closing(_connect(database_path)) as connection:
            setup_state = connection.execute(
                "SELECT value FROM app_meta WHERE key = 'browser_setup_completed'"
            ).fetchone()
        return jsonify(completed=setup_state["value"] == "1")

    @app.put("/api/admin/setup")
    @admin_required
    def complete_admin_setup():
        if not csrf_matches("csrf_token"):
            return jsonify(error="Refresh the page and try again."), 403
        payload = request.get_json(silent=True)
        if not isinstance(payload, dict) or payload.get("completed") is not True:
            return jsonify(error="Confirm that the browser setup is complete."), 400
        with closing(_connect(database_path)) as connection:
            with connection:
                connection.execute(
                    """
                    INSERT INTO app_meta (key, value)
                    VALUES ('browser_setup_completed', '1')
                    ON CONFLICT(key) DO UPDATE SET value = '1'
                    """
                )
        return jsonify(completed=True)

    @app.post("/api/admin/login")
    def admin_login():
        payload = request.get_json(silent=True)
        if not isinstance(payload, dict) or not isinstance(payload.get("password"), str):
            return jsonify(error="Enter the admin password."), 400
        if not csrf_matches("login_csrf"):
            return jsonify(error="Refresh the page and try again."), 403

        address = request.remote_addr or "unknown"
        attempts = login_attempts[address]
        now = time.monotonic()
        while attempts and now - attempts[0] > 900:
            attempts.popleft()
        if len(attempts) >= 5:
            return jsonify(error="Too many attempts. Wait 15 minutes and try again."), 429
        attempts.append(now)

        with closing(_connect(database_path)) as connection:
            credential = connection.execute(
                "SELECT password_hash, session_version "
                "FROM admin_credentials WHERE id = 1"
            ).fetchone()
        if credential is None or not check_password_hash(
            credential["password_hash"], payload["password"]
        ):
            return jsonify(error="Incorrect password."), 401

        attempts.clear()
        session.clear()
        session["is_admin"] = True
        session["admin_version"] = credential["session_version"]
        session["last_activity"] = time.time()
        session["csrf_token"] = secrets.token_urlsafe(32)
        return jsonify(
            authenticated=True,
            csrfToken=session["csrf_token"],
            idleTimeoutSeconds=app.config["ADMIN_IDLE_TIMEOUT_SECONDS"],
        )

    @app.post("/api/admin/logout")
    @admin_required
    def admin_logout():
        if not csrf_matches("csrf_token"):
            return jsonify(error="Refresh the page and try again."), 403
        session.clear()
        return jsonify(authenticated=False)

    @app.post("/api/admin/heartbeat")
    @admin_required
    def admin_heartbeat():
        if not csrf_matches("csrf_token"):
            return jsonify(error="Refresh the page and try again."), 403
        return jsonify(authenticated=True)

    @app.get("/api/admin/update")
    @admin_required
    def admin_update_status():
        try:
            return jsonify(run_update_control("status"))
        except RuntimeError as error:
            app.logger.error("Could not read Twijncraft update status: %s", error)
            return jsonify(error=str(error)), 503

    @app.post("/api/admin/update/run")
    @admin_required
    def start_admin_update():
        if not csrf_matches("csrf_token"):
            return jsonify(error="Refresh the page and try again."), 403
        try:
            result = run_update_control("start")
        except RuntimeError as error:
            app.logger.error("Could not start Twijncraft update: %s", error)
            return jsonify(error=str(error)), 503
        if result.get("started") is not True:
            return jsonify(error=result.get("message", "An update is already running.")), 409
        return jsonify(started=True), 202

    @app.put("/api/admin/update/automatic")
    @admin_required
    def configure_automatic_updates():
        if not csrf_matches("csrf_token"):
            return jsonify(error="Refresh the page and try again."), 403
        payload = request.get_json(silent=True)
        if not isinstance(payload, dict) or not isinstance(payload.get("enabled"), bool):
            return jsonify(error="Choose whether automatic updates are enabled."), 400
        action = "auto-enable" if payload["enabled"] else "auto-disable"
        try:
            return jsonify(run_update_control(action))
        except RuntimeError as error:
            app.logger.error("Could not configure automatic Twijncraft updates: %s", error)
            return jsonify(error=str(error)), 503

    @app.put("/api/admin/password")
    @admin_required
    def change_admin_password():
        if not csrf_matches("csrf_token"):
            return jsonify(error="Refresh the page and try again."), 403
        payload = request.get_json(silent=True)
        if not isinstance(payload, dict):
            return jsonify(error="Enter the current and new passwords."), 400
        current_password = payload.get("current_password")
        new_password = payload.get("new_password")
        confirmation = payload.get("confirm_password")
        if not all(
            isinstance(value, str)
            for value in (current_password, new_password, confirmation)
        ):
            return jsonify(error="Enter the current and new passwords."), 400
        if not 12 <= len(new_password) <= 256:
            return jsonify(error="The new password must be 12–256 characters."), 400
        if new_password != confirmation:
            return jsonify(error="The new passwords do not match."), 400

        with closing(_connect(database_path)) as connection:
            credential = connection.execute(
                "SELECT password_hash, session_version "
                "FROM admin_credentials WHERE id = 1"
            ).fetchone()
            if credential is None or not check_password_hash(
                credential["password_hash"], current_password
            ):
                return jsonify(error="The current password is incorrect."), 403
            if check_password_hash(credential["password_hash"], new_password):
                return jsonify(error="Choose a password you have not used before."), 400
            new_hash = generate_password_hash(new_password, method="scrypt")
            new_version = credential["session_version"] + 1
            with connection:
                connection.execute(
                    """
                    UPDATE admin_credentials
                    SET password_hash = ?, session_version = ?
                    WHERE id = 1
                    """,
                    (new_hash, new_version),
                )

        session["admin_version"] = new_version
        session["last_activity"] = time.time()
        session["csrf_token"] = secrets.token_urlsafe(32)
        return jsonify(
            changed=True,
            csrfToken=session["csrf_token"],
        )

    @app.put("/api/admin/site-settings")
    @admin_required
    def save_admin_site_settings():
        if not csrf_matches("csrf_token"):
            return jsonify(error="Refresh the page and try again."), 403
        payload = request.get_json(silent=True)
        if not isinstance(payload, dict):
            return jsonify(error="Expected site settings."), 400
        join_blocked = payload.get("join_blocked")
        theme = payload.get("theme")
        site_title = payload.get("site_title")
        server_host = payload.get("server_host")
        if not isinstance(join_blocked, bool):
            return jsonify(error="Join blocking must be true or false."), 400
        if not isinstance(theme, str) or theme not in AVAILABLE_THEMES:
            return jsonify(error="Choose one of the available homepage themes."), 400
        if site_title is not None and (
            not isinstance(site_title, str)
            or not 1 <= len(site_title.strip()) <= 32
        ):
            return (
                jsonify(error="The homepage title must contain 1 to 32 characters."),
                400,
            )
        if server_host is not None:
            if not isinstance(server_host, str):
                return (
                    jsonify(error="The game server address must be an IPv4 address."),
                    400,
                )
            try:
                server_host = str(ipaddress.IPv4Address(server_host.strip()))
            except ipaddress.AddressValueError:
                return (
                    jsonify(error="The game server address must be an IPv4 address."),
                    400,
                )
        with closing(_connect(database_path)) as connection:
            with connection:
                connection.execute(
                    """
                    UPDATE site_settings
                    SET join_blocked = ?, theme = ?,
                        site_title = COALESCE(?, site_title),
                        server_host = COALESCE(?, server_host)
                    WHERE id = 1
                    """,
                    (
                        int(join_blocked),
                        theme,
                        site_title.strip() if site_title is not None else None,
                        server_host,
                    ),
                )
                saved_settings = connection.execute(
                    "SELECT site_title, server_host FROM site_settings WHERE id = 1"
                ).fetchone()
        return jsonify(
            join_blocked=join_blocked,
            theme=theme,
            site_title=saved_settings["site_title"],
            server_host=saved_settings["server_host"],
        )

    @app.get("/api/admin/content")
    @admin_required
    def admin_content():
        return content_response()

    @app.put("/api/admin/content")
    @admin_required
    def save_admin_content():
        if not csrf_matches("csrf_token"):
            return jsonify(error="Refresh the page and try again."), 403
        content, validation_error = _validate_content(request.get_json(silent=True))
        if validation_error:
            return jsonify(error=validation_error), 400

        with closing(_connect(database_path)) as connection:
            with connection:
                connection.execute("BEGIN IMMEDIATE")
                connection.execute(
                    """
                    UPDATE site_settings
                    SET announcement_enabled = ?,
                        announcement_title = ?,
                        announcement_body = ?,
                        how_to_play = ?,
                        rules = ?,
                        join_blocked = COALESCE(?, join_blocked),
                        theme = COALESCE(?, theme)
                    WHERE id = 1
                    """,
                    (
                        int(content["announcement"]["enabled"]),
                        content["announcement"]["title"],
                        content["announcement"]["body"],
                        content["homepage_info"]["how_to_play"],
                        content["homepage_info"]["rules"],
                        (
                            int(content["join_blocked"])
                            if content["join_blocked"] is not None
                            else None
                        ),
                        content["theme"],
                    ),
                )
                connection.execute("DELETE FROM releases")
                connection.executemany(
                    """
                    INSERT INTO releases (version, release_date, title, notes)
                    VALUES (?, ?, ?, ?)
                    """,
                    [
                        (
                            item["version"],
                            item["date"],
                            item["title"],
                            item["notes"],
                        )
                        for item in content["releases"]
                    ],
                )
        return content_response()

    @app.get("/<path:asset>")
    def static_asset(asset):
        return send_from_directory(web_root, asset)

    return app
