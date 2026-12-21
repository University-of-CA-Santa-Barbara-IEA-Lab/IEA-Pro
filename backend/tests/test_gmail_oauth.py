import json
import base64
import hashlib
import sqlite3
import tempfile
import unittest
from urllib.parse import parse_qs, urlsplit
from unittest.mock import Mock, patch

from app import db, gmail, google_auth
from app.config import Settings


class GmailOAuthTests(unittest.TestCase):
    def setUp(self):
        settings = Settings(
            _env_file=None,
            google_client_id="test-client",
            google_client_secret="test-secret",
            google_redirect_uri="http://localhost:8000/api/gmail/callback",
        )
        for name, kwargs in [
            ("get_settings", {"return_value": settings}),
            ("consume_oauth_state", {"return_value": {"session_id": "workspace", "code_verifier": "v" * 64}}),
            ("save_gmail_credentials", {}),
        ]:
            target = google_auth
            mapped = "save_google_credentials" if name == "save_gmail_credentials" else name
            patcher = patch.object(target, mapped, **kwargs)
            setattr(self, name, patcher.start())
            self.addCleanup(patcher.stop)

    def test_http_callback_exchanges_code_over_https(self):
        response = Mock(text=json.dumps({
            "access_token": "test-token", "token_type": "Bearer",
            "refresh_token": "test-refresh", "expires_in": 3600,
        }))
        # Keep the real OAuthlib parsing and transport checks; mock only HTTP I/O.
        with patch("requests_oauthlib.OAuth2Session.request", return_value=response) as request:
            result = gmail.finish_oauth(
                "expected", "http://localhost:8000/api/gmail/callback?state=expected&code=a%2Bb"
            )
        self.assertEqual(result, "workspace")
        self.assertEqual(request.call_args.kwargs["url"], "https://oauth2.googleapis.com/token")
        self.assertEqual(dict(request.call_args.kwargs["data"])["code"], "a+b")
        self.assertEqual(dict(request.call_args.kwargs["data"])["code_verifier"], "v" * 64)
        self.consume_oauth_state.assert_called_once_with("expected")
        self.save_gmail_credentials.assert_called_once()

    def test_invalid_callbacks_do_not_exchange_or_save_tokens(self):
        for query in [
            "state=wrong&code=x", "code=x", "state=expected&state=wrong&code=x",
            "state=expected", "state=expected&code=", "state=expected&code=x&code=y",
            "state=expected&error=access_denied",
        ]:
            with self.subTest(query=query), patch.object(google_auth.Flow, "fetch_token") as fetch:
                with self.assertRaises(RuntimeError):
                    gmail.finish_oauth("expected", f"http://localhost/callback?{query}")
                fetch.assert_not_called()
        self.save_gmail_credentials.assert_not_called()

    def test_expired_or_reused_state_does_not_exchange_tokens(self):
        self.consume_oauth_state.return_value = None
        with patch.object(google_auth.Flow, "fetch_token") as fetch:
            with self.assertRaisesRegex(RuntimeError, "Invalid or expired"):
                gmail.finish_oauth("expected", "http://localhost/callback?state=expected&code=x")
            fetch.assert_not_called()
        self.save_gmail_credentials.assert_not_called()


class GmailPKCEPersistenceTests(unittest.TestCase):
    def test_existing_database_migration_and_pkce_round_trip(self):
        with tempfile.TemporaryDirectory() as directory:
            path = f"{directory}/test.db"
            with sqlite3.connect(path) as conn:
                conn.execute("CREATE TABLE oauth_states (state TEXT PRIMARY KEY, session_id TEXT NOT NULL, created_at TEXT NOT NULL)")
                conn.execute("INSERT INTO oauth_states VALUES ('legacy', 'workspace', 'old')")
            settings = Settings(
                _env_file=None, database_path=path,
                google_client_id="test-client", google_client_secret="test-secret",
                google_redirect_uri="http://localhost:8000/api/gmail/callback",
            )
            with patch.object(db, "get_settings", return_value=settings), patch.object(google_auth, "get_settings", return_value=settings):
                db.init_db()
                db.init_db()  # Migration must also be safe on later startups.
                with self.assertRaisesRegex(RuntimeError, "connect Google again"):
                    gmail.finish_oauth("legacy", "http://localhost/callback?state=legacy&code=x")
                params = parse_qs(urlsplit(gmail.start_oauth("workspace")).query)
                state = params["state"][0]
                with db.connect() as conn:
                    verifier = conn.execute("SELECT code_verifier FROM oauth_states WHERE state=?", (state,)).fetchone()[0]
                challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
                self.assertEqual(params["code_challenge"], [challenge])
                self.assertEqual(params["code_challenge_method"], ["S256"])
                response = Mock(text=json.dumps({"access_token": "test-token", "token_type": "Bearer", "expires_in": 3600}))
                with patch("requests_oauthlib.OAuth2Session.request", return_value=response) as request:
                    callback = f"http://localhost:8000/api/gmail/callback?state={state}&code=test-code"
                    self.assertEqual(gmail.finish_oauth(state, callback), "workspace")
                    self.assertEqual(dict(request.call_args.kwargs["data"])["code_verifier"], verifier)
                    with self.assertRaisesRegex(RuntimeError, "Invalid or expired"):
                        gmail.finish_oauth(state, callback)
                    request.assert_called_once()
                self.assertIsNotNone(db.get_gmail_credentials("workspace"))
                self.assertIsNone(db.consume_oauth_state(state))
