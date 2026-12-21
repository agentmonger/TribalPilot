# Copyright (C) 2026 TribalPilot contributors
# SPDX-License-Identifier: AGPL-3.0-only
"""Post-process a demo take → docs/demo.mp4 with narration.

    python scripts/finish_demo.py [take_dir] [out.mp4]

Defaults: demo-take/, newest .webm inside it, docs/demo.mp4 out.

Steps:
  1. Trim the dead-time spans record_demo.py logged in cuts.json
     (LLM waits viewers shouldn't sit through) via ffmpeg select.
  2. Shift caption timestamps by the removed spans.
  3. Synthesize each caption with Windows SAPI TTS → per-beat wav.
  4. Lay the wavs at their (shifted) timestamps, mux → mp4.

ffmpeg comes from imageio-ffmpeg when not on PATH.
"""
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path


def ffmpeg_exe():
    on_path = shutil.which("ffmpeg")
    if on_path:
        return on_path
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except ImportError:
        sys.exit("no ffmpeg — pip install imageio-ffmpeg")


def duration_of(ff, src):
    out = subprocess.run([ff, "-i", str(src)], capture_output=True,
                         text=True).stderr
    m = re.search(r"Duration: (\d+):(\d+):([\d.]+)", out)
    if not m:
        sys.exit(f"can't read duration from {src}")
    return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))


def shifted(t, cuts):
    """Take-time → post-trim time: subtract cut spans before t."""
    return t - sum(min(t, e) - s for s, e in cuts if s < t)


VOICE = os.environ.get("TRIBALPILOT_VOICE", "en-US-AndrewNeural")


def _edge_narrate(caps, wav_dir):
    """Microsoft neural voices via edge-tts — far more natural than
    SAPI. One mp3 per caption."""
    import asyncio
    import edge_tts

    async def go():
        for i, (_, text) in enumerate(caps):
            await edge_tts.Communicate(text, VOICE).save(
                str(wav_dir / f"n{i}.mp3"))
    asyncio.run(go())
    return [(c[0], wav_dir / f"n{i}.mp3")
            for i, c in enumerate(caps)]


def _sapi_narrate(caps, wav_dir):
    """Offline fallback — one PowerShell SAPI pass → wav per caption."""
    jobs = wav_dir / "jobs.json"
    jobs.write_text(json.dumps(
        [{"i": i, "text": c[1]} for i, c in enumerate(caps)]))
    ps = wav_dir / "narrate.ps1"
    ps.write_text(
        "Add-Type -AssemblyName System.Speech\n"
        "$jobs = Get-Content -Raw '" + str(jobs).replace("/", "\\")
        + "' | ConvertFrom-Json\n"
        "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer\n"
        "$s.Rate = 0\n"
        "foreach ($j in $jobs) {\n"
        "  $s.SetOutputToWaveFile('" + str(wav_dir).replace("/", "\\")
        + "\\n' + $j.i + '.wav')\n"
        "  $s.Speak($j.text)\n"
        "}\n"
        "$s.Dispose()\n")
    subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
         "-File", str(ps)], check=True)
    return [(c[0], wav_dir / f"n{i}.wav") for i, c in enumerate(caps)]


def narrate(caps, wav_dir):
    wav_dir.mkdir(exist_ok=True)
    try:
        return _edge_narrate(caps, wav_dir)
    except Exception as e:                          # noqa: BLE001
        print(f"edge-tts failed ({e}) — falling back to SAPI")
        return _sapi_narrate(caps, wav_dir)


def fit_filters(tracks, end, ff):
    """Per-track filter strings that keep narrations inside their
    window [t, next_caption_t). A caption whose audio would overrun
    into the next one is sped up (<=1.35x) then hard-trimmed with a
    tail fade — amix alone happily overlaps them."""
    frags = []
    for i, (t, w) in enumerate(tracks):
        nxt = tracks[i + 1][0] if i + 1 < len(tracks) else end
        window = max(0.6, nxt - t - 0.15)
        d = duration_of(ff, w)
        chain = []
        if d > window:
            f = min(d / window, 1.35)
            chain.append(f"atempo={f:.3f}")
            d /= f
        if d > window:
            chain.append(
                f"atrim=0:{window:.3f},"
                f"afade=t=out:st={window - 0.25:.3f}:d=0.25")
        ms = int(t * 1000)
        chain.append(f"adelay={ms}|{ms}")
        frags.append(f"[{i + 1}:a]" + ",".join(chain) + f"[a{i}]")
    return ";".join(frags)


def main():
    take = Path(sys.argv[1] if len(sys.argv) > 1 else "demo-take")
    out = Path(sys.argv[2] if len(sys.argv) > 2
               else "docs/demo.mp4")
    out.parent.mkdir(exist_ok=True)
    src = max(take.glob("*.webm"), key=lambda p: p.stat().st_mtime)
    cuts = json.loads((take / "cuts.json").read_text()
                      ) if (take / "cuts.json").exists() else []
    caps = json.loads((take / "captions.json").read_text()
                      ) if (take / "captions.json").exists() else []
    ff = ffmpeg_exe()
    dur = duration_of(ff, src)

    # ---- 1. trim dead spans ----
    keep = []                       # [start, end] spans to keep
    t = 0.0
    for s, e in cuts:
        if s > t:
            keep.append((t, s))
        t = e
    keep.append((t, dur))
    if len(keep) == 1:
        trimmed = src
    else:
        sel = "+".join(f"between(t,{s},{e})" for s, e in keep)
        trimmed = take / "trimmed.mp4"
        subprocess.run(
            [ff, "-y", "-i", str(src),
             "-vf", f"select='{sel}',setpts=N/FRAME_RATE/TB",
             "-an", "-c:v", "libx264", "-pix_fmt", "yuv420p",
             str(trimmed)], check=True, capture_output=True)

    # ---- 2+3. narration, shifted to trimmed time ----
    caps = [[shifted(c[0], cuts), c[1]] for c in caps]
    tracks = narrate(caps, take / "wav") if caps else []

    # ---- 4. mux ----
    if not tracks:
        subprocess.run([ff, "-y", "-i", str(trimmed), "-c", "copy",
                        str(out)], check=True)
        print(out)
        return
    cmd = [ff, "-y", "-i", str(trimmed)]
    for _, w in tracks:
        cmd += ["-i", str(w)]
    trim_dur = duration_of(ff, trimmed)
    fc = fit_filters(tracks, trim_dur, ff)
    # aresample+atrim: amix can emit a NOPTS tail packet that the mp4
    # muxer rejects ("non monotonically increasing dts"); normalize
    # and bound the mix to the video length
    fc += (";" + "".join(f"[a{i}]" for i in range(len(tracks)))
           + f"amix=inputs={len(tracks)}:normalize=0"
           + f",aresample=async=1:first_pts=0,atrim=0:{trim_dur:.3f}[a]")
    cmd += ["-filter_complex", fc, "-map", "0:v", "-map", "[a]",
            "-c:v", "libx264", "-pix_fmt", "yuv420p",
            "-c:a", "aac", str(out)]
    subprocess.run(cmd, check=True, capture_output=True)
    print(out)


if __name__ == "__main__":
    main()
