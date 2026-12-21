import io
import json
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from fastapi import UploadFile
from fastapi.testclient import TestClient
from pypdf import PdfWriter
from app import code_interpreter_chart, db, knowledge
from app.config import Settings
from app.main import app


class ProjectKnowledgeTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.settings = Settings(_env_file=None, database_path=f"{self.temp.name}/test.db", upload_dir=f"{self.temp.name}/uploads")
        self.indexed_docs: dict[str, dict] = {}

        async def index_document(workspace_id, file_id, relative_path, file_kind, text, attributes=None):
            db.set_workspace_vector_store(workspace_id, f"vs-{workspace_id}")
            remote_id = f"remote-{file_id}"
            self.indexed_docs[remote_id] = {
                "workspace_id": workspace_id, "local_file_id": file_id,
                "relative_path": relative_path, "kind": file_kind, "text": text, "attributes": attributes or {},
            }
            return remote_id

        async def search_vector_store(vector_store_id, query, max_results, filters=None):
            workspace_id = vector_store_id.removeprefix("vs-")
            matches = []
            for remote_id, item in self.indexed_docs.items():
                query_tokens = set(re.findall(r"[a-z0-9]+", query.lower()))
                overlap = len(query_tokens & set(re.findall(r"[a-z0-9]+", item["text"].lower())))
                if item["workspace_id"] != workspace_id or overlap == 0:
                    continue
                if filters and filters.get("type") == "eq" and item["attributes"].get(filters.get("key")) != filters.get("value"):
                    continue
                matches.append({
                    "file_id": remote_id, "score": min(.99, .5 + overlap / max(1, len(query_tokens))),
                    "attributes": {"local_file_id": item["local_file_id"], **item["attributes"]},
                    "content": [{"type": "text", "text": item["text"]}],
                })
            return matches[:max_results]

        async def delete_remote_file(remote_id):
            self.indexed_docs.pop(remote_id, None)

        self.patches = [
            patch.object(db, "get_settings", return_value=self.settings),
            patch.object(knowledge, "get_settings", return_value=self.settings),
            patch.object(code_interpreter_chart, "get_settings", return_value=self.settings),
            patch.object(knowledge, "_index_document", side_effect=index_document),
            patch.object(knowledge, "_search_vector_store", side_effect=search_vector_store),
            patch.object(knowledge, "_delete_remote_file", side_effect=delete_remote_file),
            patch.object(knowledge, "_describe_image", new=AsyncMock(return_value="Title: PNG yield chart\nA line chart with rising yield.")),
        ]
        for p in self.patches: p.start()
        db.init_db()

    def tearDown(self):
        for p in reversed(self.patches): p.stop()
        self.temp.cleanup()

    async def upload(self, path, text, workspace="w"):
        return await knowledge.ingest_upload(workspace, UploadFile(filename=path.split("/")[-1], file=io.BytesIO(text.encode())), path)

    async def test_scope_paths_versions_and_chart_roundtrip(self):
        await self.upload("Yield/Alpha/summary.md", "Yield fell. See trend.plotly.json.")
        await self.upload("Yield/Beta/summary.md", "Different project evidence")
        await self.upload("Wafermap/Alpha/data.csv", "x,y,bin\n1,2,fail")
        figure = {"data": [{"type": "scatter", "x": [1, 2], "y": [96, 94], "name": "Yield"}], "layout": {"title": {"text": "Yield trend"}}}
        chart = await self.upload("Yield/Alpha/trend.plotly.json", json.dumps(figure))
        self.assertEqual(chart["file_kind"], "plotly")
        self.assertEqual(chart["chart_title"], "Yield trend")
        self.assertEqual(knowledge.get_chart("w", chart["id"])["figure"], figure)
        self.assertIsNone(knowledge.get_chart("other", chart["id"]))
        results = await knowledge.search_files("w", "yield", folder="Yield/Alpha")
        self.assertEqual(len(results), 2)
        self.assertTrue(all(r["relative_path"].startswith("Yield/Alpha/") for r in results))
        self.assertEqual(len(knowledge.list_files("w", folder="Yield/Beta")), 1)
        await self.upload("Yield/Alpha/summary.md", "Updated findings")
        self.assertEqual(len(knowledge.list_files("w", folder="Yield/Alpha")), 3)
        self.assertTrue(await knowledge.remove_file("w", chart["id"]))
        self.assertIsNone(knowledge.get_chart("w", chart["id"]))

    async def test_invalid_paths_and_json_leave_no_records(self):
        for path in ("../outside.md", "/tmp/x.md", "P/../x.md", "P//x.md"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                await self.upload(path, "test")
        for content in ("{bad", '{"data": "wrong"}', '{"data": [], "layout": {}}', '{"data": [{}], "layout": []}'):
            with self.subTest(content=content), self.assertRaises(ValueError):
                await self.upload("P/S/bad.plotly.json", content)
        self.assertEqual(knowledge.list_files("w"), [])
        self.assertEqual(list(Path(self.settings.upload_dir).rglob("*.*")), [])

    async def test_uploaded_presentation_manifest_resolves_sibling_layout(self):
        markdown = await self.upload("Reports/finding_5/finding_5.md", "# Finding 5\nNew BKM volume.")
        figure = {"data": [{"type": "bar", "x": ["W52"], "y": [31]}], "layout": {"title": "BKM volume"}}
        chart = await self.upload("Reports/finding_5/volume.plotly.json", json.dumps(figure))
        manifest = await self.upload("Reports/finding_5/presentation.json", json.dumps({
            "version": 1,
            "items": [
                {"file": "finding_5.md", "role": "narrative", "span": 5},
                {"file": "volume.plotly.json", "role": "chart", "span": 7},
            ],
        }))
        self.assertEqual(manifest["file_kind"], "presentation")
        self.assertEqual(manifest["openai_file_id"], "")

        results = await knowledge.search_files("w", "New BKM volume")
        self.assertEqual(len(results), 1)
        segment = results[0]
        self.assertEqual([item["file_id"] for item in segment["presentation"]["items"]], [markdown["id"], chart["id"]])
        self.assertEqual([item["span"] for item in segment["presentation"]["items"]], [5, 7])
        self.assertNotIn(manifest["id"], {item["id"] for item in segment["files"]})

    async def test_free_form_folders_and_shallow_uploads(self):
        root_file = await self.upload("notes.md", "Root note")
        shallow_file = await self.upload("Research/source.md", "Nested once")
        deep_file = await self.upload("Archive/2026/Q3/results.md", "Nested freely")
        self.assertEqual(root_file["relative_path"], "notes.md")
        self.assertEqual(shallow_file["relative_path"], "Research/source.md")
        self.assertEqual(deep_file["relative_path"], "Archive/2026/Q3/results.md")
        self.assertEqual(
            [folder["path"] for folder in db.list_workspace_folders("w")],
            ["Archive", "Archive/2026", "Archive/2026/Q3", "Research"],
        )

        db.create_workspace_folder("w", knowledge.normalize_path("Empty/Subfolder"))
        self.assertIn("Empty/Subfolder", [folder["path"] for folder in db.list_workspace_folders("w")])

        client = TestClient(app)
        response = client.post("/api/workspaces/w/folders", json={"path": "Empty/Another"})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIn("Empty/Another", [folder["path"] for folder in client.get("/api/workspaces/w/folders").json()["folders"]])

    async def test_remove_folder_deletes_descendants_but_not_similar_siblings(self):
        first = await self.upload("Reports/Q3/summary.md", "Third-quarter summary")
        second = await self.upload("Reports/Q3/charts/yield.md", "Yield chart notes")
        sibling = await self.upload("Reports-Archive/Q3/keep.md", "Keep this archive")
        db.create_workspace_folder("w", "Reports/Q3/Empty")
        db.upsert_workspace_instruction("w", "Reports/Q3", "Summarize this folder.", True)
        db.upsert_workspace_instruction("w", "Reports/Q3/charts", "Start with yield.", True)
        db.upsert_workspace_instruction("w", "Reports-Archive", "Keep this guidance.", True)

        client = TestClient(app)
        response = client.delete("/api/workspaces/w/folders", params={"path": "Reports/Q3"})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["files_deleted"], 2)
        self.assertEqual(response.json()["folders_deleted"], 3)
        self.assertIsNone(db.get_file_record("w", first["id"]))
        self.assertIsNone(db.get_file_record("w", second["id"]))
        self.assertIsNotNone(db.get_file_record("w", sibling["id"]))
        self.assertIsNone(db.get_workspace_instruction("w", "Reports/Q3"))
        self.assertIsNone(db.get_workspace_instruction("w", "Reports/Q3/charts"))
        self.assertIsNotNone(db.get_workspace_instruction("w", "Reports-Archive"))
        self.assertEqual(
            [folder["path"] for folder in db.list_workspace_folders("w")],
            ["Reports", "Reports-Archive", "Reports-Archive/Q3"],
        )
        self.assertIn(f"remote-{sibling['id']}", self.indexed_docs)

    async def test_html_examples_upload_and_chart_roundtrip(self):
        examples = Path(__file__).resolve().parents[2] / "examples"
        if not examples.exists():
            self.skipTest("optional examples fixture is not present")
        charts = list(examples.rglob("*.html"))
        self.assertEqual(len(charts), 4)
        for path in charts:
            content = path.read_text()
            chart = await self.upload(path.relative_to(examples).as_posix(), content)
            self.assertEqual(chart["file_kind"], "plotly")
            figure = knowledge.get_chart("w", chart["id"])["figure"]
            self.assertEqual(chart["chart_title"], figure["layout"]["title"]["text"])
            self.assertTrue(figure["data"])
            self.assertEqual(chart["chunk_count"], 1)
            self.assertIsNone(knowledge.get_chart("other", chart["id"]))

    async def test_html_without_figure_and_invalid_embedded_data(self):
        document = await self.upload("notes.html", "<h1>Ordinary HTML</h1>")
        self.assertEqual(document["file_kind"], "document")
        for payload in ("{bad", '{"data": []}', '{"data": [{}], "layout": []}'):
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                await self.upload("bad.html", '<script id="plotly-figure" type="application/json">' + payload + '</script>')
        self.assertEqual(len(knowledge.list_files("w")), 1)

    async def test_standard_plotly_html_and_png_chart_roundtrip(self):
        html = '<div id="plot"></div><script>Plotly.newPlot("plot", [{"type":"bar","x":["A"],"y":[4]}], {"title":{"text":"HTML bins"}});</script>'
        chart = await self.upload("Charts/bins.html", html)
        self.assertEqual(chart["file_kind"], "plotly")
        self.assertEqual(knowledge.get_chart("w", chart["id"])["figure"]["layout"]["title"]["text"], "HTML bins")

        png = await knowledge.ingest_upload(
            "w", UploadFile(filename="yield.png", file=io.BytesIO(b"fake-png")),
            "Charts/yield.png",
        )
        self.assertEqual(png["file_kind"], "image")
        self.assertEqual(knowledge.get_asset("w", png["id"])["mime_type"], "image/png")
        results = await knowledge.search_files("w", "rising yield")
        self.assertEqual(results[0]["file_id"], png["id"])

    async def test_prepared_collection_returns_complete_atomic_segments(self):
        library = Path(self.temp.name) / "prepared"
        finding_one = library / "Project A" / "test_program_analysis" / "finding_1"
        finding_two = library / "Project A" / "bkm_analysis" / "finding_2"
        finding_one.mkdir(parents=True)
        finding_two.mkdir(parents=True)
        (library / "Project A" / "readme.md").write_text("# Perspective\nAdapt the story to the audience.")
        (finding_one / "finding_1.md").write_text("# Finding 1\nYield improved.")
        (finding_two / "finding_2.md").write_text("# Finding 2\nA new BKM reduced yield.")
        (library / "Project A" / "knowledge_graph.json").write_text(json.dumps({
            "nodes": [
                {"id": "finding_1", "path": "test_program_analysis/finding_1", "kind": "finding", "topic": "overall_yield"},
                {"id": "finding_2", "path": "bkm_analysis/finding_2", "kind": "finding", "topic": "bkm_yield"},
            ],
            "edges": [{"from": "finding_2", "to": "finding_1", "relation": "complicates", "reason": "BKM loss is hidden by the aggregate."}],
        }))
        project_b = library / "Project B" / "bkm_analysis" / "finding_5"
        project_b.mkdir(parents=True)
        (project_b / "finding_5.md").write_text("# Project B BKM\nProject B yield declined and uses BKM 22C.")
        figure = {"data": [{"type": "bar", "x": ["A"], "y": [92]}], "layout": {"title": "Yield"}}
        (finding_one / "yield.plotly.json").write_text(json.dumps(figure))
        (finding_one / "presentation.json").write_text(json.dumps({
            "version": 1,
            "items": [
                {"file": "finding_1.md", "role": "narrative", "span": 5},
                {"file": "yield.plotly.json", "role": "chart", "span": 7},
            ],
        }))
        self.settings.content_library_dir = str(library)

        results = await knowledge.search_files("w", "what happened to Project A")
        by_path = {item["segment_path"]: item for item in results}
        segment = by_path["Project A/test_program_analysis/finding_1"]
        self.assertEqual(len(segment["files"]), 2)
        self.assertEqual({item["file_kind"] for item in segment["files"]}, {"document", "plotly"})
        self.assertIn("Yield improved", segment["text"])
        self.assertNotIn("presentation.json", segment["text"])
        self.assertEqual(segment["presentation_error"], "")
        self.assertEqual(
            [(item["filename"], item["role"], item["span"]) for item in segment["presentation"]["items"]],
            [("finding_1.md", "narrative", 5), ("yield.plotly.json", "chart", 7)],
        )
        self.assertEqual(
            {item["file_kind"] for item in knowledge.list_files("w") if item["filename"] == "presentation.json"},
            {"presentation"},
        )
        self.assertIn("Project A/bkm_analysis/finding_2", by_path)
        self.assertIn("Project A/readme.md", by_path)

        chart_id = next(item["id"] for item in segment["files"] if item["file_kind"] == "plotly")
        self.assertEqual(knowledge.get_chart("w", chart_id)["figure"], figure)
        markdown_id = next(item["id"] for item in segment["files"] if item["file_kind"] == "document")
        document = knowledge.get_document("w", markdown_id)
        self.assertEqual(document["text"], "# Finding 1\nYield improved.")
        response = TestClient(app).get(f"/api/workspaces/w/files/{markdown_id}/content")
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["text"], "# Finding 1\nYield improved.")

        (finding_one / "presentation.json").write_text(json.dumps({
            "version": 1,
            "items": [{"file": "missing.plotly.json", "role": "chart", "span": 13}],
        }))
        invalid = knowledge._prepared_catalog("w")
        invalid_finding = next(item for item in invalid if item["segment_path"] == "Project A/test_program_analysis/finding_1")
        self.assertIsNone(invalid_finding["presentation"])
        self.assertIn("unknown sibling file", invalid_finding["presentation_error"])

        (finding_one / "presentation.json").write_text(json.dumps({
            "version": 1,
            "items": [
                {"file": "finding_1.md", "role": "narrative", "span": 5},
                {"file": "yield.plotly.json", "role": "chart", "span": 7},
            ],
        }))

        drill_down = await knowledge.search_files("w", "improved", limit=2, graph_depth=1)
        drill_paths = {item["segment_path"] for item in drill_down}
        self.assertIn("Project A/test_program_analysis/finding_1", drill_paths)
        self.assertIn("Project A/bkm_analysis/finding_2", drill_paths)

        comparison = await knowledge.search_files("w", "compare BKM used between Project A and B")
        self.assertEqual({item["collection"] for item in comparison}, {"Project A", "Project B"})
        self.assertTrue(any("BKM 22C" in item["text"] for item in comparison))

        unscoped = await knowledge.search_files("w", "what happened to yield", limit=4, graph_depth=0)
        self.assertEqual(
            {item["collection"] for item in unscoped if item["role"] == "evidence"},
            {"Project A", "Project B"},
        )

        # A normal file edit must invalidate the in-process catalog without a restart.
        (finding_one / "finding_1.md").write_text("# Finding 1\nYield declined after the latest change.")
        refreshed = await knowledge.search_files("w", "declined latest change", graph_depth=0)
        refreshed_finding = next(item for item in refreshed if item["segment_path"] == "Project A/test_program_analysis/finding_1")
        self.assertIn("Yield declined", refreshed_finding["text"])
        self.assertNotIn("Yield improved", refreshed_finding["text"])

        # The explicit action eagerly reconciles hashes and reports what changed.
        refresh_status = await knowledge.refresh_prepared_library()
        self.assertTrue(refresh_status["available"])
        self.assertEqual(refresh_status["collections"], 2)
        self.assertEqual(refresh_status["evidence_segments"], 3)
        self.assertEqual(refresh_status["changes"]["unchanged"], 3)

    async def test_projects_and_papers_share_search_with_explicit_routing_and_pages(self):
        library = Path(self.temp.name) / "prepared"
        project = library / "Project A" / "finding_1"
        project.mkdir(parents=True)
        (project / "finding_1.md").write_text("# Project A efficiency\nYield efficiency improved.")

        papers = Path(self.temp.name) / "papers"
        papers.mkdir()
        for filename in ("IEA-Connect.pdf", "IEA-Pro.pdf"):
            writer = PdfWriter()
            writer.add_blank_page(width=612, height=792)
            with (papers / filename).open("wb") as stream:
                writer.write(stream)

        self.settings.content_library_dir = str(library)
        self.settings.papers_dir = str(papers)

        async def extracted(_path, filename):
            if filename == "IEA-Pro.pdf":
                return [{"chunk_index": 0, "source_label": "Page 3 (vision OCR)", "text": "Battery efficiency guidance for IEA Pro."}]
            return [{"chunk_index": 0, "source_label": "Page 5", "text": "Grid efficiency guidance for IEA Connect."}]

        with patch.object(knowledge, "_extract_for_index", side_effect=extracted):
            paper_results = await knowledge.search_files("w", "What do the papers say about efficiency?", graph_depth=0)
            self.assertEqual(
                {item["collection"] for item in paper_results if item["role"] == "evidence"},
                {"IEA Connect", "IEA Pro"},
            )
            self.assertTrue(all(item["source_type"] == "paper" for item in paper_results))

            pro_results = await knowledge.search_files("w", "What does IEA Pro say about battery efficiency?", graph_depth=0)
            pro_evidence = [item for item in pro_results if item["role"] == "evidence"]
            self.assertEqual([item["collection"] for item in pro_evidence], ["IEA Pro"])
            self.assertEqual(pro_evidence[0]["sources"][0]["title"], "IEA-Pro.pdf · Page 3")

            project_results = await knowledge.search_files("w", "What changed in Project A efficiency?", graph_depth=0)
            self.assertEqual(
                {item["collection"] for item in project_results if item["role"] == "evidence"},
                {"Project A"},
            )

            comparison = await knowledge.search_files(
                "w", "Compare IEA Pro battery efficiency with Project A efficiency", graph_depth=0,
            )
            self.assertEqual(
                {item["collection"] for item in comparison if item["role"] == "evidence"},
                {"IEA Pro", "Project A"},
            )

    async def test_pdf_ocr_only_replaces_pages_with_insufficient_embedded_text(self):
        self.settings.pdf_ocr_enabled = True
        self.settings.pdf_ocr_min_chars = 20
        with (
            patch.object(knowledge, "_pdf_pages", return_value=[(1, "tiny"), (2, "Enough embedded text to keep as-is.")]),
            patch.object(knowledge, "_ocr_pdf_page", new=AsyncMock(return_value="Recovered scan text")) as ocr,
        ):
            chunks = await knowledge._extract_for_index(Path("scan.pdf"), "scan.pdf")
        ocr.assert_awaited_once_with(Path("scan.pdf"), 1)
        self.assertEqual([chunk["source_label"] for chunk in chunks], ["Page 1 (vision OCR)", "Page 2"])
        self.assertEqual(chunks[0]["text"], "Recovered scan text")

    async def test_reindex_endpoint_reports_unconfigured_library(self):
        response = TestClient(app).post("/api/library/reindex")
        self.assertEqual(response.status_code, 200, response.text)
        self.assertFalse(response.json()["available"])

    async def test_prepared_story_group_returns_the_complete_ordered_chapter(self):
        library = Path(self.temp.name) / "story-groups"
        project = library / "Project A"
        project.mkdir(parents=True)
        (project / "readme.md").write_text("# Project A route\nUse the test-program chapter for broad yield questions.")
        for profile_name in ("Li", "Seoyeon", "Jennifer"):
            profile_dir = project / "profiles" / profile_name
            profile_dir.mkdir(parents=True)
            (profile_dir / "readme.md").write_text(f"# {profile_name}\nProfile guidance.")
        nodes = []
        for finding in (1, 2, 3, 4):
            folder = project / "test_program_analysis" / f"finding_{finding}"
            folder.mkdir(parents=True)
            (folder / f"finding_{finding}.md").write_text(f"# Finding {finding}\nEvidence {finding}.")
            nodes.append({
                "id": f"finding_{finding}",
                "path": f"test_program_analysis/finding_{finding}",
                "kind": "finding",
                "topic": f"topic_{finding}",
                "story_group": "project_a_test_program",
                "story_order": finding,
            })
        other = project / "bkm_analysis" / "finding_5"
        other.mkdir(parents=True)
        (other / "finding_5.md").write_text("# Finding 5\nBKM evidence.")
        nodes.append({
            "id": "finding_5", "path": "bkm_analysis/finding_5", "kind": "finding",
            "story_group": "project_a_bkm", "story_order": 1,
        })
        (project / "knowledge_graph.json").write_text(json.dumps({"nodes": nodes, "edges": []}))
        self.settings.content_library_dir = str(library)

        results = await knowledge.search_files(
            "w", "review Project A test program", limit=1, graph_depth=0,
            story_group="project_a_test_program",
        )
        evidence = [item for item in results if item["role"] == "evidence"]
        self.assertFalse(any(item["role"] == "profile" for item in results))
        self.assertEqual(
            [item["graph_node"]["id"] for item in evidence],
            ["finding_1", "finding_2", "finding_3", "finding_4"],
        )
        self.assertNotIn("finding_5", {item["graph_node"]["id"] for item in evidence})

        li_results = await knowledge.search_files(
            "w", "Li review of Project A", limit=1, graph_depth=0,
            story_group="project_a_test_program", profile="li",
        )
        returned_profiles = [item["segment_path"] for item in li_results if item["role"] == "profile"]
        self.assertEqual(returned_profiles, ["Project A/profiles/Li/readme.md"])

        response = TestClient(app).get("/api/workspaces/w/search", params={
            "q": "review Project A test program",
            "limit": 1,
            "graph_depth": 0,
            "story_group": "project_a_test_program",
            "profile": "seoyeon",
        })
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(
            [item["graph_node"]["id"] for item in response.json()["results"] if item["role"] == "evidence"],
            ["finding_1", "finding_2", "finding_3", "finding_4"],
        )
        self.assertEqual(
            [item["segment_path"] for item in response.json()["results"] if item["role"] == "profile"],
            ["Project A/profiles/Seoyeon/readme.md"],
        )

        jennifer_results = await knowledge.search_files(
            "w", "Jennifer operational review of Project A", limit=1, graph_depth=0,
            story_group="project_a_test_program", profile="jennifer",
        )
        self.assertEqual(
            [item["segment_path"] for item in jennifer_results if item["role"] == "profile"],
            ["Project A/profiles/Jennifer/readme.md"],
        )

    async def test_index_failure_is_atomic_and_legacy_files_work(self):
        with patch.object(knowledge, "_index_document", new=AsyncMock(side_effect=RuntimeError("failure"))):
            with self.assertRaises(RuntimeError): await self.upload("P/S/fail.md", "sample")
        self.assertEqual(knowledge.list_files("w"), [])
        legacy = await self.upload("notes.md", "legacy")
        self.assertEqual(legacy["project"], "")
        db.init_db()
        self.assertEqual(knowledge.list_files("w")[0]["relative_path"], "notes.md")

    async def test_remote_delete_failure_is_visible_and_keeps_local_file(self):
        record = await self.upload("Reports/keep.md", "Keep this until remote cleanup succeeds")
        storage_path = Path(db.get_file_record("w", record["id"])["storage_path"])
        with patch.object(knowledge, "_delete_remote_file", new=AsyncMock(side_effect=RuntimeError("remote unavailable"))):
            with self.assertRaisesRegex(RuntimeError, "kept locally"):
                await knowledge.remove_file("w", record["id"])
        self.assertIsNotNone(db.get_file_record("w", record["id"]))
        self.assertTrue(storage_path.exists())

        client = TestClient(app)
        with patch.object(knowledge, "_delete_remote_file", new=AsyncMock(side_effect=RuntimeError("remote unavailable"))):
            response = client.delete(f"/api/workspaces/w/files/{record['id']}")
        self.assertEqual(response.status_code, 502)
        self.assertIn("kept locally", response.text)

    async def test_http_upload_search_and_chart_workspace_boundary(self):
        client = TestClient(app)
        figure = {"data": [{"type": "bar", "x": ["A"], "y": [4]}], "layout": {"title": "Bins"}}
        response = client.post("/api/workspaces/test/files", files={"file": ("bins.json", json.dumps(figure), "application/json")}, data={"relative_path": "Solution/Project/bins.json"})
        self.assertEqual(response.status_code, 200, response.text)
        file_id = response.json()["id"]
        self.assertEqual(client.get(f"/api/workspaces/test/files/{file_id}/chart").json()["figure"], figure)
        self.assertEqual(client.get(f"/api/workspaces/other/files/{file_id}/chart").status_code, 404)
        self.assertEqual(len(client.get("/api/workspaces/test/search", params={"q": "Bins", "folder": "Solution/Project"}).json()["results"]), 1)
        self.assertEqual(client.get("/api/workspaces/test/files", params={"folder": "missing"}).json()["files"], [])

        markdown = client.post("/api/workspaces/test/files", files={"file": ("note.md", "# Exact\nOriginal text.", "text/markdown")}, data={"relative_path": "Solution/Project/note.md"})
        self.assertEqual(markdown.status_code, 200, markdown.text)
        markdown_id = markdown.json()["id"]
        self.assertEqual(client.get(f"/api/workspaces/test/files/{markdown_id}/content").json()["text"], "# Exact\nOriginal text.")
        self.assertEqual(client.get(f"/api/workspaces/other/files/{markdown_id}/content").status_code, 404)

    async def test_regenerates_filtered_chart_from_workspace_csv_in_sandbox(self):
        csv_text = "\n".join([
            "week,fablot_id,units_tested,passed_units,fablot_yield_pct",
            "Week 49,small,100,10,10",
            "Week 49,large,1000,900,90",
            "Week 50,large-2,2000,1600,80",
        ])
        source = await self.upload("Project A/test_program_analysis/finding_1/source.csv", csv_text)
        original_figure = {
            "data": [{"type": "box", "x": ["Week 49"], "y": [10]}],
            "layout": {"title": "Overall yield", "meta": {"source_file": "source.csv"}},
        }
        chart = await self.upload(
            "Project A/test_program_analysis/finding_1/yield.plotly.json",
            json.dumps(original_figure),
        )
        generated_figure = {
            "data": [
                {"type": "box", "x": ["Week 49", "Week 50"], "y": [90, 80]},
                {"type": "scatter", "x": ["Week 49", "Week 50"], "y": [90, 80]},
            ],
            "layout": {"title": "Filtered overall yield"},
        }
        client = TestClient(app)
        instruction = "Exclude fablots with units_tested below 500 and recalculate the unit-weighted weekly yield."
        with patch.object(
            code_interpreter_chart,
            "_run_code_interpreter",
            new=AsyncMock(return_value=(json.dumps(generated_figure).encode(), "Removed one low-volume row.", "cntr_test")),
        ) as run:
            response = client.post("/api/workspaces/w/charts/regenerate", json={
                "chart_file_id": chart["id"],
                "instruction": instruction,
            })
        self.assertEqual(response.status_code, 200, response.text)
        generated = response.json()
        self.assertTrue(generated["generated"])
        self.assertEqual(generated["source_file_id"], source["id"])
        self.assertEqual(generated["source_chart_file_id"], chart["id"])
        self.assertEqual(generated["analysis"], "Removed one low-volume row.")
        run.assert_awaited_once()
        self.assertEqual(run.await_args.args[0]["id"], source["id"])
        displayed = client.get(f"/api/workspaces/w/files/{generated['id']}/chart")
        self.assertEqual(displayed.status_code, 200, displayed.text)
        figure = displayed.json()["figure"]
        self.assertEqual(figure["data"][1]["y"], [90.0, 80.0])
        self.assertEqual(figure["layout"]["meta"]["source_file"], "source.csv")
        self.assertEqual(figure["layout"]["meta"]["generated_by"], "openai_code_interpreter")
        self.assertEqual(figure["layout"]["meta"]["transformation_request"], instruction)
        self.assertTrue(any(item["id"] == generated["id"] for item in client.get("/api/workspaces/w/files").json()["files"]))
        _, regenerated_source, _ = code_interpreter_chart.resolve_declared_source("w", generated["id"])
        self.assertEqual(regenerated_source["id"], source["id"])

    async def test_code_interpreter_uploads_declared_source_and_downloads_generated_plotly(self):
        source = await self.upload("Project/source.csv", "week,units_tested,fablot_yield_pct\nW1,600,90")
        chart = await self.upload("Project/yield.plotly.json", json.dumps({
            "data": [{"type": "box", "x": ["W1"], "y": [90]}],
            "layout": {"meta": {"source_file": "source.csv"}},
        }))
        source_record = db.get_file_record("w", source["id"])
        chart_record = db.get_file_record("w", chart["id"])
        output = json.dumps({"data": [{"type": "scatter", "x": ["W1"], "y": [90]}], "layout": {}}).encode()

        from types import SimpleNamespace
        files = SimpleNamespace(
            create=AsyncMock(side_effect=[SimpleNamespace(id="file_csv"), SimpleNamespace(id="file_chart")]),
            delete=AsyncMock(),
        )
        citation = SimpleNamespace(
            type="container_file_citation", filename="chart.plotly.json", container_id="cntr_1", file_id="cfile_1",
        )
        response = SimpleNamespace(
            output=[SimpleNamespace(type="message", content=[SimpleNamespace(annotations=[citation])])],
            output_text="Validated and regenerated the chart.",
        )
        responses = SimpleNamespace(create=AsyncMock(return_value=response))
        content = SimpleNamespace(retrieve=AsyncMock(return_value=SimpleNamespace(content=output)))
        container_files = SimpleNamespace(content=content)
        client = SimpleNamespace(files=files, responses=responses, containers=SimpleNamespace(files=container_files))

        with patch.object(code_interpreter_chart, "_openai_client", return_value=client):
            result, analysis, container_id = await code_interpreter_chart._run_code_interpreter(
                source_record, chart_record, "Exclude units below 500.",
            )
        self.assertEqual((result, analysis, container_id), (output, "Validated and regenerated the chart.", "cntr_1"))
        request = responses.create.await_args.kwargs
        self.assertEqual(request["tools"][0]["type"], "code_interpreter")
        self.assertEqual(request["tools"][0]["container"]["file_ids"], ["file_csv", "file_chart"])
        self.assertEqual(request["tool_choice"], "required")
        content.retrieve.assert_awaited_once_with("cfile_1", container_id="cntr_1")
        self.assertEqual(files.delete.await_count, 2)

    async def test_migrates_old_database(self):
        with db.connect() as conn:
            conn.execute("DROP TABLE workspace_files")
            conn.execute("CREATE TABLE workspace_files (id TEXT PRIMARY KEY, workspace_id TEXT, filename TEXT, mime_type TEXT, size_bytes INTEGER, storage_path TEXT, chunk_count INTEGER, created_at TEXT)")
            conn.execute("INSERT INTO workspace_files VALUES ('old', 'w', 'old.md', 'text/plain', 3, '/unused', 0, '2026-01-01')")
            conn.commit()
        db.init_db()
        row = knowledge.list_files("w")[0]
        self.assertEqual((row["relative_path"], row["project"], row["file_kind"]), ("old.md", "", "document"))

    async def test_converts_existing_paths_once_without_swapping_names(self):
        old_path = "Alpha/Yield/nested/summary.md"
        db.create_file_record("w", "existing", "summary.md", "text/plain", 10, "/unchanged", 1,
            relative_path=old_path, project="Alpha", solution="Yield",
            chunks=[{"chunk_index": 0, "text": f"File: {old_path}\nOriginal evidence", "source_label": "Document", "embedding_json": "[1, 0]"}])
        with db.connect() as conn:
            conn.execute("DELETE FROM schema_migrations WHERE name='solution_project_paths_v1'")
            conn.commit()
        db.init_db()
        db.init_db()
        row = db.get_file_record("w", "existing")
        self.assertEqual((row["solution"], row["project"], row["relative_path"]), ("Yield", "Alpha", "Yield/Alpha/nested/summary.md"))
        self.assertEqual(row["storage_path"], "/unchanged")
        chunk = db.get_file_chunks("w")[0]
        self.assertEqual(chunk["text"], "File: Yield/Alpha/nested/summary.md\nOriginal evidence")
        self.assertEqual(chunk["embedding_json"], "[1, 0]")
        await self.upload("Yield/Beta/new.md", "New upload")
        db.init_db()
        self.assertEqual(len(knowledge.list_files("w", folder="Yield")), 2)
