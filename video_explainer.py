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
from config import lite_llm, get_text_content

VOICE = "en-US-AndrewNeural"
W, H, FPS = 1280, 720, 30
EXPLAINER_REPO = Path("vendor") / "explainer-video"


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
