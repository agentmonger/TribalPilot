"""Audio → text via faster-whisper (lazy-loaded, CPU).

Model from GONNA_WHISPER — default "base": "tiny" mishears too much
on laptop mics; "base" is ~2× slower but still a couple of seconds
for a short clip.
"""

from __future__ import annotations

import os
from pathlib import Path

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
        _MODEL = WhisperModel(os.getenv("GONNA_WHISPER", "base"),
                              device="cpu", compute_type="int8")
    return _MODEL


def transcribe(path: str | Path) -> str:
    segments, _ = _model().transcribe(str(path))
    return " ".join(s.text.strip() for s in segments).strip()
