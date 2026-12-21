from uuid import uuid4

from .db import connect


def list_contacts(workspace_id: str) -> list[dict]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT id, name, email FROM contacts WHERE workspace_id=? ORDER BY name COLLATE NOCASE, email",
            (workspace_id,),
        ).fetchall()
    return [dict(row) for row in rows]


def save_contact(workspace_id: str, name: str, email: str) -> dict:
    with connect() as conn:
        conn.execute(
            "INSERT INTO contacts(id, workspace_id, name, email) VALUES (?, ?, ?, ?) "
            "ON CONFLICT(workspace_id, email) DO UPDATE SET name=excluded.name",
            (str(uuid4()), workspace_id, name, email),
        )
        row = conn.execute(
            "SELECT id, name, email FROM contacts WHERE workspace_id=? AND email=?", (workspace_id, email),
        ).fetchone()
        conn.commit()
    return dict(row)


def delete_contact(workspace_id: str, contact_id: str) -> bool:
    with connect() as conn:
        deleted = conn.execute("DELETE FROM contacts WHERE workspace_id=? AND id=?", (workspace_id, contact_id)).rowcount
        conn.commit()
    return bool(deleted)


def find_contacts(workspace_id: str, name: str) -> list[dict]:
    target = " ".join(name.casefold().split())
    if not target:
        return []
    contacts = list_contacts(workspace_id)
    exact = [c for c in contacts if target in (" ".join(c["name"].casefold().split()), c["email"].casefold())]
    matches = exact or [c for c in contacts if target in c["name"].casefold() or target in c["email"].casefold()]
    return [{**c, "source": "saved_contact", "match_type": "exact" if exact else "partial", "count": 0, "examples": []} for c in matches]
