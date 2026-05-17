"""
Logist AI Bot — SQLite CRM
Clients, messages, tasks, calls
"""
import sqlite3, json, os, re
from datetime import datetime

DB_PATH = os.path.join(os.path.dirname(__file__), 'logist.db')

def conn():
    c = sqlite3.connect(DB_PATH, check_same_thread=False)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA journal_mode=WAL")
    c.execute("PRAGMA foreign_keys=ON")
    return c

def init():
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    c = conn()
    c.executescript("""
    CREATE TABLE IF NOT EXISTS clients (
        id          INTEGER PRIMARY KEY AUTOINCREMENT,
        tg_id       INTEGER UNIQUE,
        name        TEXT NOT NULL,
        company     TEXT DEFAULT '',
        role        TEXT DEFAULT '',
        phone       TEXT DEFAULT '',
        email       TEXT DEFAULT '',
        country     TEXT DEFAULT '',
        language    TEXT DEFAULT 'ru',
        routes      TEXT DEFAULT '[]',
        cargo_types TEXT DEFAULT '[]',
        status      TEXT DEFAULT 'lead',
        rating      INTEGER DEFAULT 0,
        notes       TEXT DEFAULT '',
        created_at  TEXT DEFAULT (datetime('now')),
        updated_at  TEXT DEFAULT (datetime('now'))
    );
    CREATE TABLE IF NOT EXISTS messages (
        id          INTEGER PRIMARY KEY AUTOINCREMENT,
        client_id   INTEGER REFERENCES clients(id) ON DELETE CASCADE,
        tg_msg_id   INTEGER,
        direction   TEXT DEFAULT 'in',
        channel     TEXT DEFAULT 'telegram',
        text        TEXT NOT NULL,
        language    TEXT DEFAULT 'ru',
        is_urgent   INTEGER DEFAULT 0,
        is_read     INTEGER DEFAULT 0,
        translation TEXT,
        created_at  TEXT DEFAULT (datetime('now'))
    );
    CREATE TABLE IF NOT EXISTS tasks (
        id          INTEGER PRIMARY KEY AUTOINCREMENT,
        client_id   INTEGER REFERENCES clients(id),
        title       TEXT NOT NULL,
        description TEXT DEFAULT '',
        due_date    TEXT,
        status      TEXT DEFAULT 'open',
        created_at  TEXT DEFAULT (datetime('now'))
    );
    CREATE TABLE IF NOT EXISTS calls (
        id          INTEGER PRIMARY KEY AUTOINCREMENT,
        client_id   INTEGER REFERENCES clients(id),
        summary     TEXT DEFAULT '',
        transcript  TEXT DEFAULT '',
        created_at  TEXT DEFAULT (datetime('now'))
    );
    CREATE INDEX IF NOT EXISTS idx_clients_tg   ON clients(tg_id);
    CREATE INDEX IF NOT EXISTS idx_msgs_client  ON messages(client_id);
    CREATE INDEX IF NOT EXISTS idx_msgs_unread  ON messages(is_read);
    CREATE INDEX IF NOT EXISTS idx_tasks_status ON tasks(status);
    """)
    c.commit()
    c.close()

# ── CLIENTS ──────────────────────────────────

def get_or_create_client(tg_id: int, name: str, language: str = 'ru') -> dict:
    c = conn()
    row = c.execute("SELECT * FROM clients WHERE tg_id=?", (tg_id,)).fetchone()
    if row:
        d = dict(row)
        c.close()
        return d
    c.execute(
        "INSERT INTO clients(tg_id,name,language,status) VALUES(?,?,?,'lead')",
        (tg_id, name, language)
    )
    c.commit()
    row = c.execute("SELECT * FROM clients WHERE tg_id=?", (tg_id,)).fetchone()
    d = dict(row)
    c.close()
    return d

def get_client_by_tg(tg_id: int):
    c = conn()
    row = c.execute("SELECT * FROM clients WHERE tg_id=?", (tg_id,)).fetchone()
    c.close()
    return dict(row) if row else None

def get_client(cid: int):
    c = conn()
    row = c.execute("SELECT * FROM clients WHERE id=?", (cid,)).fetchone()
    c.close()
    return dict(row) if row else None

def all_clients(search: str = '', limit: int = 20) -> list:
    c = conn()
    if search:
        s = f"%{search}%"
        rows = c.execute(
            "SELECT * FROM clients WHERE name LIKE ? OR company LIKE ? OR phone LIKE ? ORDER BY updated_at DESC LIMIT ?",
            (s, s, s, limit)
        ).fetchall()
    else:
        rows = c.execute("SELECT * FROM clients ORDER BY updated_at DESC LIMIT ?", (limit,)).fetchall()
    c.close()
    return [dict(r) for r in rows]

def update_client_field(cid: int, **kwargs):
    c = conn()
    for k, v in kwargs.items():
        if k in ('name','company','role','phone','email','country','language',
                 'status','rating','notes','routes','cargo_types'):
            c.execute(f"UPDATE clients SET {k}=?, updated_at=? WHERE id=?",
                      (v, datetime.now().isoformat(), cid))
    c.commit()
    c.close()

def delete_client(cid: int):
    c = conn()
    c.execute("DELETE FROM clients WHERE id=?", (cid,))
    c.commit()
    c.close()

# ── MESSAGES ─────────────────────────────────

def save_message(client_id: int, text: str, direction='in', language='ru',
                 is_urgent=False, translation=None, tg_msg_id=None) -> int:
    c = conn()
    cur = c.execute(
        "INSERT INTO messages(client_id,tg_msg_id,direction,text,language,is_urgent,translation) VALUES(?,?,?,?,?,?,?)",
        (client_id, tg_msg_id, direction, text, language, int(is_urgent), translation)
    )
    mid = cur.lastrowid
    c.execute("UPDATE clients SET updated_at=? WHERE id=?", (datetime.now().isoformat(), client_id))
    c.commit()
    c.close()
    return mid

def get_history(client_id: int, limit: int = 10) -> list:
    c = conn()
    rows = c.execute(
        "SELECT * FROM messages WHERE client_id=? ORDER BY created_at DESC LIMIT ?",
        (client_id, limit)
    ).fetchall()
    c.close()
    return list(reversed([dict(r) for r in rows]))

def unread_count() -> int:
    c = conn()
    n = c.execute("SELECT COUNT(*) FROM messages WHERE is_read=0 AND direction='in'").fetchone()[0]
    c.close()
    return n

# ── TASKS ────────────────────────────────────

def add_task(client_id: int, title: str, description='', due_date=None) -> int:
    c = conn()
    cur = c.execute(
        "INSERT INTO tasks(client_id,title,description,due_date) VALUES(?,?,?,?)",
        (client_id, title, description, due_date)
    )
    tid = cur.lastrowid
    c.commit()
    c.close()
    return tid

def open_tasks(limit: int = 20) -> list:
    c = conn()
    rows = c.execute(
        """SELECT t.*, cl.name client_name, cl.company client_company
           FROM tasks t LEFT JOIN clients cl ON t.client_id=cl.id
           WHERE t.status='open' ORDER BY t.due_date ASC LIMIT ?""",
        (limit,)
    ).fetchall()
    c.close()
    return [dict(r) for r in rows]

def done_task(tid: int):
    c = conn()
    c.execute("UPDATE tasks SET status='done' WHERE id=?", (tid,))
    c.commit()
    c.close()

# ── STATS ────────────────────────────────────

def stats() -> dict:
    c = conn()
    s = {
        'clients':      c.execute("SELECT COUNT(*) FROM clients").fetchone()[0],
        'active':       c.execute("SELECT COUNT(*) FROM clients WHERE status='active'").fetchone()[0],
        'leads':        c.execute("SELECT COUNT(*) FROM clients WHERE status='lead'").fetchone()[0],
        'messages':     c.execute("SELECT COUNT(*) FROM messages").fetchone()[0],
        'unread':       c.execute("SELECT COUNT(*) FROM messages WHERE is_read=0 AND direction='in'").fetchone()[0],
        'urgent':       c.execute("SELECT COUNT(*) FROM messages WHERE is_urgent=1 AND is_read=0").fetchone()[0],
        'tasks_open':   c.execute("SELECT COUNT(*) FROM tasks WHERE status='open'").fetchone()[0],
        'tasks_done':   c.execute("SELECT COUNT(*) FROM tasks WHERE status='done'").fetchone()[0],
    }
    c.close()
    return s

def create_client_raw(data: dict) -> int:
    c = conn()
    import json as _json
    cur = c.execute(
        "INSERT INTO clients(name,company,phone,email,routes,cargo_types,language,status) VALUES(?,?,?,?,?,?,?,?)",
        (
            data.get('name',''),
            data.get('company',''),
            data.get('phone',''),
            data.get('email',''),
            _json.dumps(data.get('routes',[]), ensure_ascii=False),
            _json.dumps(data.get('cargo_types',[]), ensure_ascii=False),
            data.get('language','ru'),
            data.get('status','lead'),
        )
    )
    cid = cur.lastrowid
    c.commit()
    c.close()
    return cid

def get_messages(limit: int = 20) -> list:
    c = conn()
    rows = c.execute(
        """SELECT m.*, cl.name client_name, cl.company client_company
           FROM messages m LEFT JOIN clients cl ON m.client_id=cl.id
           ORDER BY m.created_at DESC LIMIT ?""", (limit,)
    ).fetchall()
    c.close()
    return [dict(r) for r in rows]
