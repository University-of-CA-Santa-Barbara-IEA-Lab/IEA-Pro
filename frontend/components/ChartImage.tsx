"use client";

import { backendUrl } from "@/lib/api";

export function ChartImage({ workspaceId, fileId, title, alt }: { workspaceId: string; fileId: string; title: string; alt?: string }) {
  const src = backendUrl(`/api/workspaces/${encodeURIComponent(workspaceId)}/files/${encodeURIComponent(fileId)}/asset`);
  return (
    <section className="image-component">
      <h3>{title}</h3>
      <img src={src} alt={alt || title} />
    </section>
  );
}
