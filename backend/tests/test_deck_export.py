from pathlib import Path
import unittest
from unittest.mock import patch

from app import deck_export


class DeckExportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.library = Path(__file__).resolve().parents[2] / "presentation-library"
        cls.collection = "Project A Yield Monitoring Week 52"
        cls.records = []
        for path in (cls.library / cls.collection).rglob("*"):
            if path.is_file():
                cls.records.append({
                    "filename": path.name,
                    "relative_path": path.relative_to(cls.library).as_posix(),
                    "storage_path": str(path),
                })

    def test_complete_collection_follows_story_order(self):
        with patch.object(deck_export, "file_records_with_storage", return_value=self.records):
            segments = deck_export._segments("workspace", self.collection, [])
        self.assertEqual(len(segments), 10)
        self.assertEqual(segments[0]["path"], "executive_summary.md")
        self.assertEqual(segments[-1]["path"], "recommended_actions.md")
        self.assertTrue(any(segment["charts"] for segment in segments))

    def test_focused_collection_accepts_search_segment_path(self):
        selected = ["bkm_analysis/finding_8"]
        with patch.object(deck_export, "file_records_with_storage", return_value=self.records):
            segments = deck_export._segments("workspace", self.collection, selected)
        self.assertEqual([segment["path"] for segment in segments], selected)

    def test_unknown_segment_is_rejected(self):
        with patch.object(deck_export, "file_records_with_storage", return_value=self.records):
            with self.assertRaisesRegex(ValueError, "Selected segments were not found"):
                deck_export._segments("workspace", self.collection, ["not-a-segment"])

    def test_image_chart_uses_generator_contract_key(self):
        collection = "Collection"
        records = [
            {
                "filename": "presentation.json",
                "relative_path": f"{collection}/finding/presentation.json",
                "storage_path": "/tmp/presentation.json",
            },
            {
                "filename": "chart.png",
                "relative_path": f"{collection}/finding/chart.png",
                "storage_path": "/tmp/chart.png",
            },
        ]
        with (
            patch.object(deck_export, "file_records_with_storage", return_value=records),
            patch.object(deck_export, "_read_json", return_value={"items": []}),
        ):
            segments = deck_export._segments("workspace", collection, [])

        image = segments[0]["charts"][0]
        self.assertEqual(image["imagePath"], "/tmp/chart.png")
        self.assertNotIn("image_path", image)


if __name__ == "__main__":
    unittest.main()
