import tempfile
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient

from app import db
from app.config import Settings
from app.main import app


class WorkspaceInstructionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.settings = Settings(
            _env_file=None,
            database_path=f"{self.temp.name}/test.db",
            upload_dir=f"{self.temp.name}/uploads",
        )
        self.patch = patch.object(db, "get_settings", return_value=self.settings)
        self.patch.start()
        db.init_db()
        self.client = TestClient(app)

    def tearDown(self):
        self.patch.stop()
        self.temp.cleanup()

    def test_guidance_inherits_from_workspace_to_selected_folder(self):
        db.upsert_workspace_instruction("w", "", "Use a concise executive tone.", True)
        db.upsert_workspace_instruction("w", "Yield", "Start with the executive summary.", True)
        db.upsert_workspace_instruction("w", "Yield/Project A", "Pause after Finding 4.", True)
        db.upsert_workspace_instruction("other", "", "Must not leak.", True)

        effective = db.list_effective_workspace_instructions("w", "Yield/Project A/Week 52")
        self.assertEqual(
            [(item["folder_path"], item["content"]) for item in effective],
            [
                ("", "Use a concise executive tone."),
                ("Yield", "Start with the executive summary."),
                ("Yield/Project A", "Pause after Finding 4."),
            ],
        )

    def test_http_create_disable_delete_and_file_context(self):
        response = self.client.put("/api/workspaces/w/instructions", json={
            "folder_path": "Yield/Project A",
            "content": "After Finding 4, ask whether to continue into BKM.",
            "enabled": True,
        })
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["instruction"]["folder_path"], "Yield/Project A")
        self.assertEqual(len(response.json()["effective"]), 1)

        files = self.client.get("/api/workspaces/w/files", params={"folder": "Yield/Project A"})
        self.assertEqual(files.status_code, 200, files.text)
        self.assertEqual(files.json()["briefing_guidance"]["effective"][0]["content"], "After Finding 4, ask whether to continue into BKM.")

        disabled = self.client.put("/api/workspaces/w/instructions", json={
            "folder_path": "Yield/Project A",
            "content": "After Finding 4, ask whether to continue into BKM.",
            "enabled": False,
        })
        self.assertEqual(disabled.status_code, 200, disabled.text)
        self.assertEqual(disabled.json()["effective"], [])
        self.assertEqual(disabled.json()["instruction"]["enabled"], 0)

        deleted = self.client.delete("/api/workspaces/w/instructions", params={"folder": "Yield/Project A"})
        self.assertEqual(deleted.status_code, 200, deleted.text)
        self.assertTrue(deleted.json()["deleted"])
        self.assertIsNone(deleted.json()["instruction"])

    def test_rejects_unsafe_and_oversized_guidance(self):
        for folder in ("../outside", "/absolute", "Yield//Project A", "Yield/./Project A"):
            with self.subTest(folder=folder):
                response = self.client.put("/api/workspaces/w/instructions", json={
                    "folder_path": folder, "content": "Test", "enabled": True,
                })
                self.assertEqual(response.status_code, 400, response.text)
        response = self.client.put("/api/workspaces/w/instructions", json={
            "folder_path": "", "content": "x" * 8001, "enabled": True,
        })
        self.assertEqual(response.status_code, 422, response.text)


if __name__ == "__main__":
    unittest.main()
