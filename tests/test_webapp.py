import json
import sqlite3
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from werkzeug.security import generate_password_hash

from webapp import create_app


class SharedAdminTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.web_root = Path(self.temp_dir.name)
        self.database_path = self.web_root / "twijncraft.sqlite3"
        (self.web_root / "index.html").write_text("homepage", encoding="utf-8")
        (self.web_root / "admin.html").write_text("admin page", encoding="utf-8")
        (self.web_root / "sw.js").write_text("service worker", encoding="utf-8")
        self.config = {
            "TESTING": True,
            "SECRET_KEY": "test-secret-key",
            "ADMIN_PASSWORD_HASH": generate_password_hash(
                "test-password", method="pbkdf2:sha256"
            ),
            "PLAYER_COUNT_TOKEN": "test-player-count-token-long-enough-for-tests",
            "DATABASE_PATH": str(self.database_path),
            "APP_VERSION_FILE": str(self.web_root / "APP_VERSION"),
            "UPDATE_CONTROL_PATH": "/test/twijncraft-update-control",
            "WEB_ROOT": str(self.web_root),
            "SESSION_COOKIE_SECURE": False,
        }
        self.app = create_app(self.config)
        self.client = self.app.test_client()

    def tearDown(self):
        self.temp_dir.cleanup()

    def _login(self):
        csrf = self.client.get("/api/admin/session").get_json()["csrfToken"]
        response = self.client.post(
            "/api/admin/login",
            json={"password": "test-password"},
            headers={"X-CSRF-Token": csrf},
        )
        self.assertEqual(response.status_code, 200)
        return response.get_json()["csrfToken"]

    def test_admin_session_reports_installed_app_version(self):
        version_file = self.web_root / "APP_VERSION"
        version_file.write_text("v0.1.3\n", encoding="utf-8")

        unauthenticated = self.client.get("/api/admin/session").get_json()
        self.assertFalse(unauthenticated["authenticated"])
        self.assertEqual(unauthenticated["appVersion"], "v0.1.3")

        self._login()
        authenticated = self.client.get("/api/admin/session").get_json()
        self.assertTrue(authenticated["authenticated"])
        self.assertEqual(authenticated["appVersion"], "v0.1.3")

    def test_browser_setup_is_pending_on_fresh_install_and_can_be_completed(self):
        self.assertEqual(self.client.get("/api/admin/setup").status_code, 401)
        csrf = self._login()

        pending = self.client.get("/api/admin/setup")
        self.assertEqual(pending.status_code, 200)
        self.assertFalse(pending.get_json()["completed"])

        missing_csrf = self.client.put(
            "/api/admin/setup", json={"completed": True}
        )
        self.assertEqual(missing_csrf.status_code, 403)

        invalid = self.client.put(
            "/api/admin/setup",
            json={"completed": False},
            headers={"X-CSRF-Token": csrf},
        )
        self.assertEqual(invalid.status_code, 400)

        completed = self.client.put(
            "/api/admin/setup",
            json={"completed": True},
            headers={"X-CSRF-Token": csrf},
        )
        self.assertEqual(completed.status_code, 200)
        self.assertTrue(completed.get_json()["completed"])
        self.assertTrue(self.client.get("/api/admin/setup").get_json()["completed"])
        public_content = self.client.get("/api/content").get_json()
        self.assertFalse(public_content["show_first_run_guide"])

    def test_public_content_has_seeded_release(self):
        response = self.client.get("/api/content")

        self.assertEqual(response.status_code, 200)
        content = response.get_json()
        self.assertFalse(content["announcement"]["enabled"])
        self.assertFalse(content["join_blocked"])
        self.assertEqual(content["theme"], "twilight")
        self.assertEqual(content["site_title"], "TWIJNCRAFT")
        self.assertEqual(content["server_host"], "127.0.0.1")
        self.assertEqual(content["server_port"], 30000)
        self.assertTrue(content["show_first_run_guide"])
        self.assertEqual(
            content["homepage_info"]["how_to_play"],
            "W A S D lopen, spatie springen\n"
            "Muis kijken, links blok breken, rechts plaatsen\n"
            "T chat, I inventaris, Esc menu",
        )
        self.assertEqual(
            content["homepage_info"]["rules"],
            "Wees aardig, maak niets kapot van anderen, geen scheldwoorden.",
        )
        self.assertEqual(content["releases"][0]["version"], "2026.12")
        self.assertEqual(
            content["releases"][0]["title"],
            "Wat is er nieuw in Twijncraft?",
        )

    def test_existing_student_post_is_updated_to_changelog_once(self):
        with sqlite3.connect(self.database_path) as connection:
            connection.execute(
                """
                UPDATE releases
                SET title = 'Nieuwe update: bouw samen iets vets!', notes = 'Old copy'
                WHERE version = '2026.12'
                """
            )
            connection.execute(
                "DELETE FROM app_meta WHERE key = 'release_2026_12_player_changelog_v3'"
            )

        updated_app = create_app(self.config)
        releases = updated_app.test_client().get("/api/content").get_json()["releases"]

        self.assertEqual(
            releases[0]["title"],
            "Wat is er nieuw in Twijncraft?",
        )
        self.assertIn("hoeveel spelers", releases[0]["notes"])
        create_app(self.config)
        with sqlite3.connect(self.database_path) as connection:
            release_count = connection.execute(
                "SELECT COUNT(*) FROM releases WHERE version = '2026.12'"
            ).fetchone()[0]
        self.assertEqual(release_count, 1)

    def test_existing_database_is_migrated_for_homepage_info(self):
        legacy_path = self.web_root / "legacy.sqlite3"
        with sqlite3.connect(legacy_path) as connection:
            connection.executescript(
                """
                CREATE TABLE app_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
                INSERT INTO app_meta (key, value) VALUES ('content_seeded', '1');
                CREATE TABLE site_settings (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    announcement_enabled INTEGER NOT NULL,
                    announcement_title TEXT NOT NULL,
                    announcement_body TEXT NOT NULL
                );
                INSERT INTO site_settings
                    (id, announcement_enabled, announcement_title, announcement_body)
                VALUES (1, 1, 'Existing notice', 'Keep this text');
                """
            )

        legacy_config = {**self.config, "DATABASE_PATH": str(legacy_path)}
        app = create_app(legacy_config)
        content = app.test_client().get("/api/content").get_json()

        self.assertEqual(content["announcement"]["title"], "Existing notice")
        self.assertEqual(content["site_title"], "TWIJNCRAFT")
        self.assertEqual(content["server_host"], "127.0.0.1")
        self.assertEqual(
            content["homepage_info"]["rules"],
            "Wees aardig, maak niets kapot van anderen, geen scheldwoorden.",
        )
        legacy_client = app.test_client()
        csrf = legacy_client.get("/api/admin/session").get_json()["csrfToken"]
        login = legacy_client.post(
            "/api/admin/login",
            json={"password": "test-password"},
            headers={"X-CSRF-Token": csrf},
        )
        self.assertEqual(login.status_code, 200)
        self.assertTrue(legacy_client.get("/api/admin/setup").get_json()["completed"])
        create_app(legacy_config)
        with sqlite3.connect(legacy_path) as connection:
            release_count = connection.execute(
                "SELECT COUNT(*) FROM releases WHERE version = '2026.12'"
            ).fetchone()[0]
        self.assertEqual(release_count, 1)

    def test_homepage_and_admin_page_serve_built_files(self):
        homepage = self.client.get("/")
        admin_page = self.client.get("/admin")
        self.assertEqual(homepage.get_data(as_text=True), "homepage")
        self.assertEqual(admin_page.get_data(as_text=True), "admin page")
        homepage.close()
        admin_page.close()

    def test_admin_trailing_slash_redirect_keeps_forwarded_prefix(self):
        response = self.client.get(
            "/admin/", headers={"X-Forwarded-Prefix": "/client"}
        )

        self.assertEqual(response.status_code, 308)
        self.assertEqual(response.headers["Location"], "/client/admin")

    def test_service_worker_can_control_the_site_root(self):
        response = self.client.get("/sw.js")

        self.assertEqual(response.headers["Service-Worker-Allowed"], "/")
        self.assertEqual(response.headers["Cache-Control"], "no-cache")
        response.close()

    def test_service_worker_scope_includes_forwarded_prefix(self):
        response = self.client.get(
            "/sw.js", headers={"X-Forwarded-Prefix": "/client"}
        )

        self.assertEqual(response.headers["Service-Worker-Allowed"], "/client/")
        response.close()

    def test_player_count_requires_server_token_and_exposes_only_aggregate(self):
        rejected = self.client.post("/api/player-count", json={"players": 4})
        self.assertEqual(rejected.status_code, 401)

        accepted = self.client.post(
            "/api/player-count",
            json={"players": 4},
            headers={
                "Authorization": f"Bearer {self.config['PLAYER_COUNT_TOKEN']}"
            },
        )

        self.assertEqual(accepted.status_code, 200)
        form_accepted = self.client.post(
            "/api/player-count",
            data={"players": "5"},
            headers={
                "Authorization": f"Bearer {self.config['PLAYER_COUNT_TOKEN']}"
            },
        )
        self.assertEqual(form_accepted.status_code, 200)
        status = self.client.get("/api/server-status")
        self.assertEqual(
            {key: status.get_json()[key] for key in ("online", "players")},
            {"online": True, "players": 5},
        )
        self.assertIn("updated_at", status.get_json())

    def test_player_count_accepts_json_without_json_content_type(self):
        response = self.client.post(
            "/api/player-count",
            data=b'{"players":4}',
            headers={
                "Authorization": f"Bearer {self.config['PLAYER_COUNT_TOKEN']}"
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            self.client.get("/api/server-status").get_json()["players"],
            4,
        )

    def test_player_count_rejects_invalid_values(self):
        for value in (True, -1, 10001, 1.5, "3"):
            with self.subTest(value=value):
                response = self.client.post(
                    "/api/player-count",
                    json={"players": value},
                    headers={
                        "Authorization": f"Bearer {self.config['PLAYER_COUNT_TOKEN']}"
                    },
                )
                self.assertEqual(response.status_code, 400)

        invalid_form = self.client.post(
            "/api/player-count",
            data={"players": "not-a-number"},
            headers={
                "Authorization": f"Bearer {self.config['PLAYER_COUNT_TOKEN']}"
            },
        )
        self.assertEqual(invalid_form.status_code, 400)

    def test_old_player_count_is_reported_offline(self):
        self.client.post(
            "/api/player-count",
            json={"players": 4},
            headers={
                "Authorization": f"Bearer {self.config['PLAYER_COUNT_TOKEN']}"
            },
        )
        with sqlite3.connect(self.database_path) as connection:
            connection.execute(
                "UPDATE player_status SET updated_at = ? WHERE id = 1",
                (int(time.time()) - 46,),
            )

        status = self.client.get("/api/server-status")

        self.assertEqual(status.get_json()["online"], False)
        self.assertIsNone(status.get_json()["players"])

    def test_admin_content_requires_authentication(self):
        response = self.client.get("/api/admin/content")

        self.assertEqual(response.status_code, 401)

    def test_update_controls_require_admin_authentication(self):
        response = self.client.get("/api/admin/update")

        self.assertEqual(response.status_code, 401)

    def test_manual_update_requires_csrf_and_starts_only_the_fixed_action(self):
        csrf = self._login()
        missing_csrf = self.client.post("/api/admin/update/run", json={})
        self.assertEqual(missing_csrf.status_code, 403)

        with patch(
            "webapp.subprocess.run",
            return_value=subprocess.CompletedProcess(
                args=[],
                returncode=0,
                stdout=json.dumps({"started": True}),
                stderr="",
            ),
        ) as run:
            response = self.client.post(
                "/api/admin/update/run",
                json={},
                headers={"X-CSRF-Token": csrf},
            )

        self.assertEqual(response.status_code, 202)
        run.assert_called_once_with(
            ["sudo", "-n", "/test/twijncraft-update-control", "start"],
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )

    def test_automatic_update_toggle_validates_csrf_and_boolean(self):
        csrf = self._login()
        missing_csrf = self.client.put(
            "/api/admin/update/automatic", json={"enabled": True}
        )
        self.assertEqual(missing_csrf.status_code, 403)

        invalid = self.client.put(
            "/api/admin/update/automatic",
            json={"enabled": "yes"},
            headers={"X-CSRF-Token": csrf},
        )
        self.assertEqual(invalid.status_code, 400)

        with patch(
            "webapp.subprocess.run",
            return_value=subprocess.CompletedProcess(
                args=[],
                returncode=0,
                stdout=json.dumps({"automatic": True}),
                stderr="",
            ),
        ) as run:
            enabled = self.client.put(
                "/api/admin/update/automatic",
                json={"enabled": True},
                headers={"X-CSRF-Token": csrf},
            )

        self.assertEqual(enabled.status_code, 200)
        self.assertTrue(enabled.get_json()["automatic"])
        self.assertEqual(
            run.call_args.args[0],
            ["sudo", "-n", "/test/twijncraft-update-control", "auto-enable"],
        )

    def test_login_requires_csrf_token(self):
        response = self.client.post(
            "/api/admin/login", json={"password": "test-password"}
        )

        self.assertEqual(response.status_code, 403)

    def test_admin_can_save_shared_content_and_release_notes(self):
        csrf = self._login()
        content = {
            "announcement": {
                "enabled": True,
                "title": "Server update",
                "body": "The world is open!",
            },
            "homepage_info": {
                "how_to_play": "Explore.\nBuild together.",
                "rules": "Be kind.\nRespect other builds.",
            },
            "releases": [
                {
                    "version": "2026.12",
                    "date": "2026-12-01",
                    "title": "New event",
                    "notes": "A winter event is live.",
                }
            ],
        }
        response = self.client.put(
            "/api/admin/content",
            json=content,
            headers={"X-CSRF-Token": csrf},
        )

        self.assertEqual(response.status_code, 200)
        saved = self.client.get("/api/content").get_json()
        self.assertEqual(saved["announcement"], content["announcement"])
        self.assertEqual(saved["homepage_info"], content["homepage_info"])
        self.assertEqual(
            {key: value for key, value in saved["releases"][0].items() if key != "id"},
            content["releases"][0],
        )

        second_app = create_app(self.config)
        persisted = second_app.test_client().get("/api/content").get_json()
        self.assertEqual(persisted["announcement"], content["announcement"])
        self.assertEqual(persisted["site_title"], "TWIJNCRAFT")
        self.assertEqual(
            persisted["homepage_info"], content["homepage_info"]
        )
        self.assertEqual(persisted["releases"][0]["title"], "New event")

    def test_admin_can_block_website_launches_and_choose_theme(self):
        csrf = self._login()

        invalid = self.client.put(
            "/api/admin/site-settings",
            json={"join_blocked": True, "theme": []},
            headers={"X-CSRF-Token": csrf},
        )
        self.assertEqual(invalid.status_code, 400)

        response = self.client.put(
            "/api/admin/site-settings",
            json={"join_blocked": True, "theme": "forest"},
            headers={"X-CSRF-Token": csrf},
        )

        self.assertEqual(response.status_code, 200)
        content = self.client.get("/api/content").get_json()
        self.assertTrue(content["join_blocked"])
        self.assertEqual(content["theme"], "forest")

        content.pop("join_blocked")
        content.pop("theme")
        legacy_save = self.client.put(
            "/api/admin/content",
            json=content,
            headers={"X-CSRF-Token": csrf},
        )
        self.assertEqual(legacy_save.status_code, 200)
        saved = self.client.get("/api/content").get_json()
        self.assertTrue(saved["join_blocked"])
        self.assertEqual(saved["theme"], "forest")

    def test_admin_can_change_homepage_title(self):
        csrf = self._login()

        invalid = self.client.put(
            "/api/admin/site-settings",
            json={
                "join_blocked": False,
                "theme": "twilight",
                "site_title": "   ",
            },
            headers={"X-CSRF-Token": csrf},
        )
        self.assertEqual(invalid.status_code, 400)

        response = self.client.put(
            "/api/admin/site-settings",
            json={
                "join_blocked": False,
                "theme": "twilight",
                "site_title": "Mijn Twijncraft",
            },
            headers={"X-CSRF-Token": csrf},
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json()["site_title"], "Mijn Twijncraft")
        content = self.client.get("/api/content").get_json()
        self.assertEqual(content["site_title"], "Mijn Twijncraft")

    def test_admin_can_choose_each_supported_theme(self):
        csrf = self._login()

        for theme in ("twilight", "forest", "sunset", "ocean", "lavender", "ember"):
            with self.subTest(theme=theme):
                response = self.client.put(
                    "/api/admin/site-settings",
                    json={"join_blocked": False, "theme": theme},
                    headers={"X-CSRF-Token": csrf},
                )

                self.assertEqual(response.status_code, 200)
                self.assertEqual(
                    self.client.get("/api/content").get_json()["theme"],
                    theme,
                )

    def test_admin_can_change_server_address_used_by_public_targets(self):
        csrf = self._login()

        updated = self.client.put(
            "/api/admin/site-settings",
            json={
                "join_blocked": False,
                "theme": "twilight",
                "server_host": " 192.168.1.42 ",
            },
            headers={"X-CSRF-Token": csrf},
        )

        self.assertEqual(updated.status_code, 200)
        self.assertEqual(updated.get_json()["server_host"], "192.168.1.42")
        self.assertEqual(
            self.client.get("/api/content").get_json()["server_host"],
            "192.168.1.42",
        )
        self.assertEqual(
            self.client.get("/api/server-target").get_json(),
            {"host": "192.168.1.42", "port": 30000},
        )

        legacy_save = self.client.put(
            "/api/admin/site-settings",
            json={"join_blocked": False, "theme": "forest"},
            headers={"X-CSRF-Token": csrf},
        )
        self.assertEqual(legacy_save.status_code, 200)
        self.assertEqual(legacy_save.get_json()["server_host"], "192.168.1.42")

    def test_admin_rejects_non_ipv4_server_addresses(self):
        csrf = self._login()

        for host in ("", "luanti.example.com", "2001:db8::1", "300.1.2.3"):
            with self.subTest(host=host):
                response = self.client.put(
                    "/api/admin/site-settings",
                    json={
                        "join_blocked": False,
                        "theme": "twilight",
                        "server_host": host,
                    },
                    headers={"X-CSRF-Token": csrf},
                )
                self.assertEqual(response.status_code, 400)

        self.assertEqual(
            self.client.get("/api/server-target").get_json(),
            {"host": "127.0.0.1", "port": 30000},
        )

    def test_admin_password_change_requires_current_password_and_revokes_other_sessions(self):
        csrf = self._login()
        other_client = self.app.test_client()
        other_csrf = other_client.get("/api/admin/session").get_json()["csrfToken"]
        login = other_client.post(
            "/api/admin/login",
            json={"password": "test-password"},
            headers={"X-CSRF-Token": other_csrf},
        )
        self.assertEqual(login.status_code, 200)

        rejected = self.client.put(
            "/api/admin/password",
            json={
                "current_password": "wrong-password",
                "new_password": "new-password-123",
                "confirm_password": "new-password-123",
            },
            headers={"X-CSRF-Token": csrf},
        )
        self.assertEqual(rejected.status_code, 403)

        changed = self.client.put(
            "/api/admin/password",
            json={
                "current_password": "test-password",
                "new_password": "new-password-123",
                "confirm_password": "new-password-123",
            },
            headers={"X-CSRF-Token": csrf},
        )
        self.assertEqual(changed.status_code, 200)
        self.assertEqual(self.client.get("/api/admin/content").status_code, 200)
        self.assertEqual(other_client.get("/api/admin/content").status_code, 401)

        logout = self.client.post(
            "/api/admin/logout",
            headers={"X-CSRF-Token": changed.get_json()["csrfToken"]},
            json={},
        )
        self.assertEqual(logout.status_code, 200)
        login_csrf = self.client.get("/api/admin/session").get_json()["csrfToken"]
        old_password = self.client.post(
            "/api/admin/login",
            json={"password": "test-password"},
            headers={"X-CSRF-Token": login_csrf},
        )
        self.assertEqual(old_password.status_code, 401)
        new_password_csrf = self.client.get("/api/admin/session").get_json()["csrfToken"]
        new_password = self.client.post(
            "/api/admin/login",
            json={"password": "new-password-123"},
            headers={"X-CSRF-Token": new_password_csrf},
        )
        self.assertEqual(new_password.status_code, 200)

    def test_idle_admin_session_expires(self):
        self._login()
        with self.client.session_transaction() as admin_session:
            admin_session["last_activity"] = int(time.time()) - 31 * 60

        response = self.client.get("/api/admin/content")

        self.assertEqual(response.status_code, 401)

    def test_invalid_release_date_is_rejected(self):
        csrf = self._login()
        response = self.client.put(
            "/api/admin/content",
            json={
                "announcement": {"enabled": False, "title": "", "body": ""},
                "homepage_info": {
                    "how_to_play": "Explore.",
                    "rules": "Be kind.",
                },
                "releases": [
                    {
                        "version": "2026.12",
                        "date": "not-a-date",
                        "title": "Invalid",
                        "notes": "",
                    }
                ],
            },
            headers={"X-CSRF-Token": csrf},
        )

        self.assertEqual(response.status_code, 400)
        self.assertEqual(
            self.client.get("/api/content").get_json()["releases"][0]["version"],
            "2026.12",
        )


if __name__ == "__main__":
    unittest.main()
