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


def compute_pads(tracks, end, ff, gap=0.35, lead=0.12):
    """Narrations must not overlap: where a track would overrun into
    the next caption, insert a freeze-frame pad just before that
    caption instead of speeding the voice. Returns updated track
    times (shifted by earlier pads) + [(t, secs)] pad points."""
    pads = []
    shift = 0.0
    out = []
    for i, (t, w) in enumerate(tracks):
        d = duration_of(ff, w)
        t += shift
        nxt = (tracks[i + 1][0] + shift) if i + 1 < len(tracks) else end
        over = t + d + gap - nxt
        if over > 0:
            pads.append((min(nxt - lead, t + d - 0.05), over))
            shift += over
        out.append((t, w))
    return out, pads


CARD_BG = "0x0f1419"
FONT_B = "C\\:/Windows/Fonts/segoeuib.ttf"
FONT_R = "C\\:/Windows/Fonts/segoeui.ttf"


def _text(ff_chain_text):
    return ff_chain_text.replace("'", "")


def make_card(ff, logo, lines, dur, dst):
    """1280x720 brand card: centered logo + stacked drawtext lines,
    gentle fade in/out. lines = [(text, size, color, y)]"""
    txt = ",".join(
        f"drawtext=fontfile='{FONT_B if s >= 40 else FONT_R}':"
        f"text='{_text(t)}':fontcolor={c}:fontsize={s}:"
        f"x=(w-text_w)/2:y={y}"
        for t, s, c, y in lines)
    subprocess.run(
        [ff, "-y", "-f", "lavfi",
         "-i", f"color=c={CARD_BG}:s=1280x720:d={dur}:r=30",
         "-i", str(logo),
         "-filter_complex",
         f"[1:v]scale=150:-1[logo];"
         f"[0:v][logo]overlay=(W-w)/2:210[l];[l]{txt},"
         f"fade=t=in:st=0:d=0.4,fade=t=out:st={dur - 0.5}:d=0.5[v]",
         "-map", "[v]", "-c:v", "libx264", "-pix_fmt", "yuv420p",
         str(dst)], check=True, capture_output=True)


def concat3(ff, a, b, c, dst):
    subprocess.run(
        [ff, "-y", "-i", str(a), "-i", str(b), "-i", str(c),
         "-filter_complex",
         "[0:v][1:v][2:v]concat=n=3:v=1:a=0[v]",
         "-map", "[v]", "-c:v", "libx264", "-pix_fmt", "yuv420p",
         str(dst)], check=True, capture_output=True)


def build_padded(ff, src, end, pads, dst):
    """Clone-hold the frame before each pad point — split into
    segments at the freeze times, tpad-clone the tail of each
    segment that precedes a pad, concat back."""
    bounds = [0.0] + [f for f, _ in pads] + [end]
    pad_at = {f: p for f, p in pads}
    n = len(bounds) - 1
    parts = [f"[0:v]split={n}" + "".join(f"[s{i}]" for i in range(n))]
    for i in range(n):
        a, b = bounds[i], bounds[i + 1]
        seg = (f"[s{i}]select='between(t,{a:.4f},{b:.4f})',"
               f"setpts=N/FRAME_RATE/TB")
        if b in pad_at:
            # stop_duration is seconds (stop= is a frame count!)
            seg += (f",tpad=stop_mode=clone:"
                    f"stop_duration={pad_at[b]:.3f}")
        parts.append(seg + f"[v{i}]")
    parts.append("".join(f"[v{i}]" for i in range(n))
                 + f"concat=n={n}:v=1:a=0[v]")
    subprocess.run([ff, "-y", "-i", str(src), "-filter_complex",
                    ";".join(parts), "-map", "[v]", "-c:v", "libx264",
                    "-pix_fmt", "yuv420p", str(dst)],
                   check=True, capture_output=True)


def fit_filters(tracks, end, ff):
    """Per-track adelay placement. Padding should have already made
    room for every track — the atempo/atrim path below is only a
    safety net for a pathological wav."""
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
    trim_dur = duration_of(ff, trimmed)
    tracks, pads = compute_pads(tracks, trim_dur, ff)
    if pads:
        padded = take / "padded.mp4"
        build_padded(ff, trimmed, trim_dur, pads, padded)
        trimmed = padded
        trim_dur += sum(p for _, p in pads)

    # ---- title + outro cards ----
    TITLE_DUR = 3.4
    # outro narrated first so the card is sized to fit it — a fixed
    # duration was what crammed the closing line into a 1s window
    extra = narrate([
        (0, "It runs on the LLM you already trust — your own Ollama "
            "box, an OpenAI-compatible gateway, or Claude."),
        (0, "One command — docker compose up — and your team's "
            "tribal knowledge stops walking out the door."),
    ], take / "wav_outro")
    OUTRO_DUR = max(6.5, 1.0
                    + sum(duration_of(ff, w) for _, w in extra) + 1.0)
    logo = Path("site/logo-tribalpilot.png")
    title = take / "title.mp4"
    outro = take / "outro.mp4"
    make_card(ff, logo, [
        ("TribalPilot", 64, "0x4ea1ff", 395),
        ("your tribal knowledge — captured, verified, queryable",
         26, "0x7d8aa0", 470),
    ], TITLE_DUR, title)
    make_card(ff, logo, [
        ("TribalPilot", 44, "0x4ea1ff", 395),
        ("github.com/agentmonger/TribalPilot", 30, "0xdbe4ee", 458),
        ("AGPL-3.0  ·  local-first  ·  any LLM — Ollama, OpenAI, Claude",
         24, "0x7d8aa0", 505),
        ("one command — and the knowledge stops walking out the door",
         22, "0x7d8aa0", 545),
    ], OUTRO_DUR, outro)
    video = take / "video.mp4"
    concat3(ff, title, trimmed, outro, video)

    # shift narrations into final time; outro gets its own beats
    tracks = [(t + TITLE_DUR, w) for t, w in tracks]
    t = TITLE_DUR + trim_dur + 1.0
    for _, w in extra:
        tracks.append((t, w))
        t += duration_of(ff, w) + 0.6
    trim_dur = TITLE_DUR + trim_dur + OUTRO_DUR
    trimmed = video

    cmd = [ff, "-y", "-i", str(trimmed)]
    for _, w in tracks:
        cmd += ["-i", str(w)]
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
