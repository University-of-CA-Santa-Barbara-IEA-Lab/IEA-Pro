"use client";

import { useEffect, useRef, useState } from "react";
import { api, backendUrl, BriefingGuidance, WorkspaceFile, WorkspaceFolder } from "@/lib/api";

const accepted = /\.(pdf|pptx|docx|txt|md|markdown|csv|json|log|py|ts|tsx|js|html|xml|png)$/i;

type TreeNode = {
  name: string;
  path: string;
  folders: Map<string, TreeNode>;
  files: WorkspaceFile[];
};

function joinPath(...parts: string[]) {
  return parts.map(part => part.trim().replace(/^\/+|\/+$/g, "")).filter(Boolean).join("/");
}

function buildTree(files: WorkspaceFile[], folders: WorkspaceFolder[]): TreeNode {
  const root: TreeNode = { name: "Workspace", path: "", folders: new Map(), files: [] };
  const ensureFolder = (path: string) => {
    let node = root;
    let current = "";
    for (const part of path.split("/").filter(Boolean)) {
      current = joinPath(current, part);
      if (!node.folders.has(part)) node.folders.set(part, { name: part, path: current, folders: new Map(), files: [] });
      node = node.folders.get(part)!;
    }
    return node;
  };
  for (const folder of folders) ensureFolder(folder.path);
  for (const file of files) {
    const parts = file.relative_path.split("/").filter(Boolean);
    ensureFolder(parts.slice(0, -1).join("/")).files.push(file);
  }
  return root;
}

function FolderTree({ node, destination, busy, onSelect, onChart, deleteId, onAskDelete, onRemove, deleteFolderPath, onAskDeleteFolder, onRemoveFolder }: {
  node: TreeNode;
  destination: string;
  busy: boolean;
  onSelect: (path: string) => void;
  onChart: (file: WorkspaceFile) => void;
  deleteId: string;
  onAskDelete: (id: string) => void;
  onRemove: (file: WorkspaceFile) => void;
  deleteFolderPath: string;
  onAskDeleteFolder: (path: string) => void;
  onRemoveFolder: (node: TreeNode) => void;
}) {
  const [expanded, setExpanded] = useState(true);
  const folders = [...node.folders.values()].sort((a, b) => a.name.localeCompare(b.name));
  const files = [...node.files].sort((a, b) => a.filename.localeCompare(b.filename));
  return <div className={node.path ? "folder-branch" : "folder-root"}>
    <div className={`folder-heading${destination === node.path ? " selected" : ""}`}>
      <button type="button" className="folder-toggle" aria-label={`${expanded ? "Collapse" : "Expand"} ${node.name}`} aria-expanded={expanded} onClick={() => setExpanded(value => !value)}>
        <span aria-hidden="true">{expanded ? "▾" : "▸"}</span>
      </button>
      <button type="button" className="folder-choice" aria-pressed={destination === node.path} onClick={() => onSelect(node.path)}>
        <span aria-hidden="true">{node.path ? (expanded ? "📂" : "📁") : "🗂️"}</span>
        <span>{node.name}</span>
        <small>{node.files.length ? `${node.files.length} file${node.files.length === 1 ? "" : "s"}` : ""}</small>
      </button>
      {node.path && (deleteFolderPath === node.path ? <div className="folder-delete-confirm">
        <button type="button" disabled={busy} onClick={() => onRemoveFolder(node)}>Confirm remove</button>
        <button type="button" disabled={busy} onClick={() => onAskDeleteFolder("")}>Cancel</button>
      </div> : <button type="button" className="folder-remove" disabled={busy} onClick={() => onAskDeleteFolder(node.path)} aria-label={`Remove folder ${node.name}`}>Remove</button>)}
    </div>
    {expanded && <div className="folder-contents">
      {folders.map(folder => <FolderTree key={folder.path} node={folder} destination={destination} busy={busy} onSelect={onSelect} onChart={onChart} deleteId={deleteId} onAskDelete={onAskDelete} onRemove={onRemove} deleteFolderPath={deleteFolderPath} onAskDeleteFolder={onAskDeleteFolder} onRemoveFolder={onRemoveFolder}/>)}
      {files.map(file => <div className="file-row" key={file.id}>
        <div><strong>{file.filename}</strong><small>{file.file_kind === "plotly" ? "Interactive chart" : file.file_kind === "image" ? "PNG chart" : file.file_kind === "presentation" ? "Presentation layout" : "Document"} · {new Date(file.created_at).toLocaleString()}</small></div>
        {(file.file_kind === "plotly" || file.file_kind === "image") && <button onClick={() => onChart(file)}>View chart</button>}
        {(/\.pptx$/i.test(file.filename) || file.file_kind === "image") && <a className="file-download" href={backendUrl(`/api/workspaces/${encodeURIComponent(file.workspace_id)}/files/${encodeURIComponent(file.id)}/download`)} download={file.filename}>Download</a>}
        {deleteId === file.id ? <><button disabled={busy} onClick={() => onRemove(file)}>Confirm remove</button><button disabled={busy} onClick={() => onAskDelete("")}>Cancel</button></> : <button disabled={busy} onClick={() => onAskDelete(file.id)}>Remove</button>}
      </div>)}
    </div>}
  </div>;
}

export function FilesBrowser({ workspaceId, files, onRefresh, onClose, onChart, onStatus }: {
  workspaceId: string; files: WorkspaceFile[]; onRefresh: () => Promise<void>;
  onClose: () => void; onChart: (file: WorkspaceFile) => void;
  onStatus: (status: string) => void;
}) {
  const folderPicker = useRef<HTMLInputElement>(null);
  const filePicker = useRef<HTMLInputElement>(null);
  const [folders, setFolders] = useState<WorkspaceFolder[]>([]);
  const [destination, setDestination] = useState("");
  const [newFolder, setNewFolder] = useState("");
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const [errors, setErrors] = useState<string[]>([]);
  const [deleteId, setDeleteId] = useState("");
  const [deleteFolderPath, setDeleteFolderPath] = useState("");
  const [guidance, setGuidance] = useState<BriefingGuidance | null>(null);
  const [guidanceDraft, setGuidanceDraft] = useState("");
  const [guidanceEnabled, setGuidanceEnabled] = useState(true);
  const [guidanceBusy, setGuidanceBusy] = useState(false);
  const [guidanceMessage, setGuidanceMessage] = useState("");

  async function refreshFolders() {
    const result = await api<{ folders: WorkspaceFolder[] }>(`/api/workspaces/${workspaceId}/folders`);
    setFolders(result.folders);
  }

  useEffect(() => {
    void refreshFolders().catch(error => setMessage(`Could not load folders: ${error instanceof Error ? error.message : String(error)}`));
  }, [workspaceId]);

  useEffect(() => {
    let current = true;
    setGuidance(null);
    setGuidanceDraft("");
    setGuidanceEnabled(true);
    setGuidanceMessage("");
    const query = new URLSearchParams({ folder: destination });
    void api<BriefingGuidance>(`/api/workspaces/${workspaceId}/instructions?${query}`)
      .then(result => {
        if (!current) return;
        setGuidance(result);
        setGuidanceDraft(result.instruction?.content ?? "");
        setGuidanceEnabled(result.instruction ? Boolean(result.instruction.enabled) : true);
      })
      .catch(error => {
        if (current) setGuidanceMessage(`Could not load guidance: ${error instanceof Error ? error.message : String(error)}`);
      });
    return () => { current = false; };
  }, [workspaceId, destination]);

  async function saveGuidance() {
    if (!guidanceDraft.trim()) {
      setGuidanceMessage("Add an instruction, or use Remove to clear guidance for this location.");
      return;
    }
    setGuidanceBusy(true);
    try {
      const result = await api<BriefingGuidance>(`/api/workspaces/${workspaceId}/instructions`, {
        method: "PUT",
        body: JSON.stringify({ folder_path: destination, content: guidanceDraft, enabled: guidanceEnabled }),
      });
      setGuidance(result);
      setGuidanceDraft(result.instruction?.content ?? "");
      setGuidanceEnabled(Boolean(result.instruction?.enabled));
      const status = `Saved agent guidance for ${destination || "the workspace"}.`;
      setGuidanceMessage(status); onStatus(status);
    } catch (error) {
      setGuidanceMessage(`Save failed: ${error instanceof Error ? error.message : String(error)}`);
    } finally { setGuidanceBusy(false); }
  }

  async function removeGuidance() {
    setGuidanceBusy(true);
    try {
      const query = new URLSearchParams({ folder: destination });
      const result = await api<BriefingGuidance & { deleted: boolean }>(`/api/workspaces/${workspaceId}/instructions?${query}`, { method: "DELETE" });
      setGuidance(result);
      setGuidanceDraft("");
      setGuidanceEnabled(true);
      const status = `Removed agent guidance for ${destination || "the workspace"}.`;
      setGuidanceMessage(status); onStatus(status);
    } catch (error) {
      setGuidanceMessage(`Remove failed: ${error instanceof Error ? error.message : String(error)}`);
    } finally { setGuidanceBusy(false); }
  }

  async function upload(selected: File[], folder: boolean) {
    if (!selected.length) return;
    const supported = selected.filter(file => {
      const sourcePath = folder ? file.webkitRelativePath : file.name;
      return accepted.test(file.name) && !sourcePath.split("/").some(part => part.startsWith("."));
    });
    const skipped = selected.length - supported.length;
    setBusy(true); setErrors([]);
    const failures: string[] = [];
    let done = 0;
    for (const file of supported) {
      const sourcePath = folder ? (file.webkitRelativePath || file.name) : file.name;
      const path = joinPath(destination, sourcePath);
      const progress = `Uploading ${done + failures.length + 1}/${supported.length}: ${path}`;
      setMessage(progress); onStatus(progress);
      try {
        const body = new FormData(); body.append("file", file); body.append("relative_path", path);
        await api(`/api/workspaces/${workspaceId}/files`, { method: "POST", body });
        done++;
      } catch (error) { failures.push(`${path}: ${error instanceof Error ? error.message : String(error)}`); }
    }
    await Promise.all([onRefresh(), refreshFolders()]);
    setBusy(false); setErrors(failures);
    const result = `${done} uploaded · ${failures.length} failed · ${skipped} unsupported/hidden skipped`;
    setMessage(result); onStatus(result);
  }

  async function createFolder() {
    const name = newFolder.trim();
    if (!name || /[/\\:]/.test(name) || name === "." || name === ".." || [...name].some(char => char.charCodeAt(0) < 32)) {
      setMessage("Enter a folder name without slashes, colons, or control characters.");
      return;
    }
    const path = joinPath(destination, name);
    setBusy(true); setErrors([]);
    try {
      await api<WorkspaceFolder>(`/api/workspaces/${workspaceId}/folders`, { method: "POST", body: JSON.stringify({ path }) });
      await refreshFolders();
      setDestination(path); setNewFolder("");
      const status = `Created ${path}`;
      setMessage(status); onStatus(status);
    } catch (error) {
      setMessage(`Create folder failed: ${error instanceof Error ? error.message : String(error)}`);
    } finally { setBusy(false); }
  }

  async function remove(file: WorkspaceFile) {
    setBusy(true);
    try {
      await api(`/api/workspaces/${workspaceId}/files/${file.id}`, { method: "DELETE" });
      await onRefresh(); setDeleteId("");
      const status = `Removed ${file.relative_path} from local storage and the OpenAI vector store.`;
      setMessage(status); onStatus(status);
    }
    catch (error) {
      const status = `Remove failed for ${file.relative_path}: ${error instanceof Error ? error.message : String(error)}`;
      setMessage(status); onStatus(status);
    }
    finally { setBusy(false); }
  }

  async function removeFolder(node: TreeNode) {
    setBusy(true);
    try {
      const query = new URLSearchParams({ path: node.path });
      const result = await api<{ files_deleted: number; folders_deleted: number }>(`/api/workspaces/${workspaceId}/folders?${query}`, { method: "DELETE" });
      await Promise.all([onRefresh(), refreshFolders()]);
      if (destination === node.path || destination.startsWith(`${node.path}/`)) {
        setDestination(node.path.split("/").slice(0, -1).join("/"));
      }
      setDeleteFolderPath("");
      const status = `Removed ${node.path}, ${result.files_deleted} file${result.files_deleted === 1 ? "" : "s"}, and ${result.folders_deleted} folder${result.folders_deleted === 1 ? "" : "s"}.`;
      setMessage(status); onStatus(status);
    } catch (error) {
      await Promise.all([onRefresh(), refreshFolders()]);
      const status = `Remove failed for ${node.path}: ${error instanceof Error ? error.message : String(error)}`;
      setMessage(status); onStatus(status);
    } finally { setBusy(false); }
  }

  const tree = buildTree(files, folders);
  return <aside className="files-browser" aria-label="Workspace files">
    <div className="files-heading"><h2>Workspace files</h2><button disabled={busy} onClick={onClose}>Close</button></div>
    <p>Select any folder in the tree, then add files, upload a folder, or create a subfolder there.</p>
    <input type="file" hidden multiple ref={folderPicker} {...{ webkitdirectory: "" }} onChange={event => { void upload(Array.from(event.target.files ?? []), true); event.target.value = ""; }} />
    <input type="file" hidden multiple ref={filePicker} accept=".pdf,.pptx,.docx,.txt,.md,.markdown,.csv,.json,.log,.py,.ts,.tsx,.js,.html,.xml,.png" onChange={event => { void upload(Array.from(event.target.files ?? []), false); event.target.value = ""; }} />
    <div className="file-destination">
      <div className="destination-path"><span>Upload location</span><strong>Workspace{destination ? ` / ${destination.split("/").join(" / ")}` : ""}</strong></div>
      <button disabled={busy} onClick={() => filePicker.current?.click()}>Upload files</button>
      <button disabled={busy} onClick={() => folderPicker.current?.click()}>Upload folder</button>
    </div>
    <form className="create-folder" onSubmit={event => { event.preventDefault(); void createFolder(); }}>
      <label>New folder in selected location<input value={newFolder} onChange={event => setNewFolder(event.target.value)} placeholder="Folder name" disabled={busy}/></label>
      <button type="submit" disabled={busy || !newFolder.trim()}>Create folder</button>
    </form>
    <p className="files-help">Folder uploads keep their internal structure. Reuploads are kept as separate dated versions.</p>
    <section className="agent-guidance" aria-labelledby="agent-guidance-title">
      <div className="agent-guidance-heading">
        <div>
          <span>Voice behavior</span>
          <h3 id="agent-guidance-title">Agent guidance</h3>
        </div>
        <strong>{destination ? "Selected folder" : "Workspace default"}</strong>
      </div>
      <p>Write natural-language briefing instructions for this location. Folder guidance inherits workspace and parent-folder guidance; the current voice request always takes priority.</p>
      <label className="agent-guidance-label">
        Instructions for {destination || "Workspace"}
        <textarea
          value={guidanceDraft}
          onChange={event => setGuidanceDraft(event.target.value)}
          maxLength={8000}
          rows={8}
          disabled={guidanceBusy}
          placeholder={'When the user asks for a general briefing:\n- Explain Executive Summary through Finding 4.\n- After Finding 4, pause and ask whether to continue into the BKM findings.\n- Continue with Findings 5–8 only after the user agrees.\n\nIf the user asks for a specific finding, answer it directly.'}
        />
      </label>
      <div className="agent-guidance-controls">
        <label className="agent-guidance-toggle"><input type="checkbox" checked={guidanceEnabled} onChange={event => setGuidanceEnabled(event.target.checked)} disabled={guidanceBusy}/> Enabled</label>
        <span>{guidanceDraft.length.toLocaleString()} / 8,000</span>
      </div>
      {!!guidance?.effective.filter(item => item.folder_path !== destination).length && <details className="inherited-guidance">
        <summary>Inherited guidance ({guidance.effective.filter(item => item.folder_path !== destination).length})</summary>
        {guidance.effective.filter(item => item.folder_path !== destination).map(item => <div key={item.folder_path || "workspace"}>
          <strong>{item.folder_path || "Workspace"}</strong>
          <p>{item.content}</p>
        </div>)}
      </details>}
      <div className="agent-guidance-actions">
        <button type="button" disabled={guidanceBusy || !guidanceDraft.trim()} onClick={() => void saveGuidance()}>{guidanceBusy ? "Saving…" : "Save guidance"}</button>
        <button type="button" disabled={guidanceBusy || (!guidance?.instruction && !guidanceDraft)} onClick={() => { setGuidanceDraft(guidance?.instruction?.content ?? ""); setGuidanceEnabled(guidance?.instruction ? Boolean(guidance.instruction.enabled) : true); setGuidanceMessage(""); }}>Reset</button>
        {guidance?.instruction && <button type="button" disabled={guidanceBusy} onClick={() => void removeGuidance()}>Remove</button>}
      </div>
      {guidanceMessage && <p className="agent-guidance-message" role="status">{guidanceMessage}</p>}
    </section>
    {message && <p role="status">{message}</p>}
    {!!errors.length && <details open><summary>Upload errors</summary>{errors.map((error, index) => <p key={index}>{error}</p>)}</details>}
    <div className="file-tree">
      {!files.length && !folders.length && <p>No files or folders yet. Upload something or create your first folder.</p>}
      <FolderTree node={tree} destination={destination} busy={busy} onSelect={setDestination} onChart={onChart} deleteId={deleteId} onAskDelete={setDeleteId} onRemove={file => void remove(file)} deleteFolderPath={deleteFolderPath} onAskDeleteFolder={setDeleteFolderPath} onRemoveFolder={node => void removeFolder(node)}/>
    </div>
  </aside>;
}
