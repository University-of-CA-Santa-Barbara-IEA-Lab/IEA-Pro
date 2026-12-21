"use client";

import { FormEvent, useEffect, useState } from "react";
import { X } from "lucide-react";
import { api } from "@/lib/api";

type Contact = { id: string; name: string; email: string };

export function Contacts({ workspaceId, onClose }: { workspaceId: string; onClose: () => void }) {
  const [contacts, setContacts] = useState<Contact[]>([]);
  const [name, setName] = useState("");
  const [email, setEmail] = useState("");
  const [busy, setBusy] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const endpoint = `/api/contacts/${encodeURIComponent(workspaceId)}`;

  useEffect(() => {
    let active = true;
    api<{ contacts: Contact[] }>(endpoint)
      .then(result => { if (active) setContacts(result.contacts); })
      .catch(error => { if (active) setError(String(error)); })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [endpoint]);

  async function save(event: FormEvent) {
    event.preventDefault();
    if (busy || loading) return;
    setBusy(true);
    setError("");
    try {
      const contact = await api<Contact>(endpoint, { method: "POST", body: JSON.stringify({ name: name.trim(), email: email.trim() }) });
      setContacts(previous => [...previous.filter(item => item.id !== contact.id), contact].sort((a, b) => a.name.localeCompare(b.name)));
      setName("");
      setEmail("");
    } catch (error) { setError(String(error)); }
    finally { setBusy(false); }
  }

  async function remove(contact: Contact) {
    setBusy(true);
    setError("");
    try {
      await api(`${endpoint}/${encodeURIComponent(contact.id)}`, { method: "DELETE" });
      setContacts(previous => previous.filter(item => item.id !== contact.id));
    } catch (error) { setError(String(error)); }
    finally { setBusy(false); }
  }

  return <section className="contacts-panel" aria-labelledby="contacts-title">
    <div className="contacts-heading"><h2 id="contacts-title">Contacts</h2><button onClick={onClose} aria-label="Close contacts"><X size={18}/></button></div>
    <p>Save a name and email, then say “Send email to Wonsik.” Contacts stay available across conversations in this workspace.</p>
    <form onSubmit={save}>
      <label>Name<input autoFocus required maxLength={120} value={name} onChange={event => setName(event.target.value)} placeholder="Wonsik" /></label>
      <label>Email<input required type="email" maxLength={254} value={email} onChange={event => setEmail(event.target.value)} placeholder="name@example.com" /></label>
      <button type="submit" disabled={busy || loading || !name.trim() || !email.trim()}>{busy ? "Saving…" : "Save contact"}</button>
    </form>
    <p className="contacts-help">Saving an existing email updates its name. To change an address, remove the old contact and add it again.</p>
    {error && <p role="alert" className="contacts-error">{error}</p>}
    {loading ? <p role="status">Loading contacts…</p> : contacts.length === 0 ? <p>No saved contacts yet.</p> :
      <ul>{contacts.map(contact => <li key={contact.id}><div><strong>{contact.name}</strong><span>{contact.email}</span></div><button disabled={busy} onClick={() => void remove(contact)} aria-label={`Remove ${contact.name} (${contact.email})`}>Remove</button></li>)}</ul>}
  </section>;
}
