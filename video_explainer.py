import asyncio
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import edge_tts
import imageio_ffmpeg
from PIL import Image, ImageDraw, ImageFont
import config
from config import lite_llm, flash_llm, get_text_content

VOICE = "en-US-AndrewNeural"
W, H, FPS = 1280, 720, 30
EXPLAINER_REPO = Path("vendor") / "explainer-video"


def _fmt_srt_ts(seconds: float) -> str:
    ms = int(round(max(0.0, seconds) * 1000))
    hrs, rem = divmod(ms, 3_600_000)
    mins, rem = divmod(rem, 60_000)
    secs, millis = divmod(rem, 1000)
    return f"{hrs:02d}:{mins:02d}:{secs:02d},{millis:03d}"


def _transcribe_whisper_words(audio_path: Path, srt_out: Path, vocab_hint: str = "") -> list[dict]:
    """Extracts exact word-level timestamps via local faster-whisper and writes a clean SRT track."""
    try:
        from faster_whisper import WhisperModel
    except ImportError:
        print("⚠️ [Reels] faster-whisper not installed (run: pip install faster-whisper); using estimated timings.", flush=True)
        return []

    model = WhisperModel("base.en", device="cpu", compute_type="int8")
    segments, _ = model.transcribe(
        str(audio_path),
        word_timestamps=True,
        initial_prompt=vocab_hint[:220] if vocab_hint else None,
    )
    words: list[dict] = []
    for seg in segments:
        for w in getattr(seg, "words", []) or []:
            tok = w.word.strip()
            if tok:
                words.append({"word": tok, "start": round(float(w.start), 2), "end": round(float(w.end), 2)})

    # Write a styled ASS subtitle file with word-by-word cyan pop highlights (Hormozi/Reels style)
    def _fmt_ass_ts(sec: float) -> str:
        cs = int(round(max(0.0, sec) * 100))
        hrs, rem = divmod(cs, 360_000)
        mins, rem = divmod(rem, 6_000)
        secs, centis = divmod(rem, 100)
        return f"{hrs}:{mins:02d}:{secs:02d}.{centis:02d}"

    ass_header = """[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920
WrapStyle: 2

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Reels,Arial,62,&H00FFFFFF,&H00F8BD38,&H00070B14,&H80000000,-1,0,0,0,100,100,0,0,1,4,0,2,60,60,210,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    ass_events: list[str] = []
    chunk_size = 3
    for idx in range(0, len(words), chunk_size):
        chunk = words[idx : idx + chunk_size]
        for active_i, active_w in enumerate(chunk):
            w_start = active_w["start"]
            w_end = chunk[active_i + 1]["start"] if active_i + 1 < len(chunk) else active_w["end"]
            if w_end <= w_start:
                w_end = w_start + 0.12
            styled_tokens = []
            for j, item in enumerate(chunk):
                tok = item["word"].replace("{", "(").replace("}", ")")
                if j == active_i:
                    styled_tokens.append(r"{\c&H00F8BD38&\fscx108\fscy108}" + tok + r"{\c&H00FFFFFF&\fscx100\fscy100}")
                else:
                    styled_tokens.append(tok)
            ass_events.append(
                f"Dialogue: 0,{_fmt_ass_ts(w_start)},{_fmt_ass_ts(w_end)},Reels,,0,0,0,,{' '.join(styled_tokens)}"
            )

    if ass_events:
        srt_out.write_text(ass_header + "\n".join(ass_events) + "\n", encoding="utf-8")
    return words


def _render_via_hyperframes(
    safe_id: str,
    title: str,
    storyboard: dict,
    final_mp4: Path,
    work_dir: Path,
    ffmpeg_bin: str,
) -> bool:
    """Renders a true 60fps GSAP/SVG motion-graphics reel via HyperFrames synced to Edge-TTS + Whisper."""
    shots = storyboard["shots"][:4]
    # Keep complete sentences so narration never cuts off mid-thought
    selected_sentences: list[str] = []
    word_count = 0
    for s in shots:
        sent = str(s.get("narration") or "").strip()
        if not sent:
            continue
        if sent[-1] not in ".!?":
            sent += "."
        s_words = len(sent.split())
        if word_count + s_words <= 74 or not selected_sentences:
            selected_sentences.append(sent)
            word_count += s_words
    narration_text = " ".join(selected_sentences).strip()

    hf_project = work_dir / "hf_reel"
    hf_project.mkdir(parents=True, exist_ok=True)
    raw_mp3 = hf_project / "voice.mp3"

    duration = asyncio.run(_synthesize_tts(narration_text, raw_mp3, ffmpeg_bin))
    duration = min(max(duration, 16.0), 34.0)

    ass_path = work_dir / "captions.ass"
    vocab_hint = f"{title}. " + " ".join(str(s.get("headline") or "") for s in shots)
    _transcribe_whisper_words(raw_mp3, ass_path, vocab_hint=vocab_hint)

    # Calculate exact non-overlapping act windows from sentence word proportions
    act_weights = [max(1, len(str(s.get("narration") or "").split())) for s in shots]
    total_w = sum(act_weights)
    act_windows = []
    cursor = 0.0
    for idx, w in enumerate(act_weights):
        seg_dur = round((w / total_w) * duration, 2) if idx < len(act_weights) - 1 else round(duration - cursor, 2)
        act_windows.append({"act": idx, "start": round(cursor, 2), "duration": max(2.2, seg_dur)})
        cursor += seg_dur

    local_gsap = Path("vendor") / "gsap.min.js"
    if not local_gsap.exists():
        print("⚠️ [Reels] vendor/gsap.min.js missing; falling back.", flush=True)
        return False
    shutil.copy2(local_gsap, hf_project / "gsap.min.js")

    s0, s1, s2, s3 = shots[0], shots[1], shots[2], shots[3]
    w0, w1, w2, w3 = act_windows[0], act_windows[1], act_windows[2], act_windows[3]
    n0 = ((s0.get("visual_nodes") or []) + ["Raw Input", "System Bottleneck", "Scaling Overhead"])[:3]
    n1 = ((s1.get("visual_nodes") or []) + ["Input Router", "Core Architecture", "Verified Output"])[:3]
    n3 = ((s3.get("visual_nodes") or []) + ["Production Ready", "Lower Overhead", "Clear Trade-offs"])[:3]
    hud_kicker = "GITHUB REPO TEARDOWN" if not re.match(r"^\d{4}\.\d+", str(safe_id)) else "ARXIV DEEP DIVE"

    # Pick a domain-tailored visual personality (palette + motion archetype)
    domain_blob = f"{title} {s0.get('headline', '')} {s1.get('headline', '')}".lower()
    if any(k in domain_blob for k in ("agent", "multi-agent", "rl", "reinforcement", "policy", "swarm")):
        theme = {"name": "AGENT SWARM", "primary": "#f59e0b", "secondary": "#fb7185", "accent": "#34d399", "bg_top": "#1f1629"}
    elif any(k in domain_blob for k in ("kernel", "cuda", "latency", "memory", "compiler", "cache", "throughput")):
        theme = {"name": "SYSTEMS KERNEL", "primary": "#10b981", "secondary": "#38bdf8", "accent": "#a78bfa", "bg_top": "#0a1f1c"}
    elif any(k in domain_blob for k in ("security", "safety", "attack", "failure", "bug", "testing", "adversarial")):
        theme = {"name": "SAFETY AUDIT", "primary": "#fb7185", "secondary": "#facc15", "accent": "#38bdf8", "bg_top": "#241019"}
    else:
        theme = {"name": "NEURAL ARCH", "primary": "#38bdf8", "secondary": "#a78bfa", "accent": "#34d399", "bg_top": "#111d38"}

    try:
        b_val = float(s2.get("before_val") or 100)
        a_val = float(s2.get("after_val") or 14)
    except Exception:
        b_val, a_val = 100.0, 14.0
    max_bar = max(b_val, a_val, 1.0)
    b_pct = round((b_val / max_bar) * 100, 1)
    a_pct = max(8.0, round((a_val / max_bar) * 100, 1))

    unit_raw = str(s2.get("metric_unit") or "")
    unit_suffix = "%" if "%" in unit_raw else ("x" if re.search(r"\d+(?:\.\d+)?x\b", unit_raw.lower()) else ("ms" if "ms" in unit_raw.lower() else ""))

    data_payload = json.dumps({
        "duration": round(duration, 2),
        "windows": act_windows,
        "bVal": b_val,
        "aVal": a_val,
        "bPct": b_pct,
        "aPct": a_pct,
        "suffix": unit_suffix,
        "primary": theme["primary"],
        "secondary": theme["secondary"],
        "accent": theme["accent"],
    })

    def _esc(val: object) -> str:
        return (
            str(val or "")
            .replace("&", "&amp;")
            .replace("<", "&lt;")
            .replace(">", "&gt;")
        )

    def _kinetic_h1(text: object) -> str:
        words = str(text or "").split()
        return " ".join(f'<span class="hw" style="display:inline-block;">{_esc(w)}</span>' for w in words)

    final_html = f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<script src="./gsap.min.js"></script>
<style>
  * {{ box-sizing: border-box; }}
  html, body {{
    width: 1080px; height: 1920px; margin: 0; padding: 0;
    overflow: hidden; background: #050811; color: #f8fafc;
    font-family: 'Segoe UI', system-ui, -apple-system, sans-serif;
  }}
  #reel {{
    width: 1080px; height: 1920px; position: relative; overflow: hidden;
    background: radial-gradient(circle at 50% 24%, {theme['bg_top']} 0%, #070b14 58%, #04060c 100%);
  }}
  #grid-bg {{
    position: absolute; inset: -160px; opacity: 0.35;
    background-image: radial-gradient(#38bdf8 1.5px, transparent 1.5px);
    background-size: 44px 44px;
  }}
  #orb-glow {{
    position: absolute; width: 820px; height: 820px; left: 130px; top: 220px;
    border-radius: 50%; filter: blur(95px); opacity: 0.28;
    background: radial-gradient(circle, #f43f5e 0%, transparent 70%);
  }}
  .hud-top {{
    position: absolute; top: 54px; left: 64px; right: 64px; z-index: 20;
    display: flex; flex-direction: column; gap: 18px;
  }}
  .progress-track {{
    width: 100%; height: 8px; border-radius: 99px; background: rgba(148, 163, 184, 0.18); overflow: hidden;
  }}
  #progress-fill {{
    width: 0%; height: 100%; border-radius: 99px;
    background: linear-gradient(90deg, #f43f5e, #38bdf8, #10b981);
  }}
  .hud-meta {{
    display: flex; justify-content: space-between; align-items: center;
    font-size: 22px; font-weight: 700; letter-spacing: 0.12em; color: #94a3b8;
  }}
  .clip {{
    position: absolute; inset: 0; padding: 150px 68px 430px;
    display: flex; flex-direction: column; justify-content: space-between;
    visibility: hidden; opacity: 0;
  }}
  .pill {{
    display: inline-flex; align-items: center; gap: 12px; align-self: flex-start;
    padding: 12px 24px; border-radius: 999px; font-size: 24px; font-weight: 800;
    letter-spacing: 0.08em; border: 2px solid currentColor; background: rgba(15, 23, 42, 0.78);
  }}
  h1 {{
    margin: 22px 0 0; font-size: 66px; line-height: 1.12; font-weight: 800;
    letter-spacing: -0.02em; color: #f8fafc;
  }}
  .glass-card {{
    background: linear-gradient(145deg, rgba(30, 41, 59, 0.72), rgba(15, 23, 42, 0.88));
    border: 2px solid rgba(148, 163, 184, 0.22);
    border-radius: 28px; padding: 34px 38px;
    box-shadow: 0 24px 60px rgba(0, 0, 0, 0.45);
  }}
  .node-title {{ font-size: 36px; font-weight: 800; color: #f8fafc; margin-top: 8px; }}
  .node-sub {{ font-size: 24px; font-weight: 700; letter-spacing: 0.08em; text-transform: uppercase; }}
  .metric-banner {{
    padding: 28px 36px; border-radius: 24px; text-align: center;
    font-size: 34px; font-weight: 800; letter-spacing: 0.02em;
    background: rgba(15, 23, 42, 0.9); border: 2px solid currentColor;
  }}
  .bar-track {{
    width: 100%; height: 64px; border-radius: 18px; background: rgba(15, 23, 42, 0.95);
    border: 2px solid rgba(148, 163, 184, 0.25); overflow: hidden; margin-top: 14px;
  }}
  .bar-fill {{ height: 100%; width: 0%; border-radius: 16px; }}
</style>
</head>
<body>
<div id="reel" data-composition-id="reel" data-start="0" data-duration="{duration:.1f}" data-width="1080" data-height="1920">
  <div id="grid-bg"></div>
  <div id="orb-glow"></div>

  <div class="hud-top">
    <div class="progress-track"><div id="progress-fill"></div></div>
    <div class="hud-meta">
      <span>{hud_kicker}</span>
      <span>{_esc(safe_id).upper()}</span>
    </div>
  </div>

  <!-- SCENE 0: THE BOTTLENECK -->
  <section id="scene-0" class="clip" data-start="{w0['start']}" data-duration="{w0['duration']}" data-track-index="1">
    <div>
      <div class="pill" style="color:#fb7185;">{_esc(s0.get('tag', '01 // THE BOTTLENECK'))}</div>
      <h1>{_kinetic_h1(s0.get('headline'))}</h1>
    </div>
    <div style="position:relative; display:flex; flex-direction:column; gap:26px;">
      <div class="glass-card s0-node" style="border-color:rgba(244,63,94,0.45);">
        <div class="node-sub" style="color:#fb7185;">STAGE 01 • INPUT STREAM</div>
        <div class="node-title">{_esc(n0[0])}</div>
      </div>
      <div style="display:flex; justify-content:center;">
        <svg width="80" height="76" viewBox="0 0 80 76">
          <line x1="40" y1="0" x2="40" y2="76" stroke="#334155" stroke-width="6" stroke-dasharray="10 8"/>
          <circle id="s0-pkt-1" cx="40" cy="8" r="11" fill="#fb7185"/>
        </svg>
      </div>
      <div class="glass-card s0-node" id="s0-stall" style="border-color:#f43f5e; background:rgba(136,19,55,0.28);">
        <div class="node-sub" style="color:#fda4af;">CRITICAL BOTTLENECK</div>
        <div class="node-title">{_esc(n0[1])}</div>
      </div>
      <div style="display:flex; justify-content:center;">
        <svg width="80" height="76" viewBox="0 0 80 76">
          <line x1="40" y1="0" x2="40" y2="76" stroke="#334155" stroke-width="6" stroke-dasharray="10 8"/>
          <circle id="s0-pkt-2" cx="40" cy="8" r="11" fill="#f43f5e"/>
        </svg>
      </div>
      <div class="glass-card s0-node" style="border-color:rgba(244,63,94,0.45);">
        <div class="node-sub" style="color:#fb7185;">DOWNSTREAM IMPACT</div>
        <div class="node-title">{_esc(n0[2])}</div>
      </div>
    </div>
    <div class="metric-banner s0-badge" style="color:#fb7185;">{_esc(s0.get('highlight_metric'))}</div>
  </section>

  <!-- SCENE 1: THE MECHANISM -->
  <section id="scene-1" class="clip" data-start="{w1['start']}" data-duration="{w1['duration']}" data-track-index="1">
    <div>
      <div class="pill" style="color:#38bdf8;">{_esc(s1.get('tag', '02 // THE MECHANISM'))}</div>
      <h1>{_esc(s1.get('headline'))}</h1>
    </div>
    <div style="position:relative; display:flex; flex-direction:column; gap:24px;">
      <svg width="944" height="560" viewBox="0 0 944 560" style="overflow:visible;">
        <defs>
          <linearGradient id="cyanGrad" x1="0" y1="0" x2="1" y2="1">
            <stop offset="0%" stop-color="#38bdf8"/>
            <stop offset="100%" stop-color="#818cf8"/>
          </linearGradient>
        </defs>
        <path id="s1-wire-1" d="M 472 130 L 472 215" stroke="url(#cyanGrad)" stroke-width="8" fill="none" stroke-dasharray="90" stroke-dashoffset="90"/>
        <path id="s1-wire-2" d="M 472 345 L 472 430" stroke="url(#cyanGrad)" stroke-width="8" fill="none" stroke-dasharray="90" stroke-dashoffset="90"/>
        <rect class="s1-box" x="42" y="10" width="860" height="120" rx="26" fill="#0f172a" stroke="#38bdf8" stroke-width="3"/>
        <text x="84" y="56" fill="#38bdf8" font-size="22" font-weight="800">01 // CANDIDATE STATE</text>
        <text x="84" y="102" fill="#f8fafc" font-size="36" font-weight="800">{_esc(n1[0])}</text>

        <rect class="s1-box" x="42" y="215" width="860" height="130" rx="26" fill="#13223f" stroke="#38bdf8" stroke-width="4"/>
        <text x="84" y="264" fill="#7dd3fc" font-size="22" font-weight="800">02 // EXECUTION-FREE GATE</text>
        <text x="84" y="312" fill="#ffffff" font-size="38" font-weight="800">{_esc(n1[1])}</text>

        <rect class="s1-box" x="42" y="430" width="860" height="120" rx="26" fill="#0f172a" stroke="#34d399" stroke-width="3"/>
        <text x="84" y="476" fill="#34d399" font-size="22" font-weight="800">03 // VERIFIED TARGET</text>
        <text x="84" y="522" fill="#f8fafc" font-size="36" font-weight="800">{_esc(n1[2])}</text>

        <circle id="s1-pulse" cx="472" cy="60" r="14" fill="#38bdf8"/>
      </svg>
    </div>
    <div class="metric-banner s1-badge" style="color:#38bdf8;">{_esc(s1.get('highlight_metric'))}</div>
  </section>

    <!-- SCENE 2: THE BENCHMARK SHIFT -->
  <section id="scene-2" class="clip" data-start="{w2['start']}" data-duration="{w2['duration']}" data-track-index="1">
    <div>
      <div class="pill" style="color:#34d399;">{_esc(s2.get('tag', '03 // THE SHIFT'))}</div>
      <h1>{_esc(s2.get('headline'))}</h1>
    </div>
    <div style="display:flex; flex-direction:column; gap:30px;">
      <div class="glass-card" style="text-align:center; border-color:rgba(52,211,153,0.45); padding:40px;">
        <div class="node-sub" style="color:#6ee7b7;">MEASURED BENCHMARK SHIFT</div>
        <div id="s2-counter" style="font-size:128px; font-weight:900; line-height:1.05; color:#34d399; margin-top:10px;">{b_val:g}</div>
      </div>
      <div class="glass-card">
        <div style="display:flex; justify-content:space-between; font-size:30px; font-weight:800;">
          <span style="color:#94a3b8;">{_esc(s2.get('before_label', 'Baseline'))}</span>
          <span style="color:#cbd5e1;">{b_val:g}</span>
        </div>
        <div class="bar-track"><div id="bar-before" class="bar-fill" style="background:#64748b;"></div></div>
      </div>
      <div class="glass-card" style="border-color:rgba(52,211,153,0.55);">
        <div style="display:flex; justify-content:space-between; font-size:30px; font-weight:800;">
          <span style="color:#34d399;">{_esc(s2.get('after_label', 'Proposed'))}</span>
          <span style="color:#6ee7b7;">{a_val:g}</span>
        </div>
        <div class="bar-track"><div id="bar-after" class="bar-fill" style="background:linear-gradient(90deg,#10b981,#34d399);"></div></div>
      </div>
    </div>
    <div class="metric-banner s2-badge" style="color:#34d399;">{_esc(s2.get('metric_unit'))}</div>
  </section>

  <!-- SCENE 3: PRODUCTION TAKEAWAY -->
  <section id="scene-3" class="clip" data-start="{w3['start']}" data-duration="{w3['duration']}" data-track-index="1">
    <div>
      <div class="pill" style="color:#a78bfa;">{_esc(s3.get('tag', '04 // PRODUCTION TAKEAWAY'))}</div>
      <h1>{_esc(s3.get('headline'))}</h1>
    </div>
    <div style="display:flex; flex-direction:column; gap:26px;">
      <div class="glass-card s3-card" style="display:flex; align-items:center; gap:28px; border-color:rgba(167,139,250,0.45);">
        <div style="width:68px; height:68px; border-radius:20px; background:rgba(139,92,246,0.25); border:2px solid #a78bfa; display:flex; align-items:center; justify-content:center; font-size:30px; font-weight:900; color:#c4b5fd; flex-shrink:0;">01</div>
        <div class="node-title" style="margin:0;">{_esc(n3[0])}</div>
      </div>
      <div class="glass-card s3-card" style="display:flex; align-items:center; gap:28px; border-color:rgba(56,189,248,0.45);">
        <div style="width:68px; height:68px; border-radius:20px; background:rgba(56,189,248,0.2); border:2px solid #38bdf8; display:flex; align-items:center; justify-content:center; font-size:30px; font-weight:900; color:#7dd3fc; flex-shrink:0;">02</div>
        <div class="node-title" style="margin:0;">{_esc(n3[1])}</div>
      </div>
      <div class="glass-card s3-card" style="display:flex; align-items:center; gap:28px; border-color:rgba(52,211,153,0.45);">
        <div style="width:68px; height:68px; border-radius:20px; background:rgba(16,185,129,0.2); border:2px solid #34d399; display:flex; align-items:center; justify-content:center; font-size:30px; font-weight:900; color:#6ee7b7; flex-shrink:0;">03</div>
        <div class="node-title" style="margin:0;">{_esc(n3[2])}</div>
      </div>
    </div>
    <div class="metric-banner s3-badge" style="color:#c4b5fd;">{_esc(s3.get('highlight_metric'))}</div>
  </section>
</div>
<script>
const CFG = {data_payload};
const tl = gsap.timeline({{ paused: true }});
window.__timelines = window.__timelines || {{}};
window.__timelines["reel"] = tl;

tl.to("#grid-bg", {{ y: -140, scale: 1.12, duration: CFG.duration, ease: "none" }}, 0);
tl.to("#progress-fill", {{ width: "100%", duration: CFG.duration, ease: "none" }}, 0);

const [w0, w1, w2, w3] = CFG.windows;

tl.set("#scene-0", {{ autoAlpha: 1 }}, w0.start)
  .from("#scene-0 .hw", {{ y: 32, opacity: 0, stagger: 0.05, duration: 0.35, ease: "back.out(1.7)" }}, w0.start)
  .from(".s0-node", {{ y: 44, opacity: 0, stagger: 0.16, duration: 0.45, ease: "back.out(1.6)" }}, w0.start + 0.15)
  .to("#s0-pkt-1", {{ cy: 68, duration: 0.65, ease: "power2.in" }}, w0.start + 0.55)
  .to("#s0-stall", {{ x: 9, duration: 0.06, yoyo: true, repeat: 5, ease: "power1.inOut" }}, w0.start + 1.15)
  .to("#s0-stall", {{ scale: 1.04, borderColor: "#fb7185", duration: 0.35, yoyo: true, repeat: 3 }}, w0.start + 1.2)
  .to("#s0-pkt-2", {{ cy: 68, duration: 0.65, ease: "power1.inOut" }}, w0.start + 1.45)
  .from(".s0-badge", {{ scale: 0.88, opacity: 0, duration: 0.4, ease: "back.out(1.8)" }}, w0.start + 0.85)
  .to("#scene-0", {{ autoAlpha: 0, y: -30, duration: 0.25 }}, w1.start - 0.25);

tl.set("#scene-1", {{ autoAlpha: 1 }}, w1.start)
  .to("#orb-glow", {{ background: "radial-gradient(circle, #38bdf8 0%, transparent 70%)", top: 420, duration: 0.6 }}, w1.start)
  .from("#scene-1 h1", {{ y: 36, opacity: 0, duration: 0.45, ease: "power3.out" }}, w1.start)
  .from(".s1-box", {{ scale: 0.92, opacity: 0, stagger: 0.18, duration: 0.45, ease: "back.out(1.4)" }}, w1.start + 0.1)
  .to("#s1-wire-1", {{ strokeDashoffset: 0, duration: 0.45 }}, w1.start + 0.55)
  .to("#s1-wire-2", {{ strokeDashoffset: 0, duration: 0.45 }}, w1.start + 0.95)
  .to("#s1-pulse", {{ cy: 490, duration: Math.max(1.2, w1.duration - 1.2), ease: "power2.inOut" }}, w1.start + 0.7)
  .from(".s1-badge", {{ scale: 0.9, opacity: 0, duration: 0.4 }}, w1.start + 0.9)
  .to("#scene-1", {{ autoAlpha: 0, y: -30, duration: 0.25 }}, w2.start - 0.25);

const counterObj = {{ val: CFG.bVal }};
const counterEl = document.getElementById("s2-counter");
tl.set("#scene-2", {{ autoAlpha: 1 }}, w2.start)
  .to("#orb-glow", {{ background: "radial-gradient(circle, #10b981 0%, transparent 70%)", top: 560, duration: 0.6 }}, w2.start)
  .from("#scene-2 h1", {{ y: 36, opacity: 0, duration: 0.45, ease: "power3.out" }}, w2.start)
  .to("#bar-before", {{ width: CFG.bPct + "%", duration: 0.7, ease: "power2.out" }}, w2.start + 0.25)
  .to("#bar-after", {{ width: CFG.aPct + "%", duration: 0.95, ease: "power3.out" }}, w2.start + 0.45)
  .to(counterObj, {{
    val: CFG.aVal,
    duration: 1.2,
    ease: "power2.out",
    onUpdate: () => {{
      const numStr = Number.isInteger(CFG.aVal) ? Math.round(counterObj.val) : counterObj.val.toFixed(1);
      counterEl.textContent = numStr + (CFG.suffix || "");
    }}
  }}, w2.start + 0.45)
  .from(".s2-badge", {{ scale: 0.9, opacity: 0, duration: 0.4 }}, w2.start + 0.85)
  .to("#scene-2", {{ autoAlpha: 0, y: -30, duration: 0.25 }}, w3.start - 0.25);

tl.set("#scene-3", {{ autoAlpha: 1 }}, w3.start)
  .to("#orb-glow", {{ background: "radial-gradient(circle, #8b5cf6 0%, transparent 70%)", top: 380, duration: 0.6 }}, w3.start)
  .from("#scene-3 h1", {{ y: 36, opacity: 0, duration: 0.45, ease: "power3.out" }}, w3.start)
  .from(".s3-card", {{ x: -45, opacity: 0, stagger: 0.18, duration: 0.45, ease: "power3.out" }}, w3.start + 0.15)
  .from(".s3-badge", {{ scale: 0.9, opacity: 0, duration: 0.4 }}, w3.start + 0.75);
</script>
</body>
</html>"""

    index_html = hf_project / "index.html"
    index_html.write_text(final_html, encoding="utf-8")

    silent_mp4 = work_dir / "hf_silent.mp4"
    npx_bin = shutil.which("npx") or shutil.which("npx.cmd")
    if not npx_bin:
        print("⚠️ [Reels] npx not found on PATH; falling back to local renderer.", flush=True)
        return False

    hf_env = os.environ.copy()
    winget_ffprobe = next(
        Path(os.environ.get("LOCALAPPDATA", "")).glob("Microsoft/WinGet/Packages/Gyan.FFmpeg*/**/bin/ffprobe.exe"),
        None,
    )
    sys_ffprobe = shutil.which("ffprobe") or (str(winget_ffprobe.resolve()) if winget_ffprobe else None)
    sys_ffmpeg = shutil.which("ffmpeg") or (
        str(Path(sys_ffprobe).with_name("ffmpeg.exe")) if sys_ffprobe and Path(sys_ffprobe).with_name("ffmpeg.exe").exists() else ffmpeg_bin
    )
    hf_env["HYPERFRAMES_FFMPEG_PATH"] = sys_ffmpeg
    if sys_ffprobe:
        hf_env["HYPERFRAMES_FFPROBE_PATH"] = sys_ffprobe

    cmd = [
        npx_bin,
        "--yes",
        "hyperframes",
        "render",
        str(hf_project.resolve()),
        "-o",
        str(silent_mp4.resolve()),
        "--resolution",
        "portrait",
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, env=hf_env, timeout=360)

    if res.returncode != 0 or not silent_mp4.exists():
        print(f"⚠️ [Reels] HyperFrames render fallback triggered: {(res.stderr or res.stdout)[-400:]}", flush=True)
        return False

    # Mux Edge-TTS audio (EBU R128 normalized) + active-word highlighted ASS captions via FFmpeg
    ffmpeg_cmd = [ffmpeg_bin, "-y", "-i", str(silent_mp4), "-i", str(raw_mp3)]
    if ass_path.exists():
        esc_ass = str(ass_path.resolve()).replace("\\", "/").replace(":", "\\:")
        ffmpeg_cmd += [
            "-vf", f"ass='{esc_ass}'",
            "-c:v", "libx264", "-crf", "18", "-preset", "fast", "-pix_fmt", "yuv420p",
        ]
    else:
        ffmpeg_cmd += ["-c:v", "copy"]

    ffmpeg_cmd += [
        "-af", "loudnorm=I=-16:TP=-1.5:LRA=11",
        "-c:a", "aac", "-b:a", "192k", "-shortest",
        str(final_mp4),
    ]
    subprocess.run(ffmpeg_cmd, capture_output=True)
    return final_mp4.exists()


def _find_chrome_bin() -> str | None:
    """Locates local Chrome/Chromium/Edge binary so Playwright-Core never stalls on browser discovery."""
    env_chrome = os.environ.get("CHROME_PATH")
    if env_chrome and os.path.exists(env_chrome):
        return str(Path(env_chrome).resolve())

    candidates = [
        *Path(".tmp").glob("chrome/**/chrome.exe"),
        Path(os.environ.get("PROGRAMFILES", r"C:\Program Files")) / "Google/Chrome/Application/chrome.exe",
        Path(os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)")) / "Google/Chrome/Application/chrome.exe",
        Path(os.environ.get("LOCALAPPDATA", "")) / "Google/Chrome/Application/chrome.exe",
        Path(os.environ.get("PROGRAMFILES", r"C:\Program Files")) / "Microsoft/Edge/Application/msedge.exe",
        Path(os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)")) / "Microsoft/Edge/Application/msedge.exe",
        Path("/usr/bin/google-chrome"),
        Path("/usr/bin/chromium"),
        Path("/usr/bin/chromium-browser"),
    ]
    for p in candidates:
        if p and p.exists():
            return str(p.resolve())
    return None

def _pick_style_slug(title: str, research_brief: str) -> str:
    """Selects the closest matching 3D/motion template from vendor/explainer-video/styles/."""
    text = f"{title} {research_brief[:1500]}".lower()
    if any(k in text for k in ("agent", "multi-agent", "workflow", "orchestrat", "tool")):
        return "agent-swarm-orch"
    if any(k in text for k in ("code", "compiler", "algorithm", "latency", "flamegraph", "kernel", "cuda", "flashattention")):
        return "cinema-code-diff"
    if any(k in text for k in ("distributed", "cache", "server", "database", "cloud", "system")):
        return "system-arch-iso"
    return "llm-transformer-3d"


def _generate_film_storyboard(title: str, research_brief: str) -> dict:
    """Generates a causal 4-act motion-film storyboard for the explainer video."""
    prompt = f"""You are directing a 24-second technical motion film for engineers about this arXiv paper.
Follow causal storytelling ("this bottleneck happens, so this mechanism changes it, resulting in this measurable shift").

PAPER TITLE: {title}
RESEARCH BRIEF:
{research_brief[:3500]}

Return ONLY valid JSON with this exact schema:
{{
  "kicker": "ARXIV ENGINEERING BRIEF",
  "shots": [
    {{
      "tag": "01 // THE BOTTLENECK",
      "headline": "Short 5-7 word problem headline",
      "visual_nodes": ["Input Load", "Legacy Bottleneck", "Latency Spike"],
      "highlight_metric": "e.g. O(N^2) memory wall",
      "narration": "18-24 word spoken voiceover describing the failure or cost before this paper."
    }},
    {{
      "tag": "02 // THE MECHANISM",
      "headline": "Short 5-7 word core innovation",
      "visual_nodes": ["Sparse Router", "Core Kernel", "Verified State"],
      "highlight_metric": "e.g. Single-pass O(N) routing",
      "narration": "20-26 word spoken voiceover explaining how the paper's mechanism transforms the flow."
    }},
    {{
      "tag": "03 // THE SHIFT",
      "headline": "Short 5-7 word benchmark proof",
      "before_label": "Baseline",
      "before_val": 100,
      "after_label": "This Paper",
      "after_val": 32,
      "metric_unit": "ms latency (3.1x faster)",
      "narration": "18-24 word spoken voiceover citing the exact benchmark before-and-after contrast."
    }},
    {{
      "tag": "04 // PRODUCTION TAKEAWAY",
      "headline": "Short 5-7 word architectural verdict",
      "visual_nodes": ["Drop-in Ready", "Lower Compute", "Higher Throughput"],
      "highlight_metric": "Key takeaway for CTOs",
      "narration": "16-22 word spoken closing takeaway on when to adopt this in production."
    }}
  ]
}}
"""
    raw = get_text_content(lite_llm.invoke(prompt)).strip()
    raw = re.sub(r"^```(?:json)?|```$", "", raw, flags=re.MULTILINE).strip()
    try:
        data = json.loads(raw)
        if isinstance(data.get("shots"), list) and len(data["shots"]) >= 4:
            return data
    except Exception:
        pass

    return {
        "kicker": "ARXIV ENGINEERING BRIEF",
        "shots": [
            {
                "tag": "01 // THE BOTTLENECK",
                "headline": "Existing Pipelines Hit Scaling Limits",
                "visual_nodes": ["Raw Input", "Dense Compute", "Memory Wall"],
                "highlight_metric": "High latency & token overhead",
                "narration": f"Modern systems tackling {title} face severe compute and memory bottlenecks under production workloads.",
            },
            {
                "tag": "02 // THE MECHANISM",
                "headline": "Streamlined Architecture Cuts Overhead",
                "visual_nodes": ["Smart Filter", "Core Engine", "Fast Output"],
                "highlight_metric": "Decoupled execution path",
                "narration": "The authors introduce a targeted architectural shift that eliminates redundant work while preserving accuracy.",
            },
            {
                "tag": "03 // THE SHIFT",
                "headline": "Measurable Gains Across Benchmarks",
                "before_label": "Baseline",
                "before_val": 100,
                "after_label": "Proposed",
                "after_val": 42,
                "metric_unit": "relative cost (-58%)",
                "narration": "Across standard evaluations, the new design cuts overhead substantially compared to established baselines.",
            },
            {
                "tag": "04 // PRODUCTION TAKEAWAY",
                "headline": "Ready for High-Throughput Workloads",
                "visual_nodes": ["Lower Cost", "Deterministic", "Scalable"],
                "highlight_metric": "Production-grade efficiency",
                "narration": "For engineering teams scaling inference or agent loops, this pattern offers an immediate efficiency win.",
            },
        ],
    }

def _build_explainer_scene_html(title: str, storyboard: dict, research_brief: str = "") -> str:
    """
    Adapts an art-directed 3D/Canvas template from vendor/explainer-video/styles/
    to a strict 30.0s timeline with the paper's domain headlines, captions, and narration.
    """
    slug = _pick_style_slug(title, research_brief)
    template_path = EXPLAINER_REPO / "styles" / slug / "demo" / "index.html"
    if not template_path.exists():
        template_path = EXPLAINER_REPO / "styles" / "llm-transformer-3d" / "demo" / "index.html"

    html = template_path.read_text(encoding="utf-8")
    shots = storyboard["shots"][:4]
    narration_text = " ".join(str(s.get("narration") or "").strip() for s in shots).strip()

    # Stretch template duration to a strict 30.0s timeline and dynamically inject paper headlines/captions
    orig_dur_m = re.search(r"\bduration\s*:\s*(\d+(?:\.\d+)?)", html)
    orig_dur = float(orig_dur_m.group(1)) if orig_dur_m else 22.0
    html = re.sub(r"\bduration\s*:\s*\d+(?:\.\d+)?", "duration: 30", html, count=1)
    html = re.sub(r"<title>.*?</title>", f"<title>{json.dumps(title)[1:-1]}</title>", html, count=1, flags=re.DOTALL)

    shots_json = json.dumps([
        {
            "h": str(s.get("headline") or f"Act {i + 1}")[:44],
            "c": str(s.get("highlight_metric") or s.get("metric_unit") or s.get("tag") or "")[:64],
        }
        for i, s in enumerate(shots)
    ])

    hook_js = (
        f"\nconst __PAPER_SHOTS = {shots_json};\n"
        f"let __curAct = 0;\n"
        f"const __origDrawText = st.drawText.bind(st);\n"
        f"st.drawText = (txt, x, y, opts = {{}}) => {{\n"
        f"  const act = __PAPER_SHOTS[__curAct] || __PAPER_SHOTS[0];\n"
        f"  const role = String(opts.role || '');\n"
        f"  if (role.includes('title') || role.includes('head') || (opts.size || 0) >= 34) txt = act.h;\n"
        f"  else if (role.includes('cap') || role.includes('sub') || y > st.H * 0.72) txt = act.c;\n"
        f"  return __origDrawText(txt, x, y, opts);\n"
        f"}};\n"
        f"const __origStart = st.start.bind(st);\n"
        f"st.start = (fn) => __origStart((t, s) => {{\n"
        f"  __curAct = Math.min(__PAPER_SHOTS.length - 1, Math.floor((t / 30.0) * __PAPER_SHOTS.length));\n"
        f"  return fn(Math.min({orig_dur - 0.05}, t * ({orig_dur} / 30.0)), s);\n"
        f"}});\n"
        f"st.start("
    )
    html = html.replace("st.start(", hook_js, 1)
    return html


def _render_via_explainer_skill(safe_id: str, title: str, storyboard: dict, final_mp4: Path, work_dir: Path, research_brief: str = "") -> bool:
    """Renders a strict 30.0s 1080p 3D/Canvas MP4 using vendor/explainer-video/core/render/render-video.mjs."""
    render_script = EXPLAINER_REPO / "core" / "render" / "render-video.mjs"
    if not render_script.exists():
        return False

    scene_html = work_dir / "index.html"
    scene_html.write_text(_build_explainer_scene_html(title, storyboard, research_brief), encoding="utf-8")

    env = os.environ.copy()
    chrome_bin = _find_chrome_bin()
    if chrome_bin:
        env["CHROME_PATH"] = chrome_bin

    ffmpeg_exe = Path(imageio_ffmpeg.get_ffmpeg_exe()).resolve()
    ffmpeg_alias = work_dir / "ffmpeg.exe"
    if not ffmpeg_alias.exists():
        shutil.copy2(ffmpeg_exe, ffmpeg_alias)
    env["FFMPEG_PATH"] = str(ffmpeg_alias.resolve())
    env["PATH"] = f"{work_dir.resolve()}{os.pathsep}{ffmpeg_exe.parent}{os.pathsep}{env.get('PATH', '')}"

    shots = storyboard["shots"][:4]
    # Keep narration within ~68 words so Edge-TTS finishes cleanly inside the 30.0s timeline
    words = " ".join(str(s.get("narration") or "").strip() for s in shots).split()
    narration_text = " ".join(words[:68]).strip()
    if narration_text and narration_text[-1] not in ".!?":
        narration_text += "."

    raw_mp3 = work_dir / "voice_raw.mp3"
    padded_mp3 = work_dir / "voice_30s.mp3"
    asyncio.run(_synthesize_tts(narration_text, raw_mp3, str(ffmpeg_alias)))

    # Pad/trim audio to an exact 30.0s track so audio & 3D timeline align 1:1
    subprocess.run(
        [str(ffmpeg_alias), "-y", "-i", str(raw_mp3), "-af", "apad=whole_dur=30", "-t", "30", "-c:a", "libmp3lame", "-q:a", "2", str(padded_mp3)],
        capture_output=True,
    )

    audio_arg = f"audioPath: {json.dumps(str(padded_mp3.resolve()))}," if padded_mp3.exists() else ""
    runner_js = (
        "import { pathToFileURL } from 'node:url';"
        f"const mod = await import(pathToFileURL({json.dumps(str(render_script.resolve()))}).href);"
        f"await mod.renderExplainer({{ target: {json.dumps(str(scene_html.resolve()))}, aspect: '16:9', fps: 30, duration: 30, {audio_arg} outMp4: {json.dumps(str(final_mp4.resolve()))} }});"
    )
    res = subprocess.run(["node", "--input-type=module", "-e", runner_js], capture_output=True, text=True, env=env, timeout=360)
    if res.returncode != 0 or not final_mp4.exists():
        err_msg = (res.stderr or res.stdout or "unknown exit").strip()
        print(f"⚠️ [ExplainerVideo] 3D render fallback triggered (code={res.returncode}):\n{err_msg[-800:]}", flush=True)
        return False

    return True


async def _synthesize_tts(text: str, out_mp3: Path, ffmpeg_bin: str) -> float:
    communicate = edge_tts.Communicate(text, VOICE, rate="+6%")
    await communicate.save(str(out_mp3))
    proc = subprocess.run([ffmpeg_bin, "-i", str(out_mp3)], capture_output=True, text=True)
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+\.\d+)", proc.stderr)
    if m:
        secs = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))
        return max(round(secs + 0.35, 2), 3.0)
    return max(round(len(text.split()) / 2.4 + 0.5, 2), 3.0)


def _load_font(size: int, bold: bool = False):
    candidates = (
        ["C:/Windows/Fonts/segoeuib.ttf", "C:/Windows/Fonts/arialbd.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"]
        if bold
        else ["C:/Windows/Fonts/segoeui.ttf", "C:/Windows/Fonts/arial.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"]
    )
    for path in candidates:
        if os.path.exists(path):
            return ImageFont.truetype(path, size=size)
    return ImageFont.load_default()


FONT_TAG = _load_font(20, bold=True)
FONT_HEAD = _load_font(44, bold=True)
FONT_NODE = _load_font(26, bold=True)
FONT_BADGE = _load_font(24, bold=True)


def _ease_out(x: float) -> float:
    x = max(0.0, min(1.0, x))
    return 1.0 - (1.0 - x) ** 3


def _draw_wrapped_text(draw: ImageDraw.ImageDraw, text: str, x: int, y: int, font, fill: str, max_w: int, line_h: int) -> int:
    words = text.split()
    lines, cur = [], ""
    for w in words:
        test = f"{cur} {w}".strip()
        if draw.textlength(test, font=font) <= max_w:
            cur = test
        else:
            if cur:
                lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    for idx, line in enumerate(lines[:2]):
        draw.text((x, y + idx * line_h), line, font=font, fill=fill)
    return y + len(lines[:2]) * line_h


def _make_base_frame(kicker: str, tag: str, headline: str, progress: float, shot_idx: int):
    img = Image.new("RGB", (W, H), "#090d16")
    draw = ImageDraw.Draw(img)
    offset = int((progress * 48) % 48)
    for gx in range(offset, W, 48):
        draw.line([(gx, 0), (gx, H)], fill="#0f172a", width=1)
    for gy in range(0, H, 48):
        draw.line([(0, gy), (W, gy)], fill="#0f172a", width=1)
    total_prog = (shot_idx + progress) / 4.0
    draw.rectangle([0, 0, W, 6], fill="#1e293b")
    draw.rectangle([0, 0, int(W * total_prog), 6], fill="#38bdf8")
    enter = _ease_out(min(1.0, progress * 4.5))
    slide_y = int((1.0 - enter) * 18)
    draw.text((72, 46 + slide_y), f"{kicker}   •   {tag}", font=FONT_TAG, fill="#38bdf8")
    _draw_wrapped_text(draw, headline, 72, 84 + slide_y, FONT_HEAD, "#f8fafc", W - 144, 54)
    return img, draw


def _render_flow_shot(kicker: str, shot: dict, progress: float, shot_idx: int) -> bytes:
    img, draw = _make_base_frame(kicker, shot.get("tag", ""), shot.get("headline", ""), progress, shot_idx)
    nodes = (shot.get("visual_nodes") or ["Input", "Transform", "Output"])[:3]
    accent = "#f87171" if shot_idx == 0 else ("#38bdf8" if shot_idx == 1 else "#34d399")
    box_w, box_h, gap = 310, 145, 90
    total_w = len(nodes) * box_w + (len(nodes) - 1) * gap
    start_x = (W - total_w) // 2
    cy = 340
    active_idx = min(len(nodes) - 1, int(progress * len(nodes)))
    for i in range(len(nodes) - 1):
        x1 = start_x + i * (box_w + gap) + box_w
        x2 = start_x + (i + 1) * (box_w + gap)
        pipe_color = accent if i < active_idx else "#334155"
        draw.line([(x1, cy), (x2, cy)], fill=pipe_color, width=5)
        draw.polygon([(x2, cy), (x2 - 14, cy - 9), (x2 - 14, cy + 9)], fill=pipe_color)
    for idx, label in enumerate(nodes):
        stagger = _ease_out(max(0.0, min(1.0, (progress - idx * 0.12) * 3.5)))
        nx = start_x + idx * (box_w + gap)
        ny = int(cy - box_h // 2 + (1.0 - stagger) * 30)
        is_act = idx == active_idx
        draw.rounded_rectangle([nx, ny, nx + box_w, ny + box_h], radius=14, fill="#131c31" if is_act else "#0f172a", outline=accent if is_act else "#334155", width=3 if is_act else 2)
        draw.text((nx + 20, ny + 18), f"0{idx + 1}", font=FONT_TAG, fill=accent)
        _draw_wrapped_text(draw, str(label), nx + 20, ny + 52, FONT_NODE, "#f8fafc", box_w - 40, 34)
    metric = str(shot.get("highlight_metric") or "")
    if metric:
        badge_w = int(draw.textlength(metric, font=FONT_BADGE)) + 56
        bx = (W - badge_w) // 2
        draw.rounded_rectangle([bx, 535, bx + badge_w, 592], radius=10, fill="#111827", outline=accent, width=2)
        draw.text((bx + 28, 550), metric, font=FONT_BADGE, fill=accent)
    return img.tobytes()


def _render_shift_shot(kicker: str, shot: dict, progress: float, shot_idx: int) -> bytes:
    img, draw = _make_base_frame(kicker, shot.get("tag", ""), shot.get("headline", ""), progress, shot_idx)
    b_label = str(shot.get("before_label") or "Baseline")
    a_label = str(shot.get("after_label") or "This Paper")
    try:
        b_val, a_val = float(shot.get("before_val") or 100), float(shot.get("after_val") or 40)
    except Exception:
        b_val, a_val = 100.0, 40.0
    max_val = max(b_val, a_val, 1.0)
    anim = _ease_out(min(1.0, progress * 2.2))
    bar_max_w, left_x = 780, 280
    for label, val, color, ry in [(b_label, b_val, "#64748b", 270), (a_label, a_val, "#34d399", 385)]:
        draw.text((72, ry + 14), label[:16], font=FONT_NODE, fill="#e2e8f0")
        draw.rounded_rectangle([left_x, ry, left_x + bar_max_w, ry + 58], radius=10, fill="#0f172a", outline="#1e293b", width=2)
        fill_w = max(16, int((val / max_val) * bar_max_w * anim))
        draw.rounded_rectangle([left_x, ry, left_x + fill_w, ry + 58], radius=10, fill=color)
        val_txt = f"{val * anim:.1f}".rstrip("0").rstrip(".")
        draw.text((left_x + fill_w + 18, ry + 14), val_txt, font=FONT_NODE, fill=color)
    unit = str(shot.get("metric_unit") or "")
    if unit:
        badge_w = int(draw.textlength(unit, font=FONT_BADGE)) + 56
        bx = (W - badge_w) // 2
        draw.rounded_rectangle([bx, 520, bx + badge_w, 578], radius=10, fill="#111827", outline="#34d399", width=2)
        draw.text((bx + 28, 535), unit, font=FONT_BADGE, fill="#34d399")
    return img.tobytes()

def _render_via_pillow_fallback(storyboard: dict, final_mp4: Path, work_dir: Path, ffmpeg_bin: str) -> bool:
    silent_mp4 = work_dir / "silent.mp4"
    kicker = str(storyboard.get("kicker") or "ARXIV ENGINEERING BRIEF")
    shots = storyboard["shots"][:4]
    durations, mp3_paths = [], []
    for idx, shot in enumerate(shots):
        mp3_file = work_dir / f"shot_{idx}.mp3"
        dur = asyncio.run(_synthesize_tts(str(shot.get("narration") or ""), mp3_file, ffmpeg_bin))
        durations.append(dur)
        mp3_paths.append(mp3_file)

    concat_list = work_dir / "audio_list.txt"
    concat_list.write_text("\n".join(f"file '{p.resolve().as_posix()}'" for p in mp3_paths), encoding="utf-8")
    full_audio = work_dir / "narration.mp3"
    subprocess.run([ffmpeg_bin, "-y", "-f", "concat", "-safe", "0", "-i", str(concat_list), "-c", "copy", str(full_audio)], capture_output=True)

    encode_cmd = [
        ffmpeg_bin, "-y", "-f", "rawvideo", "-vcodec", "rawvideo", "-s", f"{W}x{H}",
        "-pix_fmt", "rgb24", "-r", str(FPS), "-i", "-", "-c:v", "libx264", "-crf", "18",
        "-preset", "fast", "-pix_fmt", "yuv420p", str(silent_mp4),
    ]
    proc = subprocess.Popen(encode_cmd, stdin=subprocess.PIPE, stderr=subprocess.DEVNULL)
    assert proc.stdin is not None
    for idx, (shot, dur) in enumerate(zip(shots, durations)):
        total_frames = max(1, int(round(dur * FPS)))
        is_shift = "before_val" in shot and "after_val" in shot
        for f_i in range(total_frames):
            prog = f_i / max(1, total_frames - 1)
            proc.stdin.write(_render_shift_shot(kicker, shot, prog, idx) if is_shift else _render_flow_shot(kicker, shot, prog, idx))
    proc.stdin.close()
    proc.wait()

    subprocess.run(
        [ffmpeg_bin, "-y", "-i", str(silent_mp4), "-i", str(full_audio), "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-shortest", str(final_mp4)],
        capture_output=True,
    )
    return final_mp4.exists()


def generate_explainer_video(safe_id: str, title: str, research_brief: str) -> str | None:
    """
    Generates a narrated 1080p 3D/Canvas MP4 explainer (publish/assets/explainer_<safe_id>.mp4)
    via vendor/explainer-video (with automatic Pillow fallback).
    """
    out_dir = Path("publish") / "assets"
    out_dir.mkdir(parents=True, exist_ok=True)
    work_dir = out_dir / f"_film_tmp_{safe_id}"
    work_dir.mkdir(parents=True, exist_ok=True)

    final_mp4 = out_dir / f"explainer_{safe_id}.mp4"
    ffmpeg_bin = imageio_ffmpeg.get_ffmpeg_exe()

    try:
        storyboard = _generate_film_storyboard(title, research_brief)
        ok = False
        if getattr(config, "FREE_TIER_MODE", False):
            print("🎞️ [Reels] Rendering via Edge TTS + Faster-Whisper + HyperFrames + FFmpeg...", flush=True)
            ok = _render_via_hyperframes(safe_id, title, storyboard, final_mp4, work_dir, ffmpeg_bin)

        if not ok:
            use_3d = os.getenv("USE_3D_EXPLAINER", "true").strip().lower() in ("1", "true", "yes")
            ok = _render_via_explainer_skill(safe_id, title, storyboard, final_mp4, work_dir, research_brief) if use_3d else False
        if not ok:
            ok = _render_via_pillow_fallback(storyboard, final_mp4, work_dir, ffmpeg_bin)

        verify = subprocess.run(
            [ffmpeg_bin, "-v", "error", "-xerror", "-i", str(final_mp4), "-map", "0:v:0", "-map", "0:a:0", "-f", "null", "-"],
            capture_output=True,
            text=True,
        )
        shutil.rmtree(work_dir, ignore_errors=True)

        if ok and final_mp4.exists() and not verify.stderr.strip():
            print(f"🎬 [ExplainerVideo] Rendered & verified MP4: publish/assets/explainer_{safe_id}.mp4", flush=True)
            return f"assets/explainer_{safe_id}.mp4"
        return None
    except Exception as e:
        print(f"⚠️ [ExplainerVideo] Video generation failed: {e}", flush=True)
        shutil.rmtree(work_dir, ignore_errors=True)
        return None
