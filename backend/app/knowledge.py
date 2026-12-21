from __future__ import annotations

import asyncio
import base64
import copy
import hashlib
import json
import mimetypes
import re
import shutil
import subprocess
import tempfile
import uuid
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path

from docx import Document
from fastapi import UploadFile
from openai import AsyncOpenAI, NotFoundError
from pypdf import PdfReader
from pptx import Presentation
from watchfiles import awatch

from .config import get_settings
from .db import (
    get_file_record,
    create_file_record,
    delete_file_record,
    get_file_chunks,
    get_workspace_vector_store,
    list_prepared_segment_index,
    list_file_records,
    set_workspace_vector_store,
    upsert_prepared_segment_index,
    delete_prepared_segment_index,
    update_file_index,
)


_vector_store_locks: dict[str, asyncio.Lock] = {}
_prepared_index_locks: dict[str, asyncio.Lock] = {}
_prepared_catalog_cache: dict[str, tuple[str, list[dict]]] = {}
_PDF_EXTRACTION_VERSION = "vision-ocr-v1"


def _prepared_roots() -> list[tuple[str, Path]]:
    settings = get_settings()
    roots: list[tuple[str, Path]] = []
    content_root = settings.content_library_dir_path()
    papers_root = settings.papers_dir_path()
    tutorials_root = settings.tutorials_dir_path()
    if content_root:
        roots.append(("project", content_root))
    if papers_root and papers_root != content_root:
        roots.append(("paper", papers_root))
    if tutorials_root and tutorials_root not in {content_root, papers_root}:
        roots.append(("tutorial", tutorials_root))
    return roots


def _prepared_cache_key(roots: list[tuple[str, Path]] | None = None) -> str:
    roots = roots if roots is not None else _prepared_roots()
    return "|".join(f"{kind}:{root}" for kind, root in roots)


def _prepared_library_index_id(roots: list[tuple[str, Path]] | None = None) -> str:
    return "prepared-library-" + hashlib.sha256(_prepared_cache_key(roots).encode()).hexdigest()[:24]


def _prepared_library_signature(roots: list[tuple[str, Path]]) -> str:
    """Return a cheap change token without reading every file's contents."""
    digest = hashlib.sha256()
    for source_type, root in roots:
        digest.update(f"{source_type}:{root}\n".encode())
        paths = (item for item in root.rglob("*") if item.is_file() and not item.name.startswith("."))
        for path in sorted(paths):
            if source_type in {"paper", "tutorial"} and path.suffix.lower() != ".pdf":
                continue
            try:
                stat = path.stat()
            except FileNotFoundError:
                # Editors often replace a file between directory enumeration and stat.
                continue
            relative = path.relative_to(root).as_posix()
            digest.update(relative.encode())
            digest.update(b"\0")
            digest.update(str(stat.st_size).encode())
            digest.update(b"\0")
            digest.update(str(stat.st_mtime_ns).encode())
            digest.update(b"\0")
            digest.update(str(stat.st_ctime_ns).encode())
            digest.update(b"\n")
    return digest.hexdigest()


def invalidate_prepared_catalog(root: Path | None = None) -> None:
    """Invalidate one library cache, or every prepared-library cache."""
    # A catalog can combine multiple roots, so a change in either invalidates
    # the unified view.
    _prepared_catalog_cache.clear()


def _safe_name(name: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._ -]+", "_", name).strip()
    return cleaned[:180] or "upload"


def _chunk(text: str, label: str, size: int = 1800, overlap: int = 250) -> list[dict]:
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    if not text:
        return []
    chunks: list[dict] = []
    start = 0
    index = 0
    while start < len(text):
        end = min(len(text), start + size)
        if end < len(text):
            boundary = max(text.rfind("\n", start, end), text.rfind(". ", start, end))
            if boundary > start + size // 2:
                end = boundary + 1
        content = text[start:end].strip()
        if content:
            chunks.append({"chunk_index": index, "text": content, "source_label": label})
            index += 1
        if end >= len(text):
            break
        start = max(start + 1, end - overlap)
    return chunks


def _pdf_pages(path: Path) -> list[tuple[int, str]]:
    reader = PdfReader(str(path))
    return [(i, page.extract_text() or "") for i, page in enumerate(reader.pages, start=1)]


def _extract(path: Path, filename: str) -> list[dict]:
    suffix = path.suffix.lower()
    if suffix == ".pdf":
        out: list[dict] = []
        for page_number, text in _pdf_pages(path):
            out.extend(_chunk(text, f"Page {page_number}"))
        return out
    if suffix in {".pptx"}:
        prs = Presentation(str(path))
        out = []
        for i, slide in enumerate(prs.slides, start=1):
            text = "\n".join(shape.text for shape in slide.shapes if hasattr(shape, "text") and shape.text)
            out.extend(_chunk(text, f"Slide {i}"))
        return out
    if suffix in {".docx"}:
        doc = Document(str(path))
        text = "\n".join(p.text for p in doc.paragraphs if p.text.strip())
        return _chunk(text, "Document")
    if suffix in {".txt", ".md", ".markdown", ".csv", ".json", ".log", ".py", ".ts", ".tsx", ".js", ".html", ".xml"}:
        text = path.read_text(encoding="utf-8", errors="replace")
        return _chunk(text, "Document")
    raise ValueError(f"Unsupported file type: {suffix or 'unknown'}")


def _render_pdf_page(path: Path, page_number: int, dpi: int) -> bytes:
    """Render one PDF page without shell interpolation."""
    pdftoppm = shutil.which("pdftoppm")
    if pdftoppm:
        with tempfile.TemporaryDirectory(prefix="voice-canvas-pdf-") as temp_dir:
            output_prefix = Path(temp_dir) / "page"
            result = subprocess.run(
                [pdftoppm, "-f", str(page_number), "-l", str(page_number), "-singlefile",
                 "-r", str(dpi), "-png", str(path), str(output_prefix)],
                capture_output=True, check=False, timeout=90,
            )
            output_path = output_prefix.with_suffix(".png")
            if result.returncode == 0 and output_path.exists():
                return output_path.read_bytes()
            message = result.stderr.decode("utf-8", errors="replace").strip()
            raise RuntimeError(f"PDF page rendering failed: {message or 'pdftoppm returned no image'}")
    try:
        import fitz  # type: ignore
    except ImportError as exc:
        raise RuntimeError(
            "Vision OCR needs Poppler (pdftoppm) or PyMuPDF to render scanned PDF pages"
        ) from exc
    document = fitz.open(str(path))
    try:
        page = document.load_page(page_number - 1)
        scale = max(1.0, dpi / 72)
        pixmap = page.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False)
        return pixmap.tobytes("png")
    finally:
        document.close()


def _pdf_ocr_cache_path(path: Path, page_number: int) -> Path:
    settings = get_settings()
    digest = hashlib.sha256()
    digest.update(path.read_bytes())
    digest.update(f"\0{page_number}\0{settings.vision_model}\0{settings.pdf_ocr_dpi}\0{_PDF_EXTRACTION_VERSION}".encode())
    cache_dir = settings.upload_dir_path() / ".pdf-ocr-cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    return cache_dir / f"{digest.hexdigest()}.txt"


async def _ocr_pdf_page(path: Path, page_number: int) -> str:
    cache_path = _pdf_ocr_cache_path(path, page_number)
    if cache_path.exists():
        return cache_path.read_text(encoding="utf-8")
    image = await asyncio.to_thread(_render_pdf_page, path, page_number, get_settings().pdf_ocr_dpi)
    encoded = base64.b64encode(image).decode("ascii")
    response = await _openai_client().responses.create(
        model=get_settings().vision_model,
        store=False,
        max_output_tokens=3000,
        input=[{
            "role": "user",
            "content": [
                {"type": "input_text", "text": (
                    f"Read page {page_number} of this paper. Return faithful Markdown containing all legible text. "
                    "Preserve headings, lists, table row/column meaning, figure captions, footnotes, and visible labels. "
                    "Briefly describe charts or diagrams needed to answer questions about the page. "
                    "Do not add facts that are not visible and do not include a preamble."
                )},
                {"type": "input_image", "image_url": f"data:image/png;base64,{encoded}", "detail": "high"},
            ],
        }],
    )
    text = (response.output_text or "").strip()
    if not text:
        raise RuntimeError(f"Vision OCR returned no content for page {page_number}")
    cache_path.write_text(text, encoding="utf-8")
    return text


async def _extract_for_index(path: Path, filename: str) -> list[dict]:
    if path.suffix.lower() != ".pdf":
        return _extract(path, filename)
    settings = get_settings()
    pages = _pdf_pages(path)
    semaphore = asyncio.Semaphore(3)

    async def page_chunks(page_number: int, embedded_text: str) -> list[dict]:
        clean_text = re.sub(r"\s+", " ", embedded_text).strip()
        text = embedded_text
        label = f"Page {page_number}"
        if settings.pdf_ocr_enabled and len(clean_text) < settings.pdf_ocr_min_chars:
            async with semaphore:
                text = await _ocr_pdf_page(path, page_number)
            label += " (vision OCR)"
        return _chunk(text, label)

    per_page = await asyncio.gather(*(page_chunks(number, text) for number, text in pages))
    return [chunk for page in per_page for chunk in page]


def _chunks_text(chunks: list[dict]) -> str:
    return "\n\n".join(
        f"--- {chunk['source_label']} ---\n{chunk['text']}" for chunk in chunks if chunk.get("text")
    )


def _openai_client() -> AsyncOpenAI:
    settings = get_settings()
    if not settings.openai_api_key:
        raise RuntimeError("OPENAI_API_KEY is required to index/search workspace files")
    return AsyncOpenAI(api_key=settings.openai_api_key)


async def _ensure_vector_store(workspace_id: str) -> str:
    existing = get_workspace_vector_store(workspace_id)
    if existing:
        return existing
    lock = _vector_store_locks.setdefault(workspace_id, asyncio.Lock())
    async with lock:
        existing = get_workspace_vector_store(workspace_id)
        if existing:
            return existing
        store = await _openai_client().vector_stores.create(
            name=f"Voice Canvas workspace {workspace_id[:48]}",
            metadata={"workspace_id": workspace_id[:512]},
        )
        set_workspace_vector_store(workspace_id, store.id)
        return store.id


async def _index_document(workspace_id: str, file_id: str, relative_path: str, file_kind: str, text: str, attributes: dict | None = None) -> str:
    vector_store_id = await _ensure_vector_store(workspace_id)
    client = _openai_client()
    remote = await client.files.create(
        file=(f"{file_id}.txt", text.encode("utf-8"), "text/plain"),
        purpose="assistants",
    )
    try:
        attached = await client.vector_stores.files.create(
            vector_store_id=vector_store_id,
            file_id=remote.id,
            attributes={
                "local_file_id": file_id,
                "relative_path": relative_path[:512],
                "kind": file_kind,
                **(attributes or {}),
            },
        )
        for _ in range(120):
            if attached.status == "completed":
                return remote.id
            if attached.status in {"failed", "cancelled"}:
                message = getattr(getattr(attached, "last_error", None), "message", "Vector indexing failed")
                raise RuntimeError(message)
            await asyncio.sleep(0.25)
            attached = await client.vector_stores.files.retrieve(remote.id, vector_store_id=vector_store_id)
        raise RuntimeError("Vector indexing timed out")
    except Exception:
        try:
            await client.files.delete(remote.id)
        except Exception:
            pass
        raise


async def _delete_remote_file(openai_file_id: str) -> None:
    if not openai_file_id:
        return
    await _openai_client().files.delete(openai_file_id)


async def _search_vector_store(vector_store_id: str, query: str, max_results: int, filters: dict | None = None) -> list[dict]:
    settings = get_settings()
    page = await _openai_client().vector_stores.search(
        vector_store_id,
        query=query,
        rewrite_query=True,
        max_num_results=max_results,
        ranking_options={"score_threshold": settings.vector_score_threshold},
        **({"filters": filters} if filters else {}),
    )
    return [item.model_dump() if hasattr(item, "model_dump") else dict(item) for item in page.data]


async def _describe_image(content: bytes, mime_type: str, relative_path: str) -> str:
    encoded = base64.b64encode(content).decode("ascii")
    response = await _openai_client().responses.create(
        model=get_settings().vision_model,
        store=False,
        max_output_tokens=700,
        input=[{
            "role": "user",
            "content": [
                {"type": "input_text", "text": (
                    "Describe this chart for accurate semantic retrieval. Include its visible title, chart type, "
                    "axis labels, legend or series, major trends, anomalies, and clearly readable values. "
                    "Mark approximate or uncertain readings as approximate. Do not invent hidden data. "
                    f"The uploaded path is {relative_path}."
                )},
                {"type": "input_image", "image_url": f"data:{mime_type};base64,{encoded}"},
            ],
        }],
    )
    description = (response.output_text or "").strip()
    if not description:
        raise RuntimeError("Image analysis returned no description")
    return description


def _index_text(relative_path: str, file_kind: str, chart_title: str, chunks: list[dict]) -> str:
    lines = [f"File: {relative_path}", f"Kind: {file_kind}"]
    if chart_title:
        lines.append(f"Title: {chart_title}")
    for chunk in chunks:
        lines.extend(("", f"--- Source: {chunk['source_label']} ---", chunk["text"]))
    return "\n".join(lines).strip()


async def ingest_upload(workspace_id: str, upload: UploadFile, relative_path: str = "") -> dict:
    settings = get_settings()
    file_id = str(uuid.uuid4())
    relative_path = normalize_path(relative_path or upload.filename or "upload")
    parts = relative_path.split("/")
    filename = parts[-1]
    workspace_dir = settings.upload_dir_path() / workspace_id
    workspace_dir.mkdir(parents=True, exist_ok=True)
    path = workspace_dir / f"{file_id}-{_safe_name(filename)}"
    content = await upload.read(settings.max_upload_mb * 1024 * 1024 + 1)
    if len(content) > settings.max_upload_mb * 1024 * 1024:
        raise ValueError(f"File exceeds {settings.max_upload_mb} MB limit")
    path.write_bytes(content)
    mime_type = upload.content_type or mimetypes.guess_type(filename)[0] or "application/octet-stream"
    remote_file_id = ""
    try:
        is_presentation = filename.lower() == "presentation.json"
        if is_presentation:
            payload = json.loads(content)
            if not isinstance(payload, dict):
                raise ValueError("presentation.json must contain a JSON object")
        figure = parse_plotly(content, filename) if not is_presentation and filename.lower().endswith((".json", ".html")) else None
        is_image = filename.lower().endswith(".png")
        file_kind = "presentation" if is_presentation else "plotly" if figure else "image" if is_image else "document"
        chart_title = plotly_text((figure.get("layout") or {}).get("title")) if figure else Path(filename).stem if is_image else ""
        if is_presentation:
            chunks = []
        elif figure:
            chunks = _chunk(chart_description(figure), "Plotly chart")
        elif is_image:
            chunks = _chunk(await _describe_image(content, mime_type, relative_path), "PNG chart")
        else:
            chunks = await _extract_for_index(path, filename)
        for i, chunk in enumerate(chunks):
            chunk["chunk_index"] = i
        if not chunks and not is_presentation:
            raise ValueError("No readable text was found in this file")
        if not is_presentation:
            remote_file_id = await _index_document(
                workspace_id, file_id, relative_path, file_kind,
                _index_text(relative_path, file_kind, chart_title, chunks),
            )
        record = create_file_record(workspace_id, file_id, filename, mime_type, len(content), str(path), len(chunks),
            relative_path=relative_path,
            file_kind=file_kind, chart_title=chart_title, openai_file_id=remote_file_id, index_status="ready")
        return record
    except Exception:
        path.unlink(missing_ok=True)
        if remote_file_id:
            try:
                await _delete_remote_file(remote_file_id)
            except Exception:
                pass
        raise


def list_files(workspace_id: str, project: str = "", solution: str = "", folder: str = "") -> list[dict]:
    uploaded = [row for row in list_file_records(workspace_id) if in_scope(row, project, solution, folder)]
    prepared = [row for row in _prepared_file_records(workspace_id) if in_scope(row, project, solution, folder)]
    # Prepared content is authoritative when an older uploaded copy uses the same logical path.
    prepared_paths = {row["relative_path"] for row in prepared}
    public_prepared = [{key: value for key, value in row.items() if key != "storage_path"} for row in prepared]
    return public_prepared + [row for row in uploaded if row["relative_path"] not in prepared_paths]


def _prepared_file_records(workspace_id: str) -> list[dict]:
    records: list[dict] = []
    for source_type, root in _prepared_roots():
        paths = (item for item in root.rglob("*") if item.is_file() and not item.name.startswith("."))
        for path in sorted(paths):
            if source_type in {"paper", "tutorial"} and path.suffix.lower() != ".pdf":
                continue
            source_relative = path.relative_to(root).as_posix()
            if source_type in {"paper", "tutorial"}:
                title = re.sub(r"[_-]+", " ", path.stem).strip()
                collection = title or path.stem
                root_label = "Papers" if source_type == "paper" else "Tutorials"
                relative_path = f"{root_label}/{source_relative}"
            else:
                collection = source_relative.split("/", 1)[0]
                relative_path = source_relative
            suffixes = "".join(path.suffixes).lower()
            if path.name.lower() == "presentation.json":
                file_kind, chart_title = "presentation", ""
            elif suffixes.endswith(".plotly.json"):
                file_kind = "plotly"
                try:
                    figure = parse_plotly(path.read_bytes(), path.name)
                    chart_title = plotly_text((figure.get("layout") or {}).get("title")) if figure else path.stem
                except ValueError:
                    file_kind, chart_title = "document", ""
            elif path.suffix.lower() == ".png":
                file_kind, chart_title = "image", path.stem
            else:
                file_kind, chart_title = "document", ""
            stat = path.stat()
            identity = f"{source_type}:{root}:{source_relative}"
            records.append({
                "id": "library-" + hashlib.sha256(identity.encode()).hexdigest()[:24],
                "workspace_id": workspace_id,
                "filename": path.name,
                "mime_type": mimetypes.guess_type(path.name)[0] or "application/octet-stream",
                "size_bytes": stat.st_size,
                "storage_path": str(path),
                "chunk_count": 1,
                "created_at": str(stat.st_mtime),
                "relative_path": relative_path,
                "project": "",
                "solution": "",
                "file_kind": file_kind,
                "chart_title": chart_title,
                "openai_file_id": "",
                "index_status": "ready",
                "index_error": "",
                "prepared": True,
                "source_type": source_type,
                "collection": collection,
            })
    return records


def _prepared_file_by_id(workspace_id: str, file_id: str) -> dict | None:
    return next((row for row in _prepared_file_records(workspace_id) if row["id"] == file_id), None)


async def remove_file(workspace_id: str, file_id: str) -> bool:
    record = get_file_record(workspace_id, file_id)
    if not record:
        return False
    try:
        await _delete_remote_file(record.get("openai_file_id", ""))
    except NotFoundError:
        # The desired hosted state has already been reached.
        pass
    except Exception as exc:
        raise RuntimeError(
            "OpenAI vector-store cleanup failed. The file was kept locally so you can retry."
        ) from exc
    record = delete_file_record(workspace_id, file_id)
    if not record:
        return False
    Path(record["storage_path"]).unlink(missing_ok=True)
    return True


async def _index_legacy_files(workspace_id: str) -> None:
    legacy_chunks = get_file_chunks(workspace_id)
    chunks_by_file: dict[str, list[dict]] = {}
    for chunk in legacy_chunks:
        chunks_by_file.setdefault(chunk["file_id"], []).append(chunk)
    for record in list_file_records(workspace_id):
        if record["file_kind"] == "presentation" or record.get("openai_file_id") or record.get("index_status") == "failed":
            continue
        try:
            stored_path = Path(get_file_record(workspace_id, record["id"])["storage_path"])
            content = stored_path.read_bytes()
            if record["file_kind"] == "image":
                chunks = _chunk(await _describe_image(content, record["mime_type"], record["relative_path"]), "PNG chart")
            elif record["file_kind"] == "plotly":
                figure = parse_plotly(content, record["filename"])
                chunks = _chunk(chart_description(figure), "Plotly chart")
            else:
                chunks = chunks_by_file.get(record["id"]) or await _extract_for_index(stored_path, record["filename"])
            remote_id = await _index_document(
                workspace_id, record["id"], record["relative_path"], record["file_kind"],
                _index_text(record["relative_path"], record["file_kind"], record["chart_title"], chunks),
            )
            update_file_index(workspace_id, record["id"], openai_file_id=remote_id, status="ready")
        except Exception as exc:
            update_file_index(workspace_id, record["id"], status="failed", error=str(exc)[:1000])


def _segment_key(relative_path: str) -> str:
    """Return the directory that must be loaded atomically for this file."""
    path = Path(relative_path)
    if re.fullmatch(r"finding[_ -]?\d+", path.parent.name, re.IGNORECASE):
        return path.parent.as_posix()
    # Outside an explicit finding package, preserve the old one-file granularity.
    # This avoids accidentally coupling unrelated assets that share a folder.
    return relative_path


def _record_text(row: dict) -> str:
    stored = row if row.get("storage_path") else get_file_record(row["workspace_id"], row["id"])
    if not stored:
        return ""
    path = Path(stored["storage_path"])
    try:
        if row["file_kind"] == "presentation":
            return ""
        if row["file_kind"] == "plotly":
            figure = parse_plotly(path.read_bytes(), row["filename"])
            return chart_description(figure) if figure else ""
        if row["file_kind"] == "image":
            return row.get("chart_title", "")
        return _chunks_text(_extract(path, row["filename"]))
    except (OSError, ValueError):
        return ""


def _presentation_layout(members: list[dict]) -> tuple[dict | None, str]:
    """Resolve a finding's optional presentation.json into stable file ids."""
    manifest = next((row for row in members if row["file_kind"] == "presentation"), None)
    if not manifest:
        return None, ""
    try:
        stored = manifest if manifest.get("storage_path") else get_file_record(manifest["workspace_id"], manifest["id"])
        if not stored:
            raise ValueError("manifest file is unavailable")
        payload = json.loads(Path(stored["storage_path"]).read_text(encoding="utf-8"))
        if payload.get("version") != 1 or not isinstance(payload.get("items"), list) or not payload["items"]:
            raise ValueError("version must be 1 and items must be a non-empty array")
        by_name = {row["filename"]: row for row in members if row["file_kind"] != "presentation"}
        resolved = []
        seen: set[str] = set()
        for position, item in enumerate(payload["items"], start=1):
            if not isinstance(item, dict):
                raise ValueError(f"item {position} must be an object")
            filename = item.get("file")
            row = by_name.get(filename) if isinstance(filename, str) else None
            if not row:
                raise ValueError(f"item {position} references an unknown sibling file: {filename!r}")
            if filename in seen:
                raise ValueError(f"item {position} repeats file: {filename}")
            span = item.get("span", 12)
            if isinstance(span, bool) or not isinstance(span, int) or not 1 <= span <= 12:
                raise ValueError(f"item {position} span must be an integer from 1 to 12")
            role = item.get("role")
            if role not in {"narrative", "chart", "supporting"}:
                raise ValueError(f"item {position} role must be narrative, chart, or supporting")
            if role == "narrative" and row["file_kind"] != "document":
                raise ValueError(f"item {position} role narrative must reference a document")
            if role == "chart" and row["file_kind"] not in {"plotly", "image"}:
                raise ValueError(f"item {position} role chart must reference a Plotly or image file")
            seen.add(filename)
            resolved.append({
                "file_id": row["id"],
                "relative_path": row["relative_path"],
                "filename": row["filename"],
                "file_kind": row["file_kind"],
                "chart_title": row.get("chart_title", ""),
                "role": role,
                "span": span,
            })
        return {"version": 1, "items": resolved}, ""
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        directory = Path(manifest["relative_path"]).parent.as_posix()
        return None, f"Invalid presentation.json in {directory}: {exc}"


def _bundle_records(records: list[dict], scores: dict[str, float] | None = None) -> list[dict]:
    grouped: dict[str, list[dict]] = {}
    for row in records:
        grouped.setdefault(_segment_key(row["relative_path"]), []).append(row)
    bundles: list[dict] = []
    for index, (segment_path, members) in enumerate(sorted(grouped.items())):
        members.sort(key=lambda item: (item["file_kind"] != "document", item["relative_path"]))
        presentation, presentation_error = _presentation_layout(members)
        content_members = [row for row in members if row["file_kind"] != "presentation"]
        narrative = [row for row in content_members if row["file_kind"] == "document"]
        text_parts = []
        source_digest = hashlib.sha256()
        for row in members:
            source_digest.update(row["relative_path"].encode())
            source_digest.update(b"\0")
            if row["filename"].lower().endswith(".pdf"):
                source_digest.update(_PDF_EXTRACTION_VERSION.encode())
            try:
                source_digest.update(Path(row["storage_path"]).read_bytes())
            except (KeyError, OSError):
                source_digest.update(_record_text(row).encode())
            source_digest.update(b"\n")
            content = _record_text(row)
            if content:
                text_parts.append(f"--- {row['relative_path']} ---\n{content}")
        text = "\n\n".join(text_parts).strip()
        primary = narrative[0] if narrative else content_members[0]
        heading = re.search(r"(?m)^#\s+(.+?)\s*$", text)
        sources = [{
            "id": f"file:{row['id']}",
            "kind": "file",
            "title": row["relative_path"],
            "detail": (
                "Paper · page-level excerpts available"
                if row.get("source_type") == "paper"
                else "Tutorial · page-level excerpts available"
                if row.get("source_type") == "tutorial"
                else "Prepared segment asset" if row.get("prepared") else row["file_kind"]
            ),
        } for row in content_members]
        score = max((scores or {}).get(row["id"], 0.0) for row in members)
        bundles.append({
            "collection": primary.get("collection") or segment_path.split("/", 1)[0],
            "source_type": primary.get("source_type") or ("project" if primary.get("prepared") else "upload"),
            "segment_id": re.sub(r"[^a-z0-9]+", "-", segment_path.lower()).strip("-") or primary["id"],
            "segment_path": segment_path,
            "title": heading.group(1).strip() if heading else Path(segment_path).stem.replace("_", " ").replace("-", " ").title(),
            # Backward-compatible primary-file fields remain available, but the
            # agent contract is the complete files/sources bundle below.
            "file_id": primary["id"],
            "filename": primary["filename"],
            "relative_path": primary["relative_path"],
            "project": primary.get("project", ""),
            "solution": primary.get("solution", ""),
            "file_kind": primary["file_kind"],
            "chart_title": primary.get("chart_title", ""),
            "source_label": (
                "Retrieved paper excerpts" if primary.get("source_type") == "paper"
                else "Retrieved tutorial excerpts" if primary.get("source_type") == "tutorial"
                else "Complete presentation segment"
            ),
            "text": text,
            "score": round(score, 4),
            "presentation": presentation,
            "presentation_error": presentation_error,
            "_source_hash": source_digest.hexdigest(),
            "files": [{key: row.get(key) for key in (
                "id", "relative_path", "filename", "file_kind", "chart_title", "mime_type"
            )} for row in content_members],
            "sources": sources,
            "source": {
                "id": f"segment:{primary['id']}:{index}",
                "kind": "file",
                "title": segment_path,
                "detail": (
                    "Research paper · page-level retrieval"
                    if primary.get("source_type") == "paper"
                    else "Tutorial · page-level retrieval"
                    if primary.get("source_type") == "tutorial"
                    else f"Complete segment · {len(content_members)} file{'s' if len(content_members) != 1 else ''}"
                ),
            },
            "_content_rows": content_members,
        })
    return bundles


async def _enrich_prepared_pdfs(catalog: list[dict]) -> None:
    """Add OCR-aware, page-labelled text before indexing or returning PDFs."""
    pending: list[tuple[dict, dict]] = []
    for bundle in catalog:
        if bundle.get("_pdf_enriched"):
            continue
        for row in bundle.get("_content_rows", []):
            if row["filename"].lower().endswith(".pdf"):
                pending.append((bundle, row))
    if not pending:
        return

    async def extract(bundle: dict, row: dict) -> tuple[dict, str, str]:
        path = Path(row["storage_path"])
        chunks = await _extract_for_index(path, row["filename"])
        return bundle, row["relative_path"], _chunks_text(chunks)

    extracted = await asyncio.gather(*(extract(bundle, row) for bundle, row in pending))
    replacements: dict[int, dict[str, str]] = {}
    for bundle, relative_path, text in extracted:
        replacements.setdefault(id(bundle), {})[relative_path] = text
    for bundle in catalog:
        replacement = replacements.get(id(bundle), {})
        if replacement:
            parts = []
            for row in bundle.get("_content_rows", []):
                content = replacement.get(row["relative_path"])
                if content is None:
                    content = _record_text(row)
                if content:
                    parts.append(f"--- {row['relative_path']} ---\n{content}")
            bundle["text"] = "\n\n".join(parts).strip()
            node = bundle.get("graph_node") or {}
            graph_text = "\n".join(
                f"Graph relation {edge.get('from')} {edge.get('relation')} {edge.get('to')}: {edge.get('reason', '')}"
                for edge in bundle.get("graph_edges", [])
            )
            bundle["index_text"] = "\n".join(filter(None, [
                f"Source type: {bundle['source_type']}",
                f"Collection: {bundle['collection']}",
                f"Segment: {bundle['segment_path']}",
                f"Title: {bundle['title']}",
                f"Topic: {node.get('topic', '')}",
                bundle["text"],
                graph_text,
            ]))
        bundle["_pdf_enriched"] = True


def _prepared_catalog(workspace_id: str, folder: str = "") -> list[dict]:
    roots = _prepared_roots()
    cache_key = _prepared_cache_key(roots)
    signature = _prepared_library_signature(roots) if roots and not folder else ""
    cached = _prepared_catalog_cache.get(cache_key)
    if not folder and cached and cached[0] == signature:
        return cached[1]
    records = [row for row in _prepared_file_records(workspace_id) if in_scope(row, "", "", folder)]
    bundles = _bundle_records(records)
    by_path = {bundle["segment_path"]: bundle for bundle in bundles}
    graph_paths = {row["relative_path"] for row in records if row["relative_path"].endswith("/knowledge_graph.json")}

    for graph_path in graph_paths:
        graph_record = next(row for row in records if row["relative_path"] == graph_path)
        try:
            graph = json.loads(Path(graph_record["storage_path"]).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        collection = graph_path.split("/", 1)[0]
        node_paths: dict[str, str] = {}
        for node in graph.get("nodes", []):
            if not isinstance(node, dict) or not node.get("id") or not node.get("path"):
                continue
            full_path = f"{collection}/{str(node['path']).strip('/')}"
            key = _segment_key(full_path)
            node_paths[str(node["id"])] = key
            if key in by_path:
                by_path[key]["graph_node"] = node
        for edge in graph.get("edges", []):
            if not isinstance(edge, dict):
                continue
            source_path, target_path = node_paths.get(str(edge.get("from"))), node_paths.get(str(edge.get("to")))
            if not source_path or not target_path:
                continue
            enriched = {**edge, "from_path": source_path, "to_path": target_path}
            for key in {source_path, target_path}:
                if key in by_path:
                    by_path[key].setdefault("graph_edges", []).append(enriched)

    output: list[dict] = []
    for bundle in bundles:
        path = bundle["segment_path"]
        if path in graph_paths:
            continue
        bundle["role"] = "profile" if "/profiles/" in path else "context" if path.endswith("/readme.md") else "evidence"
        graph_text = "\n".join(
            f"Graph relation {edge.get('from')} {edge.get('relation')} {edge.get('to')}: {edge.get('reason', '')}"
            for edge in bundle.get("graph_edges", [])
        )
        node = bundle.get("graph_node") or {}
        bundle["index_text"] = "\n".join(filter(None, [
            f"Source type: {bundle['source_type']}",
            f"Collection: {bundle['collection']}",
            f"Segment: {bundle['segment_path']}",
            f"Title: {bundle['title']}",
            f"Topic: {node.get('topic', '')}",
            bundle["text"],
            graph_text,
        ]))
        output.append(bundle)
    if not folder and roots:
        _prepared_catalog_cache[cache_key] = (signature, output)
    return output


def _explicit_collections(query: str, collections: set[str]) -> set[str]:
    """Resolve explicitly named projects and papers; relevance remains semantic."""
    normalized_query = " ".join(re.findall(r"[a-z0-9]+", query.lower()))
    project_ids = set(re.findall(r"\bproject\s+([a-z0-9]+)\b", normalized_query))
    project_ids.update(re.findall(r"\b(?:and|vs|versus)\s+(?:project\s+)?([a-z0-9]+)\b", normalized_query))
    selected = set()
    for collection in collections:
        normalized_collection = " ".join(re.findall(r"[a-z0-9]+", collection.lower()))
        if len(normalized_collection.split()) >= 2 and re.search(
            rf"\b{re.escape(normalized_collection)}\b", normalized_query
        ):
            selected.add(collection)
            continue
        match = re.search(r"\bproject\s+([a-z0-9]+)\b", normalized_collection)
        if match and match.group(1) in project_ids:
            selected.add(collection)
    return selected


def _explicit_source_types(query: str) -> set[str]:
    normalized = set(re.findall(r"[a-z0-9]+", query.lower()))
    selected = set()
    if normalized & {"paper", "papers", "publication", "publications"}:
        selected.add("paper")
    if normalized & {"tutorial", "tutorials", "course", "courses", "lecture", "lectures"}:
        selected.add("tutorial")
    if "project" in normalized:
        selected.add("project")
    return selected


async def _sync_prepared_segment_index(workspace_id: str, catalog: list[dict]) -> tuple[dict[str, str], dict[str, int]]:
    """Incrementally reconcile the prepared library with its hosted index."""
    lock = _prepared_index_locks.setdefault(workspace_id, asyncio.Lock())
    async with lock:
        searchable = [item for item in catalog if item["role"] == "evidence"]
        existing = {item["segment_id"]: item for item in list_prepared_segment_index(workspace_id)}
        active_ids = {item["segment_id"] for item in searchable}
        summary = {"added": 0, "updated": 0, "unchanged": 0, "deleted": 0}
        for segment_id, record in list(existing.items()):
            if segment_id not in active_ids:
                try:
                    await _delete_remote_file(record["openai_file_id"])
                except NotFoundError:
                    pass
                delete_prepared_segment_index(workspace_id, segment_id)
                existing.pop(segment_id, None)
                summary["deleted"] += 1

        for item in searchable:
            digest = hashlib.sha256(
                f"{item['index_text']}\0{item.get('_source_hash', '')}".encode()
            ).hexdigest()
            current = existing.get(item["segment_id"])
            if current and current["content_hash"] == digest:
                summary["unchanged"] += 1
                continue
            remote_id = await _index_document(
                workspace_id,
                item["segment_id"],
                item["segment_path"],
                "prepared_segment",
                item["index_text"],
                attributes={
                    "source": "prepared",
                    "source_type": item["source_type"],
                    "segment_id": item["segment_id"][:512],
                    "collection": item["collection"][:512],
                    "role": item["role"],
                },
            )
            upsert_prepared_segment_index(
                workspace_id, item["segment_id"], item["collection"], item["segment_path"], digest, remote_id
            )
            existing[item["segment_id"]] = {"openai_file_id": remote_id, "content_hash": digest}
            if current and current["openai_file_id"] != remote_id:
                try:
                    await _delete_remote_file(current["openai_file_id"])
                except NotFoundError:
                    pass
                except Exception as exc:
                    # The new mapping is already live. Leave orphan cleanup for
                    # operational reconciliation rather than breaking search.
                    print(f"[Knowledge] Old prepared file cleanup warning: {exc}")
            summary["updated" if current else "added"] += 1
        remote_ids = {
            segment_id: item["openai_file_id"]
            for segment_id, item in existing.items()
            if segment_id in active_ids
        }
        return remote_ids, summary


async def refresh_prepared_library() -> dict:
    """Force a catalog rebuild and eagerly reconcile changed evidence segments."""
    roots = _prepared_roots()
    if not roots:
        return {
            "available": False,
            "message": "CONTENT_LIBRARY_DIR, PAPERS_DIR, and TUTORIALS_DIR are not configured or do not exist.",
            "collections": 0,
            "evidence_segments": 0,
            "indexed_segments": 0,
            "changes": {"added": 0, "updated": 0, "unchanged": 0, "deleted": 0},
        }
    invalidate_prepared_catalog()
    library_index_id = _prepared_library_index_id(roots)
    catalog = _prepared_catalog(library_index_id)
    await _enrich_prepared_pdfs(catalog)
    remote_ids, summary = await _sync_prepared_segment_index(library_index_id, catalog)
    evidence = [item for item in catalog if item["role"] == "evidence"]
    return {
        "available": True,
        "roots": [{"source_type": source_type, "path": str(root)} for source_type, root in roots],
        "refreshed_at": datetime.now(timezone.utc).isoformat(),
        "collections": len({item["collection"] for item in evidence}),
        "evidence_segments": len(evidence),
        "indexed_segments": len(remote_ids),
        "changes": summary,
    }


async def watch_prepared_library(stop_event: asyncio.Event) -> None:
    """Invalidate the prepared catalog when authors change files on disk."""
    roots = _prepared_roots()
    if not roots:
        await stop_event.wait()
        return
    try:
        async for changes in awatch(*(root for _, root in roots), stop_event=stop_event, debounce=400, step=50):
            if any(not Path(changed_path).name.startswith(".") for _, changed_path in changes):
                invalidate_prepared_catalog()
    except asyncio.CancelledError:
        raise
    except Exception as exc:
        # Search-time signatures still detect changes if the OS watcher fails.
        print(f"[Knowledge] Prepared-library watcher warning: {exc}")


def _graph_expand(seeds: list[dict], by_path: dict[str, dict], depth: int, max_segments: int) -> list[dict]:
    selected: dict[str, dict] = {item["segment_path"]: item for item in seeds}
    frontier = list(seeds)
    for _ in range(depth):
        next_frontier: list[dict] = []
        for item in frontier:
            for edge in item.get("graph_edges", []):
                neighbor_path = edge["to_path"] if edge["from_path"] == item["segment_path"] else edge["from_path"]
                neighbor = by_path.get(neighbor_path)
                if neighbor and neighbor["role"] == "evidence" and neighbor_path not in selected:
                    selected[neighbor_path] = neighbor
                    next_frontier.append(neighbor)
                    if len(selected) >= max_segments:
                        return list(selected.values())
        frontier = next_frontier
        if not frontier:
            break
    return list(selected.values())


def _profiles_for_collections(catalog: list[dict], collections: set[str], profile: str) -> list[dict]:
    """Return only the explicitly active profile overlay."""
    profiles = [
        item for item in catalog
        if item["collection"] in collections and item["role"] == "profile"
    ]
    requested = profile.strip().lower().replace("-", "_").replace(" ", "_")
    if not requested or requested == "auto":
        return []
    selected = []
    for item in profiles:
        parts = item["segment_path"].lower().replace("-", "_").split("/")
        if len(parts) >= 3 and parts[-2] == requested:
            selected.append(item)
    return selected


async def _search_prepared_segments(workspace_id: str, query: str, limit: int, folder: str, graph_depth: int, story_group: str = "", profile: str = "") -> list[dict]:
    catalog = _prepared_catalog(workspace_id, folder)
    if not catalog:
        return []
    await _enrich_prepared_pdfs(catalog)
    roots = _prepared_roots()
    library_index_id = _prepared_library_index_id(roots)
    # All app workspaces share one prepared-library index; conversation/workspace
    # isolation remains in the separate uploaded-file vector stores.
    remote_ids, _ = await _sync_prepared_segment_index(library_index_id, catalog)
    vector_store_id = get_workspace_vector_store(library_index_id)
    if not vector_store_id:
        return []
    by_id = {item["segment_id"]: item for item in catalog}
    by_path = {item["segment_path"]: item for item in catalog}
    remote_to_segment = {remote_id: segment_id for segment_id, remote_id in remote_ids.items()}
    explicit = _explicit_collections(query, {item["collection"] for item in catalog})
    explicit_types = _explicit_source_types(query)

    # Prepared packages may define reusable chapter boundaries. The agent opts
    # into one only when the root readme says the current request matches it;
    # ordinary semantic questions remain selective.
    if story_group:
        evidence = [
            item for item in catalog
            if item["role"] == "evidence"
            and str((item.get("graph_node") or {}).get("story_group") or "") == story_group
            and (not explicit or item["collection"] in explicit)
        ]
        evidence.sort(key=lambda item: (
            int((item.get("graph_node") or {}).get("story_order") or 10_000),
            item["segment_path"],
        ))
        if not evidence:
            return []
        selected_collections = {item["collection"] for item in evidence}
        context = [item for item in catalog if item["collection"] in selected_collections and item["role"] == "context"]
        profiles = _profiles_for_collections(catalog, selected_collections, profile)
        response = copy.deepcopy(context + profiles + evidence)
        for item in response:
            item.pop("index_text", None)
            item.pop("_source_hash", None)
            item.pop("_content_rows", None)
            item.pop("_pdf_enriched", None)
        return response

    candidates = min(50, max(limit * 4, get_settings().vector_search_candidates))
    filters = [
        {"type": "eq", "key": "collection", "value": collection}
        for collection in sorted(explicit)
    ]
    filters.extend(
        {"type": "eq", "key": "source_type", "value": source_type}
        for source_type in sorted(explicit_types)
        if not any(item["collection"] in explicit and item["source_type"] == source_type for item in catalog)
    )
    if filters:
        match_pages = await asyncio.gather(*[
            _search_vector_store(vector_store_id, query, candidates, item_filter)
            for item_filter in filters
        ])
        matches = [match for page in match_pages for match in page]
    else:
        matches = await _search_vector_store(vector_store_id, query, candidates)
    ranked: list[dict] = []
    ranked_by_id: dict[str, dict] = {}
    for match in matches:
        attributes = match.get("attributes") or {}
        segment_id = str(attributes.get("segment_id") or remote_to_segment.get(match.get("file_id"), ""))
        item = by_id.get(segment_id)
        in_explicit_scope = (
            not explicit and not explicit_types
            or item and item["collection"] in explicit
            or item and item["source_type"] in explicit_types
        )
        if not item or item["role"] != "evidence" or not in_explicit_scope:
            continue
        excerpts = [
            str(content.get("text") or "").strip()
            for content in (match.get("content") or [])
            if isinstance(content, dict) and str(content.get("text") or "").strip()
        ]
        if segment_id in ranked_by_id:
            ranked_by_id[segment_id].setdefault("_matched_excerpts", []).extend(excerpts)
            continue
        candidate = {**item, "score": round(float(match.get("score", 0)), 4)}
        candidate["_matched_excerpts"] = excerpts
        ranked.append(candidate)
        ranked_by_id[segment_id] = candidate

    # Preserve collection diversity before graph expansion. Explicit
    # comparisons get up to two seeds per collection. An unscoped query gets
    # the best seed from each relevant collection before any project can
    # consume the remaining context budget.
    seeds: list[dict] = []
    if explicit:
        ordered_collections = sorted(explicit)
        target_collections = set(ordered_collections)
        per_collection = 2
    else:
        ordered_collections = []
        for item in ranked:
            if item["collection"] not in ordered_collections:
                ordered_collections.append(item["collection"])
        ordered_collections = ordered_collections[:max(1, min(limit, 4))]
        target_collections = set(ordered_collections)
        per_collection = 1
    for collection in ordered_collections:
        seeds.extend([item for item in ranked if item["collection"] == collection][:per_collection])
    seeds.extend(item for item in ranked if item["segment_id"] not in {seed["segment_id"] for seed in seeds})
    seeds = seeds[:max(1, min(limit, 4))]
    if not seeds:
        return []

    # For comparisons, align semantically retrieved topics across collections.
    if len(target_collections) > 1:
        topics = {
            str((item.get("graph_node") or {}).get("topic"))
            for item in seeds
            if (item.get("graph_node") or {}).get("topic")
        }
        for item in catalog:
            topic = str((item.get("graph_node") or {}).get("topic") or "")
            if topic and item["collection"] in target_collections and topic in topics:
                if item["role"] == "evidence" and item["segment_id"] not in {seed["segment_id"] for seed in seeds}:
                    seeds.append(item)

    evidence = _graph_expand(seeds, by_path, graph_depth, limit)[:limit]
    selected_collections = {item["collection"] for item in evidence}
    context = [item for item in catalog if item["collection"] in selected_collections and item["role"] == "context"]
    profiles = _profiles_for_collections(catalog, selected_collections, profile)
    response = copy.deepcopy(context + profiles + evidence)
    for item in response:
        if item.get("source_type") in {"paper", "tutorial"} and item.get("_matched_excerpts"):
            excerpts = list(dict.fromkeys(item["_matched_excerpts"]))
            excerpt_text = "\n\n".join(excerpts)
            item["text"] = excerpt_text[:12000]
            pages = sorted({int(page) for page in re.findall(r"(?:Source:\s*)?Page\s+(\d+)", excerpt_text)})
            paper_file = next((row for row in item.get("files", []) if row["filename"].lower().endswith(".pdf")), None)
            if paper_file and pages:
                source_label = "paper" if item.get("source_type") == "paper" else "tutorial"
                item["sources"] = [{
                    "id": f"file:{paper_file['id']}:page:{page}",
                    "kind": "file",
                    "title": f"{paper_file['filename']} · Page {page}",
                    "detail": f"{item['collection']} {source_label} · retrieved page",
                } for page in pages]
                item["source"] = {
                    "id": f"segment:{paper_file['id']}:pages",
                    "kind": "file",
                    "title": paper_file["filename"],
                    "detail": "Retrieved pages " + ", ".join(str(page) for page in pages),
                }
        item.pop("index_text", None)
        item.pop("_source_hash", None)
        item.pop("_content_rows", None)
        item.pop("_pdf_enriched", None)
        item.pop("_matched_excerpts", None)
    return response


async def search_files(workspace_id: str, query: str, limit: int = 6, project: str = "", solution: str = "", folder: str = "", graph_depth: int = 1, story_group: str = "", profile: str = "") -> list[dict]:
    # Semantic search selects a bounded set of prepared segment seeds; the
    # project graph expands those seeds, and each selected segment is hydrated
    # atomically with every sibling asset.
    prepared = await _search_prepared_segments(workspace_id, query, limit, folder, graph_depth, story_group, profile)
    if prepared:
        return prepared
    records = list_file_records(workspace_id)
    if not records:
        return []
    await _index_legacy_files(workspace_id)
    vector_store_id = get_workspace_vector_store(workspace_id)
    if not vector_store_id:
        return []
    settings = get_settings()
    candidates = min(50, max(limit, settings.vector_search_candidates))
    matches = await _search_vector_store(vector_store_id, query, candidates)
    by_local_id = {row["id"]: row for row in list_file_records(workspace_id)}
    by_remote_id = {row.get("openai_file_id"): row for row in by_local_id.values() if row.get("openai_file_id")}
    matched_records: list[dict] = []
    scores: dict[str, float] = {}
    for index, match in enumerate(matches):
        attributes = match.get("attributes") or {}
        row = by_local_id.get(str(attributes.get("local_file_id", ""))) or by_remote_id.get(match.get("file_id"))
        if not row or not in_scope(row, project, solution, folder):
            continue
        if row["id"] not in scores:
            matched_records.append(row)
        scores[row["id"]] = max(scores.get(row["id"], 0), float(match.get("score", 0)))
        if len(matched_records) >= limit:
            break
    if not matched_records:
        return []
    # Expand every semantic hit to all siblings in its segment directory.
    all_records = list_file_records(workspace_id)
    matched_keys = {_segment_key(row["relative_path"]) for row in matched_records}
    expanded = [row for row in all_records if _segment_key(row["relative_path"]) in matched_keys and in_scope(row, project, solution, folder)]
    return _bundle_records(expanded, scores)


def normalize_path(value: str) -> str:
    value = value.replace("\\", "/")
    parts = value.split("/")
    if len(value) > 1024 or any(p in {"", ".", ".."} or ":" in p or any(ord(c) < 32 for c in p) for p in parts):
        raise ValueError("Use a relative path without empty, parent, drive, or control-character segments")
    return value


def in_scope(row: dict, project: str, solution: str, folder: str = "") -> bool:
    folder = folder.strip("/")
    return (
        (not project or row["project"] == project)
        and (not solution or row["solution"] == solution)
        and (not folder or row["relative_path"].startswith(folder + "/"))
    )


class _PlotlyHTMLParser(HTMLParser):
    """Read embedded figure data without executing uploaded HTML or JavaScript."""

    def __init__(self):
        super().__init__()
        self.collecting = False
        self.found = False
        self.parts: list[str] = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "script" and attrs.get("id") == "plotly-figure" and attrs.get("type") == "application/json":
            self.collecting = True
            self.found = True

    def handle_endtag(self, tag):
        if tag == "script":
            self.collecting = False

    def handle_data(self, data):
        if self.collecting:
            self.parts.append(data)


def _plotly_from_standard_html(html: str) -> dict | None:
    """Extract a Plotly.newPlot(data, layout) payload without executing HTML/JS."""
    decoder = json.JSONDecoder()
    for match in re.finditer(r"Plotly\.newPlot\s*\(", html):
        data_start = html.find("[", match.end())
        if data_start < 0:
            continue
        try:
            data, data_end = decoder.raw_decode(html, data_start)
            layout_start = data_end
            while layout_start < len(html) and html[layout_start] in " \t\r\n,":
                layout_start += 1
            layout, _ = decoder.raw_decode(html, layout_start)
        except (ValueError, TypeError):
            continue
        if isinstance(data, list) and isinstance(layout, dict):
            return {"data": data, "layout": layout}
    return None


def parse_plotly(content: bytes, filename: str) -> dict | None:
    if filename.lower().endswith(".html"):
        html = content.decode("utf-8", errors="replace")
        parser = _PlotlyHTMLParser()
        parser.feed(html)
        if parser.found:
            return parse_plotly("".join(parser.parts).encode("utf-8"), "embedded.plotly.json")
        figure = _plotly_from_standard_html(html)
        if figure is None:
            return None
        return parse_plotly(json.dumps(figure).encode("utf-8"), "embedded.plotly.json")
    try:
        figure = json.loads(content)
    except (ValueError, UnicodeError) as exc:
        raise ValueError("Invalid JSON file") from exc
    explicit = filename.lower().endswith(".plotly.json")
    candidate = isinstance(figure, dict) and isinstance(figure.get("data"), list) and ("layout" in figure or explicit)
    if not candidate:
        if explicit:
            raise ValueError("Plotly files must contain a data array and optional layout object")
        return None
    if not figure["data"] or not all(isinstance(trace, dict) for trace in figure["data"]):
        raise ValueError("Plotly data must contain at least one trace object")
    if not isinstance(figure.get("layout", {}), dict):
        raise ValueError("Plotly layout must be an object")
    if "frames" in figure and (not isinstance(figure["frames"], list) or not all(isinstance(frame, dict) for frame in figure["frames"])):
        raise ValueError("Plotly frames must be an array of objects")
    return figure


def plotly_text(value) -> str:
    return str(value.get("text", "")) if isinstance(value, dict) else str(value or "")


def chart_description(figure: dict) -> str:
    layout = figure.get("layout", {})
    lines = ["Plotly chart: " + plotly_text(layout.get("title"))]
    for key, axis in layout.items():
        if key.startswith(("xaxis", "yaxis")) and isinstance(axis, dict):
            lines.append(f"{key}: {plotly_text(axis.get('title'))}")
    for trace in figure["data"]:
        lines.append(f"Trace: {trace.get('name', '')}; type: {trace.get('type', 'scatter')}")
        for axis in ("x", "y", "z", "values"):
            values = trace.get(axis)
            if not isinstance(values, list) or not values:
                continue
            numeric = [value for value in values if isinstance(value, (int, float)) and not isinstance(value, bool)]
            if numeric:
                lines.append(
                    f"{axis} values: count {len(values)}; min {min(numeric)}; max {max(numeric)}; "
                    f"first {numeric[0]}; last {numeric[-1]}"
                )
            elif len(values) <= 30:
                lines.append(f"{axis} categories: {', '.join(map(str, values))}")
    lines.append("This description was generated from the chart data; use accompanying Markdown/CSV for broader conclusions.")
    return "\n".join(lines)


def get_chart(workspace_id: str, file_id: str) -> dict | None:
    record = get_file_record(workspace_id, file_id) or _prepared_file_by_id(workspace_id, file_id)
    if not record or record["file_kind"] != "plotly":
        return None
    figure = parse_plotly(Path(record["storage_path"]).read_bytes(), record["filename"])
    return {"file_id": file_id, "relative_path": record["relative_path"], "figure": figure}


def get_asset(workspace_id: str, file_id: str) -> dict | None:
    record = get_file_record(workspace_id, file_id) or _prepared_file_by_id(workspace_id, file_id)
    if not record or record["file_kind"] != "image":
        return None
    return record


def get_document(workspace_id: str, file_id: str) -> dict | None:
    record = get_file_record(workspace_id, file_id) or _prepared_file_by_id(workspace_id, file_id)
    if not record or record["file_kind"] != "document":
        return None
    path = Path(record["storage_path"])
    if path.suffix.lower() not in {".md", ".markdown"}:
        return None
    return {
        "file_id": file_id,
        "relative_path": record["relative_path"],
        "text": path.read_text(encoding="utf-8"),
    }


def get_downloadable_file(workspace_id: str, file_id: str) -> dict | None:
    """Resolve a workspace-owned attachment without exposing its storage path publicly."""
    return get_file_record(workspace_id, file_id) or _prepared_file_by_id(workspace_id, file_id)


def file_records_with_storage(workspace_id: str, folder: str = "") -> list[dict]:
    """Internal workspace-scoped records for trusted server-side transformations."""
    uploaded = [get_file_record(workspace_id, row["id"]) for row in list_file_records(workspace_id)]
    records = [*_prepared_file_records(workspace_id), *(row for row in uploaded if row)]
    return [record for record in records if not folder or record["relative_path"] == folder or record["relative_path"].startswith(folder + "/")]
