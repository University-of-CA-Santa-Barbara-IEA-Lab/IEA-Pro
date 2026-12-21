"use client";

import { Brain, Cable, Mail, MessageSquarePlus, Settings2, Users, Waves } from "lucide-react";

export function Sidebar({
  workspaceName,
  sessionLabel,
  gmailConnected,
  onNewConversation,
  onConnectGmail,
  onOpenContacts,
}: {
  workspaceName: string;
  sessionLabel: string;
  gmailConnected: boolean;
  onNewConversation: () => void;
  onConnectGmail: () => void;
  onOpenContacts: () => void;
}) {
  return (
    <aside className="sidebar">
      <div className="brand"><div className="brand-mark"><Waves size={18}/></div><span>Voice Canvas</span></div>
      <button className="new-chat" onClick={onNewConversation}><MessageSquarePlus size={17}/> New conversation</button>
      <div className="workspace-chip">
        <strong>{workspaceName}</strong>
        <span>{sessionLabel}</span>
      </div>
      <div className="side-label">Workspace</div>
      <nav>
        <button className="nav-active"><Brain size={17}/> Memory</button>
        <button><Cable size={17}/> Integrations</button>
        <button className={gmailConnected ? "connected-nav" : ""} onClick={onConnectGmail}>
          <Mail size={17}/> Google <span className="nav-status">{gmailConnected ? "Connected" : "Connect"}</span>
        </button>
        <button onClick={onOpenContacts}><Users size={17}/> Contacts</button>
        <button><Settings2 size={17}/> Settings</button>
      </nav>
      <div className="sidebar-footer"><div className="avatar">S</div><div><strong>Local prototype</strong><span>macOS</span></div></div>
    </aside>
  );
}
