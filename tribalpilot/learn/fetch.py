# Copyright (C) 2026 TribalPilot contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""URL → text for the intake agent's fetch_link tool.

Plain HTML pages get tags stripped; .md/.txt/raw pass through;
git URLs shallow-clone and dump README/docs/scripts. Confluence and
Jira links go through the same path — tagged by URL so weighting
can differ later.
"""

from __future__ import annotations

import logging
import re
import subprocess
import tempfile
import urllib.request
from pathlib import Path

from .. import config

log = logging.getLogger(__name__)


def kind_of(url: str) -> str:
    u = url.lower()
    if "confluence" in u or "/wiki/" in u:
        return "confluence"
    if "jira" in u or "browse/" in u:
        return "jira"
    if u.endswith(".git") or "github.com" in u or "gitlab" in u:
        return "repo"
    return "link"


def fetch_text(url: str) -> str:
    # http(s) only — file:// would read local files into the registry
    if not re.match(r"^https?://", url.strip(), re.I):
        return "only http(s) links can be fetched"
    if kind_of(url) == "repo":
        return _fetch_repo(url)
    req = urllib.request.Request(
        url, headers={"User-Agent": "tribalpilot/0.1"})
    with urllib.request.urlopen(req,
                                timeout=config.FETCH_TIMEOUT) as r:
        raw = r.read(config.FETCH_BYTES).decode("utf-8",
                                              errors="replace")
    if re.search(r"\.(md|txt|log|sh|ya?ml|json)(\?|$)", url):
        return raw
    return _strip_html(raw)


def _strip_html(html: str) -> str:
    html = re.sub(r"(?is)<(script|style).*?</\1>", " ", html)
    text = re.sub(r"(?s)<[^>]+>", " ", html)
    return re.sub(r"[ \t]+", " ",
                  re.sub(r"\n\s*\n+", "\n\n", text)).strip()


def _fetch_repo(url: str) -> str:
    with tempfile.TemporaryDirectory() as td:
        try:
            subprocess.run(
                ["git", "clone", "--depth", "1", url, td],
                capture_output=True, timeout=config.CLONE_TIMEOUT,
                check=True)
        except (subprocess.CalledProcessError, FileNotFoundError,
                subprocess.TimeoutExpired) as e:
            log.warning("clone %s failed: %s", url, e)
            return f"clone failed: {e}"
        out = []
        for pat in ("README*", "*.md", "docs/**/*.md",
                    "scripts/**/*", "*.sh"):
            for f in sorted(Path(td).rglob(pat))[:config.REPO_FILES]:
                if (f.is_file()
                        and f.stat().st_size < config.REPO_FILE_BYTES):
                    out.append(
                        f"# file: {f.relative_to(td)}\n"
                        + f.read_text(errors="replace"))
        return "\n\n".join(out) or "repo cloned — no docs found"
