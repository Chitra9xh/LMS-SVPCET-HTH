"""Dashboard serving and read-only rover interface checks."""

import os
import tempfile
import unittest
from html.parser import HTMLParser
from pathlib import Path
from unittest.mock import patch

from backend.app import create_app

FONTS = ("/fonts/outfit.woff2", "/fonts/playfair-display.woff2")


class DashboardMarkup(HTMLParser):
    def __init__(self):
        super().__init__()
        self.assets = []
        self.controls = []
        self.in_controls = False

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "script":
            self.assets.append(attrs.get("src"))
        if tag == "link" and attrs.get("rel") == "stylesheet":
            self.assets.append(attrs.get("href"))
        if tag == "fieldset":
            self.in_controls = "disabled" in attrs
        if tag == "button" and self.in_controls:
            self.controls.append(attrs)

    def handle_endtag(self, tag):
        if tag == "fieldset":
            self.in_controls = False


class DashboardTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.lan = "http://192.168.50.2:5000"
        env = {"LMS_LAPTOP_URL": self.lan, "LMS_DB_PATH": str(Path(directory.name) / "test.db")}
        with patch.dict(os.environ, env, clear=True):
            app = create_app()
        app.testing = True
        self.client = app.test_client()
        self.addCleanup(app.extensions["telemetry"]._db.close)

    def fetch(self, path):
        with self.client.get(path) as response:
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.headers["Cache-Control"], "no-store")
            return response.mimetype, response.get_data(as_text=True)

    def test_dashboard_loads_only_local_assets(self):
        mime, page = self.fetch("/")
        self.assertEqual(mime, "text/html")
        markup = DashboardMarkup()
        markup.feed(page)
        self.assertCountEqual(markup.assets, ["app.js", "style.css"])
        self.assertEqual(self.fetch("/style.css")[0], "text/css")
        self.assertIn(self.fetch("/app.js")[0], ("application/javascript", "text/javascript"))
        for path in FONTS:
            with self.client.get(path) as response:
                self.assertEqual(response.status_code, 200)
                self.assertTrue(response.data.startswith(b"wOF2"))
        for path in ("/backend/app.py", "/.env", "/dashboard/index.html"):
            self.assertEqual(self.client.get(path).status_code, 404)

    def test_dashboard_and_assets_require_loopback_and_own_origin(self):
        denied = (
            {"base_url": self.lan, "environ_overrides": {"REMOTE_ADDR": "192.168.50.3"}},
            {"headers": {"Origin": "https://foreign.invalid"}},
            {"base_url": "http://foreign.invalid"},
        )
        for path in ("/", "/style.css", "/app.js", *FONTS):
            for options in denied:
                with self.subTest(path=path, options=options):
                    response = self.client.get(path, **options)
                    self.assertEqual(response.status_code, 403)
                    self.assertEqual(response.json["error"]["code"], "forbidden")

    def test_rover_controls_are_disabled_before_scripts_load(self):
        markup = DashboardMarkup()
        markup.feed(self.fetch("/")[1])
        self.assertEqual(len(markup.controls), 7)
        for button in markup.controls:
            self.assertIn("disabled", button)
            self.assertEqual(button["type"], "button")
            self.assertNotIn("onclick", button)
        script = self.fetch("/app.js")[1]
        self.assertIn("/api/rover/status", script)
        self.assertNotIn("/api/rover/command", script)
        self.assertNotIn("/api/rover/frame", script)
