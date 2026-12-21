"""Store — the app's memory. JSON facts, agent-shaped.

apps(name, meta_json)              one row per app the expert taught
facts(app, category, data_json)    free-form knowledge — the intake
                                   agent chooses categories; the
                                   answer agent reads them back.
Code only stores and retrieves — it never interprets.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import sqlite3
import time
from pathlib import Path

from . import config


_LINKS_CACHE: dict = {}            # single-entry cache — see links()

class Store:
    def __init__(self, path: str | Path):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._path = str(path)
        self._ver = 0        # bumped on writes that keep row counts —
                             # updates change edges without a count bump
        self.db = sqlite3.connect(str(path), check_same_thread=False,
                                  timeout=30)   # busy-wait writers
        self.db.execute("PRAGMA journal_mode=WAL")  # readers never
                                                    # block writers
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS apps(
                name        TEXT PRIMARY KEY,
                meta_json   TEXT NOT NULL DEFAULT '{}',
                created_at  TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS facts(
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                app         TEXT NOT NULL,
                category    TEXT NOT NULL,
                data_json   TEXT NOT NULL,
                source      TEXT NOT NULL,
                created_at  TEXT NOT NULL);
            CREATE INDEX IF NOT EXISTS idx_facts_app
                ON facts(app, category);
            CREATE TABLE IF NOT EXISTS users(
                username    TEXT PRIMARY KEY,
                pass_hash   TEXT NOT NULL,
                confirmed   INTEGER NOT NULL DEFAULT 1,
                confirm_token TEXT,
                created_at  TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS staged(
                sid         TEXT NOT NULL,
                username    TEXT NOT NULL,
                ctx         TEXT NOT NULL,
                app         TEXT NOT NULL,
                category    TEXT NOT NULL,
                data_json   TEXT NOT NULL,
                source      TEXT NOT NULL,
                created_at  TEXT NOT NULL,
                PRIMARY KEY(username, ctx, sid));
        """)
        self._migrate()

    def _migrate(self):
        """Add columns older databases are missing."""
        cols = {r[1] for r in self.db.execute(
            "PRAGMA table_info(users)")}
        if "confirmed" not in cols:
            # existing users predate confirmation — keep them able
            # to log in
            self.db.execute(
                "ALTER TABLE users ADD COLUMN confirmed"
                " INTEGER NOT NULL DEFAULT 1")
            self.db.execute(
                "ALTER TABLE users ADD COLUMN confirm_token TEXT")
            self.db.commit()
        # categories are matched case-sensitively in queries — older
        # rows may carry "Commands" vs "commands"; fold them together.
        # The WHERE keeps clean DBs from taking a write txn per open —
        # only genuinely mixed-case rows are rewritten
        self.db.execute(
            "UPDATE facts SET category = lower(category)"
            " WHERE category <> lower(category)")
        self.db.commit()

    # ---- apps ----
    def add_app(self, name: str, meta: dict | None = None) -> None:
        if not name:
            return
        self.db.execute(
            "INSERT OR IGNORE INTO apps(name, meta_json, created_at)"
            " VALUES(?,?,?)",
            (name, json.dumps(meta or {}), _now()))
        self.db.commit()

    def apps(self) -> list[str]:
        rows = self.db.execute(
            "SELECT name FROM apps ORDER BY name").fetchall()
        return [r["name"] for r in rows]

    def app_meta(self, name: str) -> dict | None:
        r = self.db.execute(
            "SELECT meta_json FROM apps WHERE name=?", (name,)).fetchone()
        return json.loads(r["meta_json"]) if r else None

    # ---- facts ----
    def save_fact(self, app: str, category: str,
                  data: dict, source: str) -> int:
        self.add_app(app)
        cur = self.db.execute(
            "INSERT INTO facts(app, category, data_json, source,"
            " created_at) VALUES(?,?,?,?,?)",
            (app, category.strip().lower(), json.dumps(data),
             source, _now()))
        self.db.commit()
        return cur.lastrowid

    def facts(self, app: str,
              category: str | None = None) -> list[dict]:
        sql = ("SELECT id, app, category, data_json, source,"
               " created_at FROM facts WHERE app=?")
        args: list = [app]
        if category:
            sql += " AND category=?"
            args.append(category)
        sql += " ORDER BY id"
        return [self._row(r) for r in
                self.db.execute(sql, args).fetchall()]

    def categories(self, app: str) -> list[str]:
        rows = self.db.execute(
            "SELECT DISTINCT category FROM facts WHERE app=?"
            " ORDER BY category", (app,)).fetchall()
        return [r["category"] for r in rows]

    def knowledge(self, app: str | None = None) -> dict:
        """{app: {category: [data]}} in one grouped query — the
        Knowledge tab / endpoint instead of per-category roundtrips."""
        sql = "SELECT app, category, data_json FROM facts"
        args: list = []
        if app:
            sql += " WHERE app=?"
            args.append(app)
        sql += " ORDER BY app, category, id"
        out: dict = {}
        for r in self.db.execute(sql, args):
            out.setdefault(r["app"], {}).setdefault(
                r["category"], []).append(json.loads(r["data_json"]))
        return out

    def search(self, app: str, query: str) -> list[dict]:
        """Naive substring search — the agent does the reasoning."""
        like = f"%{query.lower()}%"
        rows = self.db.execute(
            "SELECT id, app, category, data_json, source, created_at"
            " FROM facts WHERE app=? AND"
            " (lower(category) LIKE ? OR lower(data_json) LIKE ?)",
            (app, like, like)).fetchall()
        return [self._row(r) for r in rows]

    def links(self) -> dict[str, list[str]]:
        """Recorded relationships: app A's facts naming app B.
        A mention is the only honest edge we can draw — the expert
        said the name, we didn't infer it.
        O(apps²) regex work — cached per process, invalidated by any
        change to fact/app counts."""
        ver = self.db.execute(
            "SELECT COUNT(*), COALESCE(MAX(id),0) FROM facts"
        ).fetchone()
        apps = self.apps()
        key = (self._path, ver[0], ver[1], len(apps), self._ver)
        if _LINKS_CACHE.get("key") == key:
            return _LINKS_CACHE["links"]
        out = {a: [] for a in apps}
        blobs = {a: " ".join(
            r[0] for r in self.db.execute(
                "SELECT data_json FROM facts WHERE app=?",
                (a,)).fetchall()).lower() for a in apps}
        pats = {b: re.compile(rf"(?<![a-z0-9]){re.escape(b)}"
                              rf"(?![a-z0-9])") for b in apps}
        for a in apps:
            for b in apps:
                if b != a and pats[b].search(blobs[a]):
                    out[a].append(b)
        _LINKS_CACHE.clear()
        _LINKS_CACHE.update(key=key, links=out)
        return out

    # tokens written in facts that look like identifiers — hosts,
    # DBs, endpoints, ports (contain a digit or ._-:/ ) — minus json
    # keys and app names; sharing one means shared infrastructure
    _STOP_TOKENS = {"text", "items", "name", "command", "why",
                    "hosts", "data_json", "true", "false", "none",
                    "null"}

    def _ident_tokens(self, app: str, names: set[str]) -> set[str]:
        blob = " ".join(r[0] for r in self.db.execute(
            "SELECT data_json FROM facts WHERE app=?", (app,)))
        out = set()
        for t in re.split(r"[^A-Za-z0-9_.:/-]+", blob):
            t = t.strip("_.:/-").lower()
            if (len(t) >= 4 and re.search(r"[0-9_.:/-]", t)
                    and t not in names and t not in self._STOP_TOKENS):
                out.add(t)
        return out

    def connections(self, name: str) -> dict:
        """Relationship material for the agent: recorded mentions,
        identifiers shared with other apps (same host/DB/endpoint →
        shared infra), and indirect paths through a third app.
        Detection is mechanical — the agent does the interpreting."""
        apps, links = self.apps(), self.links()
        names = {a.lower() for a in apps}
        out = {"mentions": links.get(name, []),
               "mentioned_by": [a for a in apps
                                if a != name
                                and name in links.get(a, [])],
               "shared": {}, "paths": []}
        if name not in apps:
            return out
        mine = self._ident_tokens(name, names)
        for other in apps:
            if other == name:
                continue
            for t in sorted(mine & self._ident_tokens(other, names)):
                out["shared"].setdefault(t, []).append(other)
        seen = set()
        for mid in out["mentions"]:          # name → mid → dst
            for dst in links.get(mid, []):
                if dst != name and dst not in seen:
                    out["paths"].append([name, mid, dst])
                    seen.add(dst)
        return out

    # ---- users ----
    def create_user(self, username: str, password: str,
                    confirm_token: str | None = None) -> bool:
        """confirm_token set → account starts unconfirmed until the
        emailed link is hit. None → confirmed immediately
        (tests / seeded accounts)."""
        salt = os.urandom(16).hex()
        iters = config.PBKDF2_ITERS
        h = hashlib.pbkdf2_hmac("sha256", password.encode(),
                                salt.encode(), iters).hex()
        # iters lives in the hash so the work factor stays tunable —
        # old 2-part hashes are read back as the original 60k
        try:
            self.db.execute(
                "INSERT INTO users(username, pass_hash, confirmed,"
                " confirm_token, created_at) VALUES(?,?,?,?,?)",
                (username.lower(), f"{iters}${salt}${h}",
                 0 if confirm_token else 1, confirm_token, _now()))
            self.db.commit()
            return True
        except sqlite3.IntegrityError:
            return False

    def check_user(self, username: str, password: str) -> str:
        """Returns "ok" | "unconfirmed" | "bad"."""
        r = self.db.execute(
            "SELECT pass_hash, confirmed FROM users WHERE username=?",
            (username.lower(),)).fetchone()
        if not r:
            return "bad"
        parts = r["pass_hash"].split("$")
        try:                                      # a malformed row is
            if len(parts) == 3:                   # a bad login, not a
                iters, salt, h = (int(parts[0]),  # 500
                                  parts[1], parts[2])
            elif len(parts) == 2:                 # legacy salt$hash
                iters, (salt, h) = 60000, parts
            else:
                return "bad"
        except ValueError:
            return "bad"
        ok = hmac.compare_digest(hashlib.pbkdf2_hmac(
            "sha256", password.encode(), salt.encode(),
            iters).hex(), h)
        if not ok:
            return "bad"
        return "ok" if r["confirmed"] else "unconfirmed"

    def confirm_user(self, token: str) -> str | None:
        """Email-link hit → mark confirmed. Returns the username."""
        if not token:
            return None
        r = self.db.execute(
            "SELECT username FROM users WHERE confirm_token=?",
            (token,)).fetchone()
        if not r:
            return None
        self.db.execute(
            "UPDATE users SET confirmed=1, confirm_token=NULL"
            " WHERE username=?", (r["username"],))
        self.db.commit()
        return r["username"]

    # ---- staged facts (expert's pending review buffer, survives
    # restarts; keyed by user + app-context, not session) ----
    def stage_put(self, user: str, ctx: str, item: dict) -> None:
        self.db.execute(
            "INSERT OR REPLACE INTO staged"
            "(sid, username, ctx, app, category, data_json, source,"
            " created_at) VALUES(?,?,?,?,?,?,?,?)",
            (item["sid"], user, ctx, item["app"], item["category"],
             json.dumps(item["data"]), item["source"], _now()))
        self.db.commit()

    def stage_list(self, user: str, ctx: str) -> list[dict]:
        return [{"sid": r["sid"], "app": r["app"],
                 "category": r["category"],
                 "data": json.loads(r["data_json"]),
                 "source": r["source"]}
                for r in self.db.execute(
                    "SELECT * FROM staged WHERE username=? AND ctx=?"
                    " ORDER BY created_at, sid",
                    (user, ctx)).fetchall()]

    def stage_delete(self, user: str, ctx: str, sid: str) -> bool:
        cur = self.db.execute(
            "DELETE FROM staged WHERE username=? AND ctx=? AND sid=?",
            (user, ctx, sid))
        self.db.commit()
        return cur.rowcount > 0

    def stage_clear(self, user: str, ctx: str) -> int:
        cur = self.db.execute(
            "DELETE FROM staged WHERE username=? AND ctx=?",
            (user, ctx))
        self.db.commit()
        return cur.rowcount

    def stage_pending(self, user: str) -> list[dict]:
        """Contexts with unapplied facts — the resume prompt."""
        return [{"ctx": r["ctx"], "count": r["n"]}
                for r in self.db.execute(
                    "SELECT ctx, COUNT(*) AS n FROM staged"
                    " WHERE username=? GROUP BY ctx",
                    (user,)).fetchall()]

    def delete_app(self, name: str) -> dict:
        """Wipe an app everywhere: its row, all its facts, and every
        staged proposal targeting it (as ctx or as mentioned app)."""
        facts = self.db.execute(
            "DELETE FROM facts WHERE app=?", (name,)).rowcount
        staged = self.db.execute(
            "DELETE FROM staged WHERE ctx=? OR app=?",
            (name, name)).rowcount
        apps = self.db.execute(
            "DELETE FROM apps WHERE name=?", (name,)).rowcount
        self.db.commit()
        return {"deleted": bool(apps), "facts": facts,
                "staged": staged}

    def delete_fact(self, fact_id: int) -> bool:
        cur = self.db.execute("DELETE FROM facts WHERE id=?",
                              (fact_id,))
        self.db.commit()
        return cur.rowcount > 0

    def update_fact(self, fact_id: int, category: str,
                    data: dict) -> bool:
        cur = self.db.execute(
            "UPDATE facts SET category=?, data_json=? WHERE id=?",
            ((category or "notes").strip().lower(), json.dumps(data),
             fact_id))
        self.db.commit()
        self._ver += 1    # counts are unchanged — links() needs this
        return cur.rowcount > 0

    @staticmethod
    def _row(r: sqlite3.Row) -> dict:
        return {"id": r["id"], "app": r["app"],
                "category": r["category"],
                "data": json.loads(r["data_json"]),
                "source": r["source"],
                "created_at": r["created_at"]}


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S")
