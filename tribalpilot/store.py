# Copyright (C) 2026 TribalPilot contributors
# SPDX-License-Identifier: AGPL-3.0-only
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
        # autocommit: a failed statement can never leave an open
        # write txn pinning the WAL writer lock — that used to happen
        # when a stream generator's Store outlived a rejected write
        # (tool errors are caught, the agent keeps going, the lock
        # stays held for the rest of the run). Multi-statement writes
        # use explicit BEGIN IMMEDIATE/COMMIT where atomicity matters.
        self.db = sqlite3.connect(str(path), check_same_thread=False,
                                  timeout=30,   # busy-wait writers
                                  isolation_level=None)
        self.db.execute("PRAGMA journal_mode=WAL")  # readers never
                                                    # block writers
        self.db.row_factory = sqlite3.Row
        # schema + migrations run once per DB file per process —
        # request-scoped opens stay pure readers so a single held
        # write txn can't stall every endpoint behind the writer lock
        if self._path in Store._schema_ready:
            return
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS apps(
                name        TEXT PRIMARY KEY,
                meta_json   TEXT NOT NULL DEFAULT '{}',
                project     TEXT NOT NULL DEFAULT '',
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
                must_change_pw INTEGER NOT NULL DEFAULT 0,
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
            CREATE TABLE IF NOT EXISTS projects(
                name        TEXT PRIMARY KEY,
                created_by  TEXT NOT NULL,
                created_at  TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS project_members(
                project     TEXT NOT NULL,
                username    TEXT NOT NULL,
                role        TEXT NOT NULL DEFAULT 'admin',
                PRIMARY KEY(project, username));
            CREATE TABLE IF NOT EXISTS app_members(
                app         TEXT NOT NULL,
                username    TEXT NOT NULL,
                role        TEXT NOT NULL,
                PRIMARY KEY(app, username));
        """)
        try:
            self._migrate()
        except Exception:
            self.db.rollback()   # a failed migrate must not leak an
            raise                # open write txn on this connection
        Store._schema_ready.add(self._path)

    # ---- access control -------------------------------------------------
    # three tiers: superadmin (env, admin-on-everything) > project admin
    # (representative, admin on all apps in their project) > app members
    # (admin/editor/viewer). A memberless app is OPEN to any confirmed
    # user — the catch-all 'unattributed' app and pre-ACL databases rely
    # on it, and it gives the superadmin something to claim.
    _RANK = {"viewer": 1, "editor": 2, "admin": 3}
    _schema_ready: set = set()   # DB paths already migrated this
                                 # process — see __init__

    def is_super(self, user: str) -> bool:
        return user in config.SUPERADMINS

    def projects(self) -> list[str]:
        return [r["name"] for r in self.db.execute(
            "SELECT name FROM projects ORDER BY name").fetchall()]

    def add_project(self, name: str, by: str) -> bool:
        try:
            self.db.execute(
                "INSERT INTO projects(name, created_by, created_at)"
                " VALUES(?,?,?)", (name, by, _now()))
            self.db.commit()
            return True
        except sqlite3.IntegrityError:
            self.db.rollback()
            return False

    def project_admins(self, project: str) -> list[str]:
        return [r["username"] for r in self.db.execute(
            "SELECT username FROM project_members WHERE project=?"
            " ORDER BY username", (project,)).fetchall()]

    def set_project_admin(self, project: str, user: str) -> None:
        self.db.execute(
            "INSERT OR REPLACE INTO project_members(project, username,"
            " role) VALUES(?,?,'admin')", (project, user.lower()))
        self.db.commit()

    def remove_project_admin(self, project: str, user: str) -> bool:
        cur = self.db.execute(
            "DELETE FROM project_members WHERE project=? AND username=?",
            (project, user.lower()))
        self.db.commit()
        return cur.rowcount > 0

    def rename_project(self, old: str, new: str) -> bool:
        """Rename a project and move every reference — rep rows and
        apps — in one txn. False when the new name is taken."""
        self.db.execute("BEGIN IMMEDIATE")
        try:
            cur = self.db.execute(
                "UPDATE projects SET name=? WHERE name=?", (new, old))
            self.db.execute(
                "UPDATE project_members SET project=? WHERE project=?",
                (new, old))
            self.db.execute(
                "UPDATE apps SET project=? WHERE project=?",
                (new, old))
            self.db.execute("COMMIT")
            return cur.rowcount > 0
        except sqlite3.IntegrityError:     # new name already taken
            self.db.rollback()
            return False
        except Exception:
            self.db.rollback()
            raise

    def replace_project_admin(self, project: str, user: str) -> None:
        """Set the sole representative — 'change owner' semantics."""
        self.db.execute("BEGIN IMMEDIATE")
        try:
            self.db.execute(
                "DELETE FROM project_members WHERE project=?",
                (project,))
            self.db.execute(
                "INSERT INTO project_members(project, username, role)"
                " VALUES(?,?,'admin')", (project, user.lower()))
            self.db.execute("COMMIT")
        except Exception:
            self.db.rollback()
            raise

    def projects_for_admin(self, user: str) -> list[str]:
        if self.is_super(user):
            return self.projects()
        return [r["project"] for r in self.db.execute(
            "SELECT project FROM project_members WHERE username=?"
            " ORDER BY project", (user,)).fetchall()]

    def app_projects(self) -> dict:
        """{app: project} — one shot for the graph payload."""
        return {r["name"]: r["project"] for r in self.db.execute(
            "SELECT name, project FROM apps")}

    def set_app_project(self, app: str, project: str) -> None:
        self.db.execute(
            "UPDATE apps SET project=? WHERE name=?", (project, app))
        self.db.commit()

    def app_project(self, app: str) -> str:
        r = self.db.execute(
            "SELECT project FROM apps WHERE name=?", (app,)).fetchone()
        return r["project"] if r else ""

    def members(self, app: str) -> list[dict]:
        return [dict(r) for r in self.db.execute(
            "SELECT username, role FROM app_members WHERE app=?"
            " ORDER BY username", (app,)).fetchall()]

    def set_member(self, app: str, user: str, role: str) -> None:
        if role not in self._RANK:
            raise ValueError(f"unknown role {role!r}")
        self.db.execute(
            "INSERT OR REPLACE INTO app_members(app, username, role)"
            " VALUES(?,?,?)", (app, user.lower(), role))
        self.db.commit()

    def remove_member(self, app: str, user: str) -> bool:
        cur = self.db.execute(
            "DELETE FROM app_members WHERE app=? AND username=?",
            (app, user.lower()))
        self.db.commit()
        return cur.rowcount > 0

    def role_of(self, user: str, app: str) -> str | None:
        """Highest effective role, or None when no allocation exists."""
        if self.is_super(user):
            return "admin"
        r = self.db.execute(
            "SELECT role FROM app_members WHERE app=? AND username=?",
            (app, user)).fetchone()
        if r:
            return r["role"]
        proj = self.app_project(app)
        if proj and user in set(self.project_admins(proj)):
            return "admin"
        return None

    def can(self, user: str, app: str, min_role: str) -> bool:
        role = self.role_of(user, app)
        if role is not None:
            return self._RANK[role] >= self._RANK[min_role]
        # no row for this user — memberless (open) apps let any
        # confirmed user view/edit; allocated apps stay closed
        open_app = not self.db.execute(
            "SELECT 1 FROM app_members WHERE app=? LIMIT 1",
            (app,)).fetchone()
        return open_app and min_role in ("viewer", "editor")

    def apps_for(self, user: str) -> dict:
        """{app: effective_role} — the allocation filter for the UI."""
        out = {}
        for r in self.db.execute(
                "SELECT app, role FROM app_members WHERE username=?",
                (user,)).fetchall():
            out[r["app"]] = r["role"]
        for p in self.projects_for_admin(user):
            if self.is_super(user):
                # super sees every app as admin
                for a in self.apps():
                    out[a] = "admin"
                break
            for r in self.db.execute(
                    "SELECT name FROM apps WHERE project=?",
                    (p,)).fetchall():
                out.setdefault(r["name"], "admin")
        return out

    def is_member(self, user: str, app: str) -> bool:
        return self.role_of(user, app) is not None

    def open_apps(self) -> list[str]:
        """Apps with zero allocated members — open to confirmed
        users (the 'unattributed' bucket, pre-ACL leftovers)."""
        return [r["name"] for r in self.db.execute(
            "SELECT name FROM apps WHERE name NOT IN"
            " (SELECT DISTINCT app FROM app_members)"
            " ORDER BY name").fetchall()]

    def all_users(self) -> list[str]:
        return [r["username"] for r in self.db.execute(
            "SELECT username FROM users WHERE confirmed=1"
            " ORDER BY username").fetchall()]

    def fact_app(self, fact_id: int) -> str | None:
        r = self.db.execute(
            "SELECT app FROM facts WHERE id=?", (fact_id,)).fetchone()
        return r["app"] if r else None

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
        if "must_change_pw" not in cols:
            self.db.execute(
                "ALTER TABLE users ADD COLUMN must_change_pw"
                " INTEGER NOT NULL DEFAULT 0")
            self.db.commit()
        # categories are matched case-sensitively in queries — older
        # rows may carry "Commands" vs "commands"; fold them together.
        # The WHERE keeps clean DBs from taking a write txn per open —
        # only genuinely mixed-case rows are rewritten
        self.db.execute(
            "UPDATE facts SET category = lower(category)"
            " WHERE category <> lower(category)")
        acols = {r[1] for r in self.db.execute(
            "PRAGMA table_info(apps)")}
        if "project" not in acols:
            self.db.execute(
                "ALTER TABLE apps ADD COLUMN project"
                " TEXT NOT NULL DEFAULT ''")
        # first run under ACL: existing apps become 'core' owned by the
        # first configured superadmin — without one they stay memberless
        # (= open to confirmed users) until claimed
        n_members = self.db.execute(
            "SELECT COUNT(*) c FROM app_members").fetchone()["c"]
        if not n_members and config.SUPERADMINS:
            owner = sorted(config.SUPERADMINS)[0]
            self.db.execute(
                "INSERT OR IGNORE INTO projects(name, created_by,"
                " created_at) VALUES('core',?,?)", (owner, _now()))
            for r in self.db.execute(
                    "SELECT name FROM apps").fetchall():
                if r["name"] == "unattributed":
                    continue        # shared catch-all — stays open
                self.db.execute(
                    "UPDATE apps SET project='core' WHERE name=?",
                    (r["name"],))
                self.db.execute(
                    "INSERT OR IGNORE INTO app_members(app, username,"
                    " role) VALUES(?,?,'admin')", (r["name"], owner))
        # the catch-all bucket always exists and stays memberless
        # (open) so the offline floor / detection misses can land
        self.add_app("unattributed", {"system": True})
        self.db.commit()
        self._bootstrap_superadmins()

    def _bootstrap_superadmins(self):
        """No public signup → configured superadmins get a real account
        here, forced to change the default password at first login."""
        for email in sorted(config.SUPERADMINS):
            self.create_user(email, config.DEFAULT_PASSWORD,
                             must_change_pw=True)

    # ---- apps ----
    def add_app(self, name: str, meta: dict | None = None,
                project: str = "") -> None:
        if not name:
            return
        self.db.execute(
            "INSERT OR IGNORE INTO apps(name, meta_json, project,"
            " created_at) VALUES(?,?,?,?)",
            (name, json.dumps(meta or {}), project, _now()))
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
                    confirm_token: str | None = None,
                    must_change_pw: bool = False) -> bool:
        """confirm_token set → account starts unconfirmed until the
        emailed link is hit (legacy path — signup is gone).
        must_change_pw → first login forces a password change."""
        salt = os.urandom(16).hex()
        iters = config.PBKDF2_ITERS
        h = hashlib.pbkdf2_hmac("sha256", password.encode(),
                                salt.encode(), iters).hex()
        # iters lives in the hash so the work factor stays tunable —
        # old 2-part hashes are read back as the original 60k
        try:
            self.db.execute(
                "INSERT INTO users(username, pass_hash, confirmed,"
                " confirm_token, must_change_pw, created_at)"
                " VALUES(?,?,?,?,?,?)",
                (username.lower(), f"{iters}${salt}${h}",
                 0 if confirm_token else 1, confirm_token,
                 1 if must_change_pw else 0, _now()))
            self.db.commit()
            return True
        except sqlite3.IntegrityError:
            self.db.rollback()
            return False

    _EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")

    def provision_user(self, username: str) -> bool:
        """Admin-added account: confirmed immediately, starts on the
        default password with a forced change at first login.
        Returns False on a bad or already-registered email."""
        if not self._EMAIL.match(username):
            return False
        return self.create_user(username, config.DEFAULT_PASSWORD,
                                must_change_pw=True)

    def needs_pw_change(self, username: str) -> bool:
        r = self.db.execute(
            "SELECT must_change_pw FROM users WHERE username=?",
            (username.lower(),)).fetchone()
        return bool(r and r["must_change_pw"])

    def set_password(self, username: str, password: str) -> bool:
        """Rehash + clear the forced-change flag + confirm — a user
        who reset or changed their password is fully live."""
        salt = os.urandom(16).hex()
        iters = config.PBKDF2_ITERS
        h = hashlib.pbkdf2_hmac("sha256", password.encode(),
                                salt.encode(), iters).hex()
        cur = self.db.execute(
            "UPDATE users SET pass_hash=?, must_change_pw=0,"
            " confirmed=1, confirm_token=NULL WHERE username=?",
            (f"{iters}${salt}${h}", username.lower()))
        self.db.commit()
        return cur.rowcount > 0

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
        staged proposal targeting it (as ctx or as mentioned app).
        One txn — a half-deleted app is worse than a failed delete."""
        self.db.execute("BEGIN IMMEDIATE")
        try:
            facts = self.db.execute(
                "DELETE FROM facts WHERE app=?", (name,)).rowcount
            staged = self.db.execute(
                "DELETE FROM staged WHERE ctx=? OR app=?",
                (name, name)).rowcount
            self.db.execute(
                "DELETE FROM app_members WHERE app=?", (name,))
            apps = self.db.execute(
                "DELETE FROM apps WHERE name=?", (name,)).rowcount
            self.db.execute("COMMIT")
            return {"deleted": bool(apps), "facts": facts,
                    "staged": staged}
        except Exception:
            self.db.rollback()
            raise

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
