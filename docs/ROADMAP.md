# gonna — roadmap (proposals, not scheduled)

Deliberately small, high-leverage ideas. Ordered by value-per-effort;
each is independently shippable. Nothing here is implemented yet.

## Cheap wins

1. **Fact delete in the Knowledge tab** — `store.delete_fact` and the
   agent's `delete_fact` tool already exist; a small × on each fact row
   + `DELETE /api/facts/{id}` (auth-gated) completes the loop.
2. **Cross-app question tool** — "which app uses redis?" currently
   needs per-app `get_facts` calls. One `search_all_apps(query)` tool
   over `facts.data_json` makes fleet questions first-class.
3. **Owner/contact meta** — `apps.meta_json` already stores
   `created_by`; add "who owns X" via a `set_meta`/`get_meta` pair so
   the agent can answer ownership questions.
4. **Docker healthcheck** — `HEALTHCHECK CMD curl -f :8200/api/config`
   in the Dockerfile so `compose ps` shows real state.
5. **Upload size/type surfacing** — uploads are capped at 25 MB; show
   the cap + accepted types in the Teach UI near 📎.

## Medium

6. **Richer teach uploads** — .pdf/.docx text extraction (pypdf /
   python-docx) so runbooks drop straight in; today only plain text is
   read.
7. **Auth tokens that survive restart** — `_TOKENS` is in-memory;
   persist hashed tokens in the DB (or switch to signed cookie) so a
   container restart doesn't force re-login.
8. **Roles** — reader vs expert. Ask stays open, Teach needs expert;
   add an admin who can manage users. Builds on the existing
   users table (`role` column + check).
9. **Export/import registry** — `/api/knowledge` already dumps JSON;
   add a download button + an import endpoint for
   backup/migration between deployments.
10. **Audit view** — facts carry `source` + `created_at`; a per-app
    "taught by X on date" line in Knowledge tab builds trust in the
    record.

## Bigger swings

11. **Whisper warmup** — first voice note pays the model-load cost;
    warm it lazily at container start (background thread) or add a
    `/api/warm` called on page load.
12. **Scheduled re-verify** — facts go stale; a `last_verified` stamp
    + the agent flagging "recorded 6 months ago, unverified" keeps
    trust honest as the registry ages.
