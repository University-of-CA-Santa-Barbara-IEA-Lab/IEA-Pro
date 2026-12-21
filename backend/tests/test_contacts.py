import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, Mock

from fastapi.testclient import TestClient
from app import db, gmail
from app.config import Settings
from app.main import app


class ContactTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        settings = Settings(_env_file=None, database_path=str(Path(directory.name) / "contacts.db"))
        patcher = patch.object(db, "get_settings", return_value=settings)
        patcher.start()
        self.addCleanup(patcher.stop)
        db.init_db()
        self.client = TestClient(app)
        self.addCleanup(self.client.close)

    def save(self, workspace="one", name="Wonsik", email="wonsikoh1@gmail.com"):
        response = self.client.post(f"/api/contacts/{workspace}", json={"name": name, "email": email})
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def test_saved_contact_resolves_without_gmail_and_persists(self):
        contact = self.save(name=" Wonsik ", email=" wonsikoh1@gmail.com ")
        db.init_db()
        self.assertEqual(self.client.get("/api/contacts/one").json()["contacts"], [contact])
        with patch.object(gmail, "_service") as service:
            response = self.client.post("/api/gmail/one/resolve-recipient", json={"name": " WOnSiK "})
            self.assertEqual(response.status_code, 200)
            result = response.json()
            self.assertEqual(result["matches"][0]["email"], "wonsikoh1@gmail.com")
            self.assertEqual(result["matches"][0]["match_type"], "exact")
            self.assertFalse(result["ambiguous"])
            service.assert_not_called()

    def test_duplicate_email_updates_name_and_isolated_delete(self):
        contact = self.save()
        updated = self.save(name="Wonsik Oh", email="WONSIKOH1@gmail.com")
        self.assertEqual(updated["id"], contact["id"])
        self.assertEqual(updated["name"], "Wonsik Oh")
        self.assertEqual(self.client.get("/api/contacts/two").json()["contacts"], [])
        self.assertEqual(self.client.delete(f'/api/contacts/two/{contact["id"]}').status_code, 404)
        self.assertEqual(len(self.client.get("/api/contacts/one").json()["contacts"]), 1)
        self.assertEqual(self.client.delete(f'/api/contacts/one/{contact["id"]}').status_code, 200)
        self.assertEqual(self.client.get("/api/contacts/one").json()["contacts"], [])

    def test_ambiguity_survives_result_limit_and_partial_is_labeled(self):
        self.save()
        self.save(email="other@example.com")
        result = gmail.resolve_recipient("one", "Wonsik", max_results=1)
        self.assertEqual(len(result["matches"]), 1)
        self.assertTrue(result["ambiguous"])
        self.assertEqual(gmail.resolve_recipient("one", "Wons")["matches"][0]["match_type"], "partial")

    def test_exact_contact_takes_priority_over_partial(self):
        self.save()
        self.save(name="Wonsik Kim", email="other@example.com")
        result = gmail.resolve_recipient("one", "Wonsik")
        self.assertFalse(result["ambiguous"])
        self.assertEqual(result["matches"][0]["email"], "wonsikoh1@gmail.com")

    def test_no_saved_match_falls_back_to_gmail(self):
        self.save(workspace="two")
        service = Mock()
        service.users.return_value.messages.return_value.list.return_value.execute.return_value = {"messages": []}
        with patch.object(gmail, "_service", return_value=service) as connect:
            result = gmail.resolve_recipient("one", "Wonsik")
            connect.assert_called_once_with("one")
            self.assertEqual(result["matches"], [])

    def test_invalid_contacts_are_rejected(self):
        for name, email in [(" ", "a@example.com"), ("Wonsik", "not-email"), ("Wonsik", "a@example.com\r\nBcc: x@y.com"), ("Wonsik", "a@example.com,b@example.com")]:
            response = self.client.post("/api/contacts/one", json={"name": name, "email": email})
            self.assertEqual(response.status_code, 422)


if __name__ == "__main__":
    unittest.main()
