"use client";

import { PlotlyChart } from "./PlotlyChart";
import { ChartImage } from "./ChartImage";
import { MarkdownDocument, renderMarkdownContent } from "./MarkdownDocument";
import { useEffect, useRef, useState } from "react";
import { ArrowDownRight, ArrowLeft, ArrowRight, ArrowUpRight, BookOpenText, Check, ExternalLink, Minus, Sparkles, X } from "lucide-react";
import type { CanvasCard, CanvasComponent, CanvasView, SourceRef } from "@/lib/ui-types";

function SourceDrawer({ sources, onClose }: { sources: SourceRef[]; onClose: () => void }) {
  return (
    <aside className="source-drawer">
      <div className="source-drawer-head">
        <div><div className="eyebrow">Evidence</div><h3>Sources</h3></div>
        <button className="drawer-close" onClick={onClose}><X size={17}/></button>
      </div>
      <div className="source-list">
        {sources.map((source, index) => (
          <div className="source-item" key={source.id}>
            <div className="source-index">{index + 1}</div>
            <div className="source-copy">
              <strong>{source.title}</strong>
              <span>{source.kind}{source.detail ? ` · ${source.detail}` : ""}</span>
            </div>
            {source.url && <a href={source.url} target="_blank" rel="noreferrer"><ExternalLink size={15}/></a>}
          </div>
        ))}
      </div>
    </aside>
  );
}

function ComponentView({ component, workspaceId }: { component: CanvasComponent; workspaceId: string }) {
  if (component.type === "plotly") return <PlotlyChart workspaceId={workspaceId} fileId={component.fileId} title={component.title} />;
  if (component.type === "image") return <ChartImage workspaceId={workspaceId} fileId={component.fileId} title={component.title} alt={component.alt} />;
  if (component.type === "markdown") return <MarkdownDocument workspaceId={workspaceId} fileId={component.fileId} title={component.title} />;
  if (component.type === "markdown_text") return <article className="markdown-component">{component.title && <div className="markdown-source-title">{component.title}</div>}{renderMarkdownContent(component.content)}</article>;
  if (component.type === "download") return <div className="download-component"><div className="eyebrow">FILE READY</div><h3>{component.title}</h3><a href={component.url} download={component.filename}>Download {component.filename}</a></div>;
  if (component.type === "metric") {
    const TrendIcon = component.trend === "up" ? ArrowUpRight : component.trend === "down" ? ArrowDownRight : Minus;
    return (
      <div className="metric-component">
        <div className="metric-label">{component.label}</div>
        <div className="metric-value-row"><strong>{component.value}</strong><TrendIcon size={18}/></div>
        {component.detail && <p>{component.detail}</p>}
      </div>
    );
  }
  if (component.type === "table") {
    return (
      <div className="table-component">
        {component.title && <h3>{component.title}</h3>}
        <div className="table-scroll"><table><thead><tr>{component.columns.map((column) => <th key={column}>{column}</th>)}</tr></thead><tbody>
          {component.rows.map((row, rowIndex) => <tr key={rowIndex}>{component.columns.map((_, colIndex) => <td key={colIndex}>{row[colIndex] ?? ""}</td>)}</tr>)}
        </tbody></table></div>
      </div>
    );
  }
  if (component.type === "timeline") {
    return (
      <div className="timeline-component">
        {component.title && <h3>{component.title}</h3>}
        <div className="timeline-list">{component.items.map((item, index) => (
          <div className="timeline-item" key={`${item.label}-${index}`}><div className="timeline-dot"/><div><span>{item.label}</span><strong>{item.title}</strong>{item.detail && <p>{item.detail}</p>}</div></div>
        ))}</div>
      </div>
    );
  }
  if (component.type === "callout") {
    return <div className={`callout-component ${component.tone ?? "neutral"}`}><div className="eyebrow">{component.tone ?? "note"}</div><h3>{component.title}</h3><p>{component.body}</p></div>;
  }
  if (component.type !== "code") return null;
  return (
    <div className="code-component">
      <div className="code-head"><strong>{component.title ?? "Code"}</strong><span>{component.language ?? "text"}</span></div>
      <pre><code>{component.code}</code></pre>
    </div>
  );
}

function CardView({ card, selected, onClick, story = false }: { card: CanvasCard; selected: boolean; onClick: (card: CanvasCard) => void; story?: boolean }) {
  const evidenceCount = card.sourceIds?.length ?? 0;
  const content = (
    <>
      <div className="card-topline">
        {card.eyebrow && <div className="eyebrow">{card.eyebrow}</div>}
        {card.interactive && (selected ? <Check size={15}/> : <ArrowRight size={15}/>)}
      </div>
      <div className="card-title-row"><h3>{card.title}</h3>{card.metric && <strong>{card.metric}</strong>}</div>
      {card.body && <p>{card.body}</p>}
      {card.meta && <div className="card-meta">{card.meta}</div>}
      {(evidenceCount > 0 || (card.interactive && card.actionHint)) && (
        <div className="card-action">
          {evidenceCount ? `${evidenceCount} source${evidenceCount > 1 ? "s" : ""}` : ""}
          {evidenceCount > 0 && card.interactive && card.actionHint ? " · " : ""}
          {card.interactive ? card.actionHint : ""}
        </div>
      )}
    </>
  );

  if (!card.interactive) {
    return (
      <article
        className="canvas-card informational-card"
        data-canvas-section={story ? undefined : `card:${card.id}`}
        data-section-title={story ? undefined : card.title}
      >
        {content}
      </article>
    );
  }

  return (
    <button
      className={`canvas-card interactive-card ${selected ? "selected" : ""}`}
      data-canvas-section={story ? undefined : `card:${card.id}`}
      data-section-title={story ? undefined : card.title}
      onClick={() => onClick(card)}
    >
      {content}
    </button>
  );
}

export function Canvas({
  workspaceId,
  view,
  selectedCardId,
  canGoBack,
  onBack,
  onCardClick,
  onStorySegmentClick,
  onStorySuggestion,
}: {
  workspaceId: string;
  view: CanvasView;
  selectedCardId?: string;
  canGoBack: boolean;
  onBack: () => void;
  onCardClick: (card: CanvasCard) => void;
  onStorySegmentClick: (target: string) => void;
  onStorySuggestion: (prompt: string) => void;
}) {
  const shellRef = useRef<HTMLElement>(null);
  useEffect(() => {
    if (view.story) window.scrollTo({ top: 0, behavior: "auto" });
    else shellRef.current?.querySelector<HTMLElement>("[data-canvas-section]")?.scrollIntoView({ block: "start", behavior: "instant" });
    setSourcesOpen(false);
  }, [view]);
  const [sourcesOpen, setSourcesOpen] = useState(false);
  const sources = view.sources ?? [];
  const story = view.story;
  const activeIndex = story ? Math.max(0, story.segments.findIndex(segment => segment.id === story.activeSegmentId)) : -1;
  const activeSegment = story?.segments[activeIndex];

  if (story && activeSegment) {
    const atEnd = activeIndex === story.segments.length - 1;
    return (
      <section className="canvas-shell story-mode" ref={shellRef}>
        <div className="canvas-head story-canvas-head" data-canvas-section={`story:${activeSegment.id}`} data-section-title={activeSegment.title}>
          <div className="story-heading">
            <div className="canvas-kicker"><Sparkles size={14} /> GUIDED STORY <span>{activeIndex + 1} / {story.segments.length}</span></div>
            <div className="story-overline">{view.title}</div>
            <div className="title-line">
              {canGoBack && <button className="back-btn" onClick={onBack} aria-label="Go back"><ArrowLeft size={17}/></button>}
              <h1>{activeSegment.title}</h1>
            </div>
            {activeSegment.subtitle && <p>{activeSegment.subtitle}</p>}
          </div>
          <div className="canvas-actions">
            {sources.length > 0 && <button className="source-btn" onClick={() => setSourcesOpen(true)}><BookOpenText size={14}/> Sources {sources.length}</button>}
            <div className="canvas-source">{view.source ?? "Conversation"}</div>
          </div>
        </div>

        <div className="story-steps" role="tablist" aria-label="Story segments">
          {story.segments.map((segment, index) => (
            <button
              role="tab"
              aria-selected={segment.id === activeSegment.id}
              className={`${segment.id === activeSegment.id ? "active" : ""} ${story.visitedSegmentIds.includes(segment.id) ? "visited" : ""}`}
              key={segment.id}
              onClick={() => onStorySegmentClick(segment.id)}
              title={segment.title}
            >
              <span>{index + 1}</span><strong>{segment.title}</strong>
            </button>
          ))}
        </div>

        <div className="story-stage">
          {activeSegment.body && <p className="story-body">{activeSegment.body}</p>}

          {activeSegment.components && activeSegment.components.length > 0 && (
            <div className="component-grid">{activeSegment.components.map((component) => <div className={`focus-section section-${component.type}`} style={"span" in component && component.span ? { gridColumn: `span ${component.span} / span ${component.span}` } : undefined} key={component.id}><ComponentView workspaceId={workspaceId} component={component}/></div>)}</div>
          )}

          {activeSegment.map?.embedUrl && (
            <div className="map-panel"><iframe title={`${activeSegment.title} map`} src={activeSegment.map.embedUrl} loading="lazy" referrerPolicy="no-referrer-when-downgrade" allowFullScreen /></div>
          )}

          {activeSegment.cards && activeSegment.cards.length > 0 && (
            <div className="card-grid">{activeSegment.cards.map((card) => (
              <CardView card={card} selected={selectedCardId === card.id} onClick={onCardClick} story key={card.id}/>
            ))}</div>
          )}

          {activeSegment.bullets && activeSegment.bullets.length > 0 && (
            <div className="bullet-panel">{activeSegment.bullets.map((item, idx) => <div className="bullet" key={`${idx}-${item}`}><span>{idx + 1}</span><p>{item}</p></div>)}</div>
          )}

          {atEnd && story.suggestedNext && (
            <button className="story-recommendation" onClick={() => onStorySuggestion(story.suggestedNext!.prompt)}>
              <div><div className="eyebrow">Recommended next</div><strong>{story.suggestedNext.title}</strong><p>{story.suggestedNext.reason}</p></div>
              <ArrowRight size={20}/>
            </button>
          )}
        </div>

        {sourcesOpen && sources.length > 0 && <SourceDrawer sources={sources} onClose={() => setSourcesOpen(false)} />}
      </section>
    );
  }

  return (
    <section className={`canvas-shell ${view.kind === "welcome" ? "welcome-mode" : ""}`} ref={shellRef}>
      {view.kind === "welcome" ? (
        <div className="welcome-stage" data-canvas-section="overview" data-section-title={view.title}>
          <div className="orb orb-one" />
          <div className="orb orb-two" />
          {view.title && <h1>{view.title}</h1>}
        </div>
      ) : (
        <>
          <div className="canvas-head" data-canvas-section="overview" data-section-title={view.title}>
            <div>
              <div className="canvas-kicker"><Sparkles size={14} /> LIVE CANVAS</div>
              <div className="title-line">
                {canGoBack && <button className="back-btn" onClick={onBack} aria-label="Go back"><ArrowLeft size={17}/></button>}
                <h1>{view.title}</h1>
              </div>
              {view.subtitle && <p>{view.subtitle}</p>}
            </div>
            <div className="canvas-actions">
              {sources.length > 0 && <button className="source-btn" onClick={() => setSourcesOpen(true)}><BookOpenText size={14}/> Sources {sources.length}</button>}
              <div className="canvas-source">{view.source ?? "Conversation"}</div>
            </div>
          </div>
          <div className="section-hint">Say “next section”, “previous section”, or name what you want to see.</div>
        </>
      )}

      {view.components && view.components.length > 0 && (
        <div className="component-grid">{view.components.map((component) => <div className={`focus-section section-${component.type}`} style={"span" in component && component.span ? { gridColumn: `span ${component.span} / span ${component.span}` } : undefined} data-canvas-section={`component:${component.id}`} data-section-title={component.type === "metric" ? component.label : component.title || component.type} key={component.id}><ComponentView workspaceId={workspaceId} component={component}/></div>)}</div>
      )}

      {view.kind === "places" && view.map?.embedUrl && (
        <div className="map-panel" data-canvas-section="map" data-section-title="Map">
          <iframe
            title={`${view.title} map`}
            src={view.map.embedUrl}
            loading="lazy"
            referrerPolicy="no-referrer-when-downgrade"
            allowFullScreen
          />
        </div>
      )}

      {view.cards && view.cards.length > 0 && (
        <div className="card-grid">
          {view.cards.map((card) => (
            <CardView card={card} selected={selectedCardId === card.id} onClick={onCardClick} key={card.id}/>
          ))}
        </div>
      )}

      {view.bullets && view.bullets.length > 0 && (
        <div className="bullet-panel">
          {view.bullets.map((item, idx) => <div className="bullet" data-canvas-section={`bullet:${idx + 1}`} data-section-title={`Point ${idx + 1}`} key={`${idx}-${item}`}><span>{idx + 1}</span><p>{item}</p></div>)}
        </div>
      )}

      {sourcesOpen && sources.length > 0 && <SourceDrawer sources={sources} onClose={() => setSourcesOpen(false)} />}
    </section>
  );
}
