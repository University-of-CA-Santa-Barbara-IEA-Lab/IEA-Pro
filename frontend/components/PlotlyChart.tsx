"use client";

import { useEffect, useRef, useState } from "react";
import type { Data, Layout, Frame } from "plotly.js";
import { api } from "@/lib/api";

type ChartResponse = { relative_path: string; figure: { data: Data[]; layout?: Partial<Layout>; frames?: Frame[] } };

export function PlotlyChart({ workspaceId, fileId, title }: { workspaceId: string; fileId: string; title: string }) {
  const container = useRef<HTMLDivElement>(null);
  const [status, setStatus] = useState("Loading chart…");
  useEffect(() => {
    const node = container.current;
    if (!node) return;
    let disposed = false;
    let plotly: typeof import("plotly.js") | undefined;
    let observer: ResizeObserver | undefined;
    let resizeFrame: number | undefined;
    const controller = new AbortController();
    setStatus("Loading chart…");
    void (async () => {
      try {
        const [module, chart] = await Promise.all([
          import("plotly.js-dist-min"),
          api<ChartResponse>(`/api/workspaces/${encodeURIComponent(workspaceId)}/files/${encodeURIComponent(fileId)}/chart`, { signal: controller.signal }),
        ]);
        if (disposed) return;
        plotly = module.default;
        const authoredHeight = typeof chart.figure.layout?.height === "number" ? chart.figure.layout.height : 420;
        const chartHeight = Math.max(420, authoredHeight);
        node.style.height = `${chartHeight}px`;
        const layout = { ...chart.figure.layout, autosize: true, width: undefined, height: chartHeight };
        await plotly.newPlot(node, chart.figure.data, layout, { responsive: true, displaylogo: false });
        if (disposed) { plotly.purge(node); return; }
        if (chart.figure.frames?.length) await plotly.addFrames(node, chart.figure.frames);
        if (disposed) { plotly.purge(node); return; }
        const resize = () => {
          if (resizeFrame !== undefined) cancelAnimationFrame(resizeFrame);
          resizeFrame = requestAnimationFrame(() => {
            resizeFrame = undefined;
            const { width, height } = node.getBoundingClientRect();
            if (disposed || !node.isConnected || width === 0 || height === 0) return;

            // Plotly rejects when a resize races with unmounting or a hidden tab/panel.
            // The observer can still deliver a queued notification in either state.
            try {
              void Promise.resolve(plotly?.Plots.resize(node)).catch(() => undefined);
            } catch {
              // A synchronous throw is the same benign lifecycle race.
            }
          });
        };
        observer = new ResizeObserver(resize);
        observer.observe(node);
        setStatus("");
      } catch (error) {
        if (!disposed) setStatus(`Could not display chart: ${error instanceof Error ? error.message : String(error)}`);
      }
    })();
    return () => {
      disposed = true;
      controller.abort();
      observer?.disconnect();
      if (resizeFrame !== undefined) cancelAnimationFrame(resizeFrame);
      plotly?.purge(node);
    };
  }, [workspaceId, fileId]);
  return <section className="plotly-component"><h3>{title}</h3>{status && <p role="status">{status}</p>}<div ref={container} className="plotly-surface" aria-label={title} /></section>;
}
