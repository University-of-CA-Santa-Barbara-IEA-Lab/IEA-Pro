"use client";

import { Fragment, type ReactNode, useEffect, useState } from "react";
import { api } from "@/lib/api";

function inlineMarkdown(text: string): ReactNode[] {
  const parts = text.split(/(`[^`]+`|\*\*[^*]+\*\*)/g).filter(Boolean);
  return parts.map((part, index) => {
    if (part.startsWith("**") && part.endsWith("**")) return <strong key={index}>{part.slice(2, -2)}</strong>;
    if (part.startsWith("`") && part.endsWith("`")) return <code key={index}>{part.slice(1, -1)}</code>;
    return <Fragment key={index}>{part}</Fragment>;
  });
}

export function renderMarkdownContent(markdown: string) {
  const blocks: ReactNode[] = [];
  const lines = markdown.replaceAll("\r\n", "\n").split("\n");
  let index = 0;
  while (index < lines.length) {
    const line = lines[index].trim();
    if (!line) { index += 1; continue; }
    const heading = /^(#{1,3})\s+(.+)$/.exec(line);
    if (heading) {
      const content = inlineMarkdown(heading[2]);
      blocks.push(heading[1].length === 1 ? <h1 key={index}>{content}</h1> : heading[1].length === 2 ? <h2 key={index}>{content}</h2> : <h3 key={index}>{content}</h3>);
      index += 1;
      continue;
    }
    if (/^-\s+/.test(line)) {
      const items: ReactNode[] = [];
      while (index < lines.length && /^-\s+/.test(lines[index].trim())) {
        items.push(<li key={index}>{inlineMarkdown(lines[index].trim().replace(/^-\s+/, ""))}</li>);
        index += 1;
      }
      blocks.push(<ul key={`list-${index}`}>{items}</ul>);
      continue;
    }
    const paragraph = [line];
    index += 1;
    while (index < lines.length && lines[index].trim() && !/^(#{1,3})\s+/.test(lines[index].trim()) && !/^-\s+/.test(lines[index].trim())) {
      paragraph.push(lines[index].trim());
      index += 1;
    }
    blocks.push(<p key={`paragraph-${index}`}>{inlineMarkdown(paragraph.join(" "))}</p>);
  }
  return blocks;
}

export function MarkdownDocument({ workspaceId, fileId, title }: { workspaceId: string; fileId: string; title?: string }) {
  const [markdown, setMarkdown] = useState("");
  const [error, setError] = useState("");

  useEffect(() => {
    let active = true;
    setMarkdown("");
    setError("");
    void api<{ text: string }>(`/api/workspaces/${encodeURIComponent(workspaceId)}/files/${encodeURIComponent(fileId)}/content`)
      .then(result => { if (active) setMarkdown(result.text); })
      .catch(() => { if (active) setError("The original Markdown could not be loaded."); });
    return () => { active = false; };
  }, [workspaceId, fileId]);

  return (
    <article className="markdown-component">
      {title && <div className="markdown-source-title">{title}</div>}
      {error ? <p className="markdown-error">{error}</p> : markdown ? renderMarkdownContent(markdown) : <p className="markdown-loading">Loading original document…</p>}
    </article>
  );
}
