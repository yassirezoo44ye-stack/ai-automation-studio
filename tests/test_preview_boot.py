import contextlib
import io
import unittest
from unittest.mock import patch

from app import preview_boot as gate

PWD_SENTINEL = "qa-dont-log-me"
FRONTEND = "https://flow-qa-preview.vercel.app"
SERVICE_ID = "srv-qa123"
BACKEND = "https://flow-qa-preview.onrender.com"
DATABASE_HOST = "dpg-qa123-a"
DATABASE_NAME = "flow_qa_preview"


def configuration():
    return {
        "RENDER_SERVICE_ID": SERVICE_ID,
        "FLOW_PREVIEW_SERVICE_ID": SERVICE_ID,
        "FLOW_PREVIEW_BACKEND_ORIGIN": BACKEND,
        "FLOW_PREVIEW_DB_HOST": DATABASE_HOST,
        "FLOW_PREVIEW_DB_NAME": DATABASE_NAME,
        "DATABASE_URL": f"postgresql://qa:{PWD_SENTINEL}@{DATABASE_HOST}/{DATABASE_NAME}",
        "FRONTEND_URL": FRONTEND,
        "APP_URL": BACKEND,
        "EXTRA_CORS_ORIGINS": FRONTEND,
        "SESSION_SECRET": "local-test-placeholder-value-only-for-this-check",
    }


class GuardTests(unittest.TestCase):
    def test_only_exact_preview_starts_uvicorn(self):
        env = configuration()
        env["DATABASE_URL"] += "?sslmode=require"
        with patch.dict("os.environ", env, clear=True), patch("os.execv") as execv:
            self.assertEqual(gate.main(), 0)
            self.assertIn("app_main:app", execv.call_args.args[1])

    def test_production_database_never_starts_the_application(self):
        env = configuration()
        env["DATABASE_URL"] = env["DATABASE_URL"].replace(DATABASE_HOST, "dpg-otherinstance-a")
        err = io.StringIO()
        with patch.dict("os.environ", env, clear=True), patch("os.execv") as execv, contextlib.redirect_stderr(err):
            self.assertEqual(gate.main(), 1)
            execv.assert_not_called()
        self.assertNotIn(PWD_SENTINEL, err.getvalue())

    def test_missing_preview_allowlist_refused(self):
        self.reject(FLOW_PREVIEW_DB_HOST="")
        self.reject(FLOW_PREVIEW_BACKEND_ORIGIN=gate.PROD_BACKEND)

    def test_other_service_refused(self):
        self.reject(RENDER_SERVICE_ID="srv-other")

    def test_production_frontend_refused(self):
        self.reject(FRONTEND_URL=f"https://{gate.PROD_FRONTEND}")

    def test_production_app_url_refused(self):
        self.reject(APP_URL="https://ai-automation-studio-viio.onrender.com")

    def test_wildcard_or_production_cors_refused(self):
        self.reject(EXTRA_CORS_ORIGINS="*")
        self.reject(EXTRA_CORS_ORIGINS=f"{FRONTEND},https://{gate.PROD_FRONTEND}")

    def test_other_database_on_same_instance_refused(self):
        self.reject(DATABASE_URL=configuration()["DATABASE_URL"].replace(DATABASE_NAME, "aistudio"))

    def test_query_host_override_refused(self):
        self.reject(DATABASE_URL=configuration()["DATABASE_URL"]+"?host=dpg-otherinstance-a")
        self.reject(DATABASE_URL=configuration()["DATABASE_URL"]+"?sslmode=require&host=other")

    def test_shared_integrations_refused(self):
        for key in gate.BLOCKED_ENV:
            self.reject(**{key: "test-placeholder"})

    def test_missing_connection_or_unparseable_port_refused(self):
        self.reject(DATABASE_URL="")
        self.reject(DATABASE_URL=configuration()["DATABASE_URL"].replace(DATABASE_HOST, DATABASE_HOST+":oops"))
        self.reject(PORT="70000")

    def reject(self, **changes):
        with self.assertRaises(ValueError):
            gate.verify(configuration() | changes)


if __name__ == "__main__":
    unittest.main(verbosity=2)
