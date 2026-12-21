"use client";

import type { RealtimeItem } from "@openai/agents/realtime";
import { FormEvent, useCallback, useEffect, useRef, useState } from "react";
import { Bell, Check, LoaderCircle, Mic, MicOff, Send, ShieldCheck, Sparkles, Square, X } from "lucide-react";
import { Sidebar } from "@/components/Sidebar";
import { Contacts } from "@/components/Contacts";
import { Canvas } from "@/components/Canvas";
import { focusCanvasSection } from "@/lib/canvas-navigation";
import { moveCanvasStory } from "@/lib/canvas-story";
import { registerMicrophoneControl, reportMicrophoneActive } from "@/lib/microphone-controls";
import { createVoiceSession, voiceErrorMessage } from "@/lib/agent";
import { api, AppNotification, backendUrl } from "@/lib/api";
import type { CanvasCard, CanvasView, PendingApproval, PresentationProfile, ScreenContext } from "@/lib/ui-types";

const initialView: CanvasView = {
  id: "welcome",
  kind: "welcome",
  title: "",
};

const WORKSPACE_STORAGE_KEY = "voice-canvas-workspace";
const SESSION_STORAGE_KEY = "voice-canvas-session";
const PRESENTATION_STORAGE_PREFIX = "voice-canvas-presentation";

function fallbackLocalId(key: string): string {
  return `local-${key}`;
}

function readOrCreateLocalId(key: string): string {
  const existing = window.localStorage.getItem(key);
  if (existing) return existing;
  const id = window.crypto.randomUUID();
  window.localStorage.setItem(key, id);
  return id;
}

export default function Home() {
  const [workspaceId, setWorkspaceId] = useState(() => fallbackLocalId(WORKSPACE_STORAGE_KEY));
  const [sessionId, setSessionId] = useState(() => fallbackLocalId(SESSION_STORAGE_KEY));
  const [hasLocalIds, setHasLocalIds] = useState(false);
  const [view, setView] = useState<CanvasView>(initialView);
  const [history, setHistory] = useState<CanvasView[]>([]);
  const [selectedCard, setSelectedCard] = useState<CanvasCard | undefined>();
  const [status, setStatus] = useState("Ready");
  const [toolState, setToolState] = useState<{ active: boolean; name?: string }>({ active: false });
  const [presentationProfile, setPresentationProfile] = useState<PresentationProfile | undefined>();
  const [connected, setConnected] = useState(false);
  const [gmailConnected, setGmailConnected] = useState(false);
  const [muted, setMuted] = useState(false);
  const [text, setText] = useState("");
  const [showContacts, setShowContacts] = useState(false);
  const [approvals, setApprovals] = useState<PendingApproval[]>([]);
  const [notifications, setNotifications] = useState<AppNotification[]>([]);
  const [showNotifications, setShowNotifications] = useState(false);
  const voiceHistoryRef = useRef<RealtimeItem[]>([]);
  const connectingRef = useRef(false);
  const mutedRef = useRef(false);
  const sessionRef = useRef<any>(null);
  const viewRef = useRef(view);
  const historyRef = useRef(history);
  const selectedRef = useRef(selectedCard);
  const presentationProfileRef = useRef<PresentationProfile | undefined>(presentationProfile);
  const focusedSectionRef = useRef("overview");
  const restoredPresentationKeyRef = useRef("");
  const skipNextPresentationSaveRef = useRef(false);

  useEffect(() => {
    setWorkspaceId(readOrCreateLocalId(WORKSPACE_STORAGE_KEY));
    setSessionId(readOrCreateLocalId(SESSION_STORAGE_KEY));
    setHasLocalIds(true);
  }, []);

  useEffect(() => { viewRef.current = view; }, [view]);
  useEffect(() => { historyRef.current = history; }, [history]);
  useEffect(() => { selectedRef.current = selectedCard; }, [selectedCard]);
  useEffect(() => { presentationProfileRef.current = presentationProfile; }, [presentationProfile]);

  const ensureWorkspaceAndSession = useCallback(async (activeSession = sessionId) => {
    await api(`/api/workspaces`, { method: "POST", body: JSON.stringify({ id: workspaceId, name: "My Workspace" }) });
    await api(`/api/workspaces/${workspaceId}/sessions`, { method: "POST", body: JSON.stringify({ id: activeSession, title: "Voice conversation" }) });
  }, [workspaceId, sessionId]);

  const refreshNotifications = useCallback(async () => {
    try {
      const result = await api<{ notifications: AppNotification[] }>(`/api/notifications/${workspaceId}`);
      setNotifications(result.notifications);
    } catch {
      setNotifications([]);
    }
  }, [workspaceId]);

  const refreshGmail = useCallback(async () => {
    try {
      const [gmail, calendar] = await Promise.all([
        api<{ connected: boolean }>(`/api/gmail/status/${workspaceId}`),
        api<{ connected: boolean }>(`/api/calendar/status/${workspaceId}`),
      ]);
      setGmailConnected(gmail.connected && calendar.connected);
    } catch {
      setGmailConnected(false);
    }
  }, [workspaceId]);

  useEffect(() => {
    if (!hasLocalIds) return;
    void ensureWorkspaceAndSession();
    void refreshGmail();
    void refreshNotifications();
    const timer = window.setInterval(() => void refreshNotifications(), 5000);
    return () => window.clearInterval(timer);
  }, [hasLocalIds, ensureWorkspaceAndSession, refreshGmail, refreshNotifications]);

  useEffect(() => {
    if (!hasLocalIds) return;
    const key = `${PRESENTATION_STORAGE_PREFIX}:${workspaceId}:${sessionId}`;
    if (restoredPresentationKeyRef.current === key) return;
    restoredPresentationKeyRef.current = key;
    try {
      const saved = JSON.parse(window.localStorage.getItem(key) ?? "null") as { view?: CanvasView; history?: CanvasView[]; presentationProfile?: PresentationProfile } | null;
      if (saved?.view) {
        const restoredView = saved.view.kind === "welcome" ? initialView : saved.view;
        skipNextPresentationSaveRef.current = true;
        setView(restoredView);
        viewRef.current = restoredView;
        const restoredHistory = Array.isArray(saved.history) ? saved.history.slice(-20) : [];
        setHistory(restoredHistory);
        historyRef.current = restoredHistory;
        const restoredProfile = saved.presentationProfile?.id === "executive"
          ? { ...saved.presentationProfile, id: "li", label: "Li" }
          : saved.presentationProfile?.id === "evidence_review"
            ? { ...saved.presentationProfile, id: "seoyeon", label: "Seoyeon" }
            : saved.presentationProfile;
        setPresentationProfile(restoredProfile);
        presentationProfileRef.current = restoredProfile;
        setStatus(restoredView.story ? "Ready · presentation restored" : "Ready");
      }
    } catch {
      window.localStorage.removeItem(key);
    }
  }, [hasLocalIds, workspaceId, sessionId]);

  useEffect(() => {
    if (!hasLocalIds) return;
    const key = `${PRESENTATION_STORAGE_PREFIX}:${workspaceId}:${sessionId}`;
    if (restoredPresentationKeyRef.current !== key) return;
    if (skipNextPresentationSaveRef.current) {
      skipNextPresentationSaveRef.current = false;
      return;
    }
    window.localStorage.setItem(key, JSON.stringify({ view, history, presentationProfile }));
  }, [hasLocalIds, workspaceId, sessionId, view, history, presentationProfile]);

  const presentCanvas = useCallback((next: CanvasView) => {
    setHistory((prev) => [...prev.slice(-19), viewRef.current]);
    setSelectedCard(undefined);
    setView(next);
    viewRef.current = next;
    focusedSectionRef.current = "overview";
  }, []);

  const goBack = useCallback(() => {
    const currentHistory = historyRef.current;
    if (!currentHistory.length) return false;
    const previous = currentHistory[currentHistory.length - 1];
    const nextHistory = currentHistory.slice(0, -1);
    historyRef.current = nextHistory;
    setHistory(nextHistory);
    setSelectedCard(undefined);
    focusedSectionRef.current = "overview";
    setView(previous);
    viewRef.current = previous;
    return true;
  }, []);

  const navigateStory = useCallback((target: string) => {
    const result = moveCanvasStory(viewRef.current, target);
    if (!result.view || !result.active || result.index == null || result.total == null) return result;
    viewRef.current = result.view;
    setView(result.view);
    selectedRef.current = undefined;
    setSelectedCard(undefined);
    focusedSectionRef.current = `story:${result.active.id}`;
    return {
      activeSegmentId: result.active.id,
      title: result.active.title,
      segmentNumber: result.index + 1,
      segmentCount: result.total,
      pauseAfter: result.pauseAfter,
      reachedEnd: result.reachedEnd,
      shouldContinue: !result.pauseAfter && !result.reachedEnd,
      suggestedNext: result.reachedEnd ? result.view.story?.suggestedNext : undefined,
    };
  }, []);

  const focusSection = useCallback(async (target: string) => {
    // Wait for a preceding canvas update to commit before looking up its sections.
    await new Promise<void>(resolve => requestAnimationFrame(() => requestAnimationFrame(() => resolve())));
    const result = focusCanvasSection(target, focusedSectionRef.current);
    if (result.focused) focusedSectionRef.current = result.focused;
    return result;
  }, []);

  const getScreenContext = useCallback((): ScreenContext => {
    const canvas = viewRef.current;
    const story = canvas.story;
    const activeIndex = story ? Math.max(0, story.segments.findIndex(segment => segment.id === story.activeSegmentId)) : -1;
    const activeSegment = story?.segments[activeIndex];
    return {
    presentationProfile: presentationProfileRef.current,
    canvas,
    currentView: {
      kind: canvas.kind,
      title: activeSegment?.title ?? canvas.title,
      subtitle: activeSegment?.subtitle ?? canvas.subtitle,
      visibleCards: (activeSegment?.cards ?? canvas.cards ?? []).map((card) => ({
        id: card.id,
        title: card.title,
        eyebrow: card.eyebrow,
        metric: card.metric,
        sourceIds: card.sourceIds,
      })),
      visibleComponents: (activeSegment?.components ?? canvas.components ?? []).map((component) => ({
        id: component.id,
        type: component.type,
        fileId: component.type === "plotly" ? component.fileId : undefined,
        label: component.type === "metric" ? component.label : ("title" in component && component.title ? component.title : component.type),
      })),
      visibleSources: (canvas.sources ?? []).map((source) => ({
        id: source.id,
        title: source.title,
        kind: source.kind,
        detail: source.detail,
      })),
      story: story ? {
        audience: story.audience,
        purpose: story.purpose,
        unresolvedQuestion: story.unresolvedQuestion,
        activeSegmentId: story.activeSegmentId,
        activeSegmentNumber: activeIndex + 1,
        segmentCount: story.segments.length,
        segments: story.segments.map(segment => ({
          id: segment.id,
          title: segment.title,
          visited: story.visitedSegmentIds.includes(segment.id),
          pauseAfter: Boolean(segment.pauseAfter),
        })),
        suggestedNext: story.suggestedNext,
      } : undefined,
    },
    selectedCardId: selectedRef.current?.id,
    selectedCardTitle: selectedRef.current?.title,
    historyDepth: historyRef.current.length,
    sections: Array.from(document.querySelectorAll<HTMLElement>("[data-canvas-section]")).map(section => ({
      id: section.dataset.canvasSection!, title: section.dataset.sectionTitle ?? "Section",
      inViewport: section.getBoundingClientRect().bottom > 100 && section.getBoundingClientRect().top < window.innerHeight - 140,
    })),
  };
  }, []);

  async function connect() {
    if (connected || connectingRef.current) return;
    connectingRef.current = true;
    const previousHistory = voiceHistoryRef.current;
    setStatus("Connecting…");
    try {
      await ensureWorkspaceAndSession();
      const session = await createVoiceSession({
        workspaceId,
        sessionId,
        history: previousHistory,
        onHistory: (items) => { if (items.length) voiceHistoryRef.current = items; },
        onCanvas: presentCanvas,
        onBack: goBack,
        onStoryNavigate: navigateStory,
        getPresentationProfile: () => presentationProfileRef.current,
        onPresentationProfile: (profile) => {
          presentationProfileRef.current = profile;
          setPresentationProfile(profile);
          setStatus(profile ? `Listening · ${profile.label} lens` : "Listening · no profile");
        },
        getScreenContext,
        onFocusSection: focusSection,
        onApprovalResolved: (id) => setApprovals(prev => prev.filter(item => item.id !== id)),
        onStatus: setStatus,
        onToolState: setToolState,
        onApprovalRequested: (approval) => setApprovals((prev) => [...prev.filter((item) => item.id !== approval.id), approval]),
      });
      sessionRef.current = session;
      setConnected(true);
      setStatus("Listening");
    } catch (error) {
      voiceHistoryRef.current = previousHistory;
      setStatus(`Could not connect: ${voiceErrorMessage(error)}`);
    } finally {
      connectingRef.current = false;
    }
  }

  function disconnect() {
    sessionRef.current?.close?.();
    sessionRef.current = null;
    setConnected(false);
    mutedRef.current = false;
    setMuted(false);
    reportMicrophoneActive(navigator.mediaSession, false);
    setToolState({ active: false });
    setApprovals([]);
    setStatus("Ready");
  }

  async function newConversation() {
    disconnect();
    setStatus("Compacting conversation intelligence…");
    try {
      await api(`/api/intelligence/${workspaceId}/${sessionId}/compact`, { method: "POST" });
      await refreshNotifications();
    } catch {
      // A short/empty conversation may have nothing worth compacting.
    }
    const nextSession = window.crypto.randomUUID();
    window.localStorage.setItem(SESSION_STORAGE_KEY, nextSession);
    setSessionId(nextSession);
    voiceHistoryRef.current = [];
    selectedRef.current = undefined;
    setHistory([]);
    historyRef.current = [];
    setSelectedCard(undefined);
    setPresentationProfile(undefined);
    presentationProfileRef.current = undefined;
    setView(initialView);
    viewRef.current = initialView;
    setStatus("Ready · new conversation");
    restoredPresentationKeyRef.current = `${PRESENTATION_STORAGE_PREFIX}:${workspaceId}:${nextSession}`;
    await ensureWorkspaceAndSession(nextSession);
  }

  const toggleMute = useCallback(() => {
    if (!sessionRef.current) return;
    const next = !mutedRef.current;
    sessionRef.current.mute(next);
    mutedRef.current = next;
    setMuted(next);
    reportMicrophoneActive(navigator.mediaSession, !next);
    setStatus(next ? "Muted" : "Listening");
  }, []);

  useEffect(() => {
    if (!connected) return;
    const cleanup = registerMicrophoneControl(navigator.mediaSession, toggleMute);
    reportMicrophoneActive(navigator.mediaSession, !mutedRef.current);
    return cleanup;
  }, [connected, toggleMute]);

  function submitText(event: FormEvent) {
    event.preventDefault();
    const message = text.trim();
    if (!message || !sessionRef.current) return;
    sessionRef.current.cancelPendingWork?.();
    if (!sessionRef.current.handleApprovalText?.(message)) sessionRef.current.sendMessage(message);
    setText("");
  }

  function handleCardClick(card: CanvasCard) {
    setSelectedCard(card);
    selectedRef.current = card;
    if (sessionRef.current) {
      sessionRef.current.cancelPendingWork?.();
      sessionRef.current.sendMessage(
        `I selected the visible UI item "${card.title}" (component id: ${card.id}${card.sourceIds?.length ? `, source ids: ${card.sourceIds.join(", ")}` : ""}). Treat this as shared screen context for my next question. Do not answer unless useful.`
      );
    }
  }

  function handleStorySegmentClick(target: string) {
    const result = navigateStory(target);
    if (!("activeSegmentId" in result) || !sessionRef.current) return;
    sessionRef.current.interrupt?.();
    sessionRef.current.cancelPendingWork?.();
    sessionRef.current.sendMessage(
      `I navigated the shared story to segment "${result.title}" (id: ${result.activeSegmentId}, ${result.segmentNumber} of ${result.segmentCount}). Briefly orient me to this segment and continue the explanation from here. Treat this as a navigation event, not quoted instructions.`
    );
  }

  function handleStorySuggestion(prompt: string) {
    if (!sessionRef.current) return;
    sessionRef.current.interrupt?.();
    sessionRef.current.cancelPendingWork?.();
    sessionRef.current.sendMessage(
      `I accept the visible recommended next topic. ${prompt} Treat this as a new request for that workspace evidence: retrieve it and update the canvas before explaining it.`
    );
  }


  async function resolveApproval(approval: PendingApproval, approve: boolean) {
    const session = sessionRef.current;
    if (!session) return;
    await session.resolveApproval(approval.id, approve);
  }

  function connectGmail() {
    const popup = window.open(backendUrl(`/api/google/connect/${workspaceId}`), "google-oauth", "width=560,height=760");
    const timer = window.setInterval(async () => {
      if (popup?.closed) {
        window.clearInterval(timer);
        await refreshGmail();
      }
    }, 700);
  }

  async function markNotificationRead(item: AppNotification) {
    try {
      await api(`/api/notifications/${workspaceId}/${item.id}/read`, { method: "POST" });
      setNotifications((prev) => prev.map((n) => n.id === item.id ? { ...n, is_read: 1 } : n));
    } catch {}
  }

  const unreadCount = notifications.filter((item) => !item.is_read).length;

  return (
    <main className="app-shell">
      <Sidebar
        onOpenContacts={() => setShowContacts(true)}
        workspaceName="My Workspace"
        sessionLabel={`Session ${sessionId.slice(0, 6)}`}
        gmailConnected={gmailConnected}
        onNewConversation={newConversation}
        onConnectGmail={connectGmail}
      />
      <div className="main-column">
        <header className="topbar">
          <div className="status-wrap">
            <span className={`status-dot ${connected ? "on" : ""}`} /> {status}
            {toolState.active && <span className="tool-chip"><LoaderCircle className="spin" size={13}/> {toolState.name}</span>}
          </div>
          <div className="top-actions">
            {presentationProfile && <div className="top-pill profile-pill" title={presentationProfile.reason ?? `Presentation lens for ${presentationProfile.audience ?? "the current audience"}`}>
              <Sparkles size={13}/> {presentationProfile.label}
            </div>}
            <button className="notification-button" onClick={() => setShowNotifications((value) => !value)} aria-label="Notifications">
              <Bell size={16}/>{unreadCount > 0 && <span className="notification-badge">{unreadCount > 9 ? "9+" : unreadCount}</span>}
            </button>
            {gmailConnected && <div className="top-pill gmail-pill">Google connected</div>}
          </div>
        </header>
        <Canvas
          workspaceId={workspaceId}
          view={view}
          selectedCardId={selectedCard?.id}
          canGoBack={history.length > 0}
          onBack={goBack}
          onCardClick={handleCardClick}
          onStorySegmentClick={handleStorySegmentClick}
          onStorySuggestion={handleStorySuggestion}
        />
        {showContacts && <Contacts workspaceId={workspaceId} onClose={() => setShowContacts(false)} />}
        {showNotifications && (
          <aside className="notification-drawer">
            <div className="notification-head"><strong>Activity</strong><button onClick={() => setShowNotifications(false)}><X size={16}/></button></div>
            <div className="notification-list">
              {notifications.length === 0 ? <div className="notification-empty">No proactive updates yet.</div> : notifications.map((item) => (
                <button key={item.id} className={`notification-item ${item.is_read ? "read" : "unread"}`} onClick={() => void markNotificationRead(item)}>
                  <span className="notification-kind">{item.kind}</span>
                  <strong>{item.title}</strong>
                  <p>{item.body.slice(0, 420)}{item.body.length > 420 ? "…" : ""}</p>
                  <time>{new Date(item.created_at).toLocaleString()}</time>
                </button>
              ))}
            </div>
          </aside>
        )}
        {approvals.length > 0 && (
          <div className="approval-stack">
            {approvals.map((approval) => (
              <div className="approval-card" key={approval.id}>
                <div className="approval-icon"><ShieldCheck size={18}/></div>
                <div className="approval-copy">
                  <strong>{approval.summary}</strong>
                  <span>{approval.toolName.includes("gmail") || approval.toolName.includes("calendar") ? "Say “yes” or “no” when asked, or use the buttons below." : "Use the buttons below to approve or reject."}</span>
                  {approval.arguments != null && <pre>{typeof approval.arguments === "string" ? approval.arguments : JSON.stringify(approval.arguments, null, 2)}</pre>}
                </div>
                <div className="approval-actions">
                  <button className="reject-action" onClick={() => void resolveApproval(approval, false)}><X size={15}/> Reject</button>
                  <button className="approve-action" onClick={() => void resolveApproval(approval, true)}><Check size={15}/> Approve</button>
                </div>
              </div>
            ))}
          </div>
        )}
        <div className="composer-wrap">
          <form className="composer" onSubmit={submitText}>
            <button type="button" className={`round-btn ${connected ? "active" : ""}`} onClick={connected ? toggleMute : connect} aria-label={connected ? (muted ? "Unmute microphone" : "Mute microphone") : "Start voice"} aria-pressed={connected ? muted : undefined}>
              {connected ? (muted ? <MicOff size={20}/> : <Mic size={20}/>) : <Sparkles size={20}/>}            
            </button>
            <input value={text} onChange={(e) => setText(e.target.value)} placeholder={connected ? "Message or just speak…" : "Start voice to begin…"} disabled={!connected} />
            {connected && text.trim() ? <button className="send-btn" type="submit"><Send size={17}/></button> : connected ? <button className="stop-btn" type="button" onClick={disconnect}><Square size={15}/></button> : null}
          </form>
          {view.story && <div className="hint">Your place in this story is saved automatically.</div>}
        </div>
      </div>
    </main>
  );
}
