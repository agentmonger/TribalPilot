# Copyright (C) 2026 TribalPilot contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""Audio → text via faster-whisper (lazy-loaded, CPU).

Model from TRIBALPILOT_WHISPER — default "base": "tiny" mishears too much
on laptop mics; "base" is ~2× slower but still a couple of seconds
for a short clip.
"""

from __future__ import annotations

import logging
from pathlib import Path

from .. import config

log = logging.getLogger(__name__)

_MODEL = None


def _model():
    global _MODEL
    if _MODEL is None:
        # faster-whisper 1.x calls av.open(metadata_errors="ignore"),
        # a kwarg PyAV ≥15 removed — strip it so any av version works
        import av
        _orig_open = av.open
        def _open_compat(*a, **kw):
            kw.pop("metadata_errors", None)
            return _orig_open(*a, **kw)
        av.open = _open_compat
        from faster_whisper import WhisperModel
        log.info("loading whisper model %r (first audio upload)",
                 config.WHISPER)
        _MODEL = WhisperModel(config.WHISPER,
                              device="cpu", compute_type="int8")
    return _MODEL


def transcribe(path: str | Path) -> str:
    segments, _ = _model().transcribe(
        str(path),
        vad_filter=True,                 # drop silence before decoding —
        condition_on_previous_text=False, # otherwise whisper hallucinates
    )                                     # "You You You…" on quiet audio
    parts = [s.text.strip() for s in segments
             if s.no_speech_prob < 0.6 and s.avg_logprob > -1.0]
    return " ".join(parts).strip()
