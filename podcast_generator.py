import asyncio
import json
import re
import shutil
import subprocess
from pathlib import Path

import edge_tts
import imageio_ffmpeg
import config
from config import lite_llm, flash_llm, get_text_content

HOST_A_VOICE = "en-US-AndrewNeural"  # Skeptical Staff Engineer
HOST_B_VOICE = "en-US-AvaNeural"     # Lead AI Researcher


def _write_podcast_srt(mp3_path: Path, srt_path: Path) -> None:
    """Generates a timestamped SRT transcript for the podcast via faster-whisper when available."""
    try:
        from faster_whisper import WhisperModel
    except ImportError:
        return

    try:
        model = WhisperModel("base.en", device="cpu", compute_type="int8")
        segments, _ = model.transcribe(str(mp3_path))
        lines = []
        for idx, seg in enumerate(segments, start=1):
            def _ts(s: float) -> str:
                ms = int(round(max(0.0, s) * 1000))
                h, r = divmod(ms, 3_600_000)
                m, r = divmod(r, 60_000)
                sec, mil = divmod(r, 1000)
                return f"{h:02d}:{m:02d}:{sec:02d},{mil:03d}"

            txt = seg.text.strip()
            if txt:
                lines.append(f"{idx}\n{_ts(seg.start)} --> {_ts(seg.end)}\n{txt}\n")
        if lines:
            srt_path.write_text("\n".join(lines), encoding="utf-8")
    except Exception:
        pass


def _generate_dialogue(title: str, research_brief: str) -> list[dict[str, str]]:
    """Generates a punchy 8-turn (90–120s) two-host engineering debate using 1 LLM call."""
    prompt = f"""Write a fast-paced, natural 8-turn podcast dialogue (90 to 120 seconds when spoken) between two AI practitioners discussing this paper:
- "Andrew": Skeptical Staff Infrastructure Engineer (asks about latency, memory overhead, GPU cost, and real-world failure modes).
- "Ava": Applied AI Researcher (explains the core mechanism clearly with exact numbers from the brief).

PAPER TITLE: {title}
RESEARCH BRIEF:
{research_brief[:4000]}

STRICT RULES:
1. Return ONLY a valid JSON array of 8 objects with keys "speaker" ("Andrew" or "Ava") and "line" (25 to 40 words each).
2. Alternate speakers starting with "Andrew".
3. Use natural spoken rhythm (short reactions like "Right, but here's the catch—" or "Exactly, and the numbers back that up:"), NO markdown, NO LaTeX symbols, and NO bullet points.
"""
    writer_client = flash_llm if getattr(config, "FREE_TIER_MODE", False) else lite_llm
    raw = get_text_content(writer_client.invoke(prompt)).strip()

    raw = re.sub(r"^```(?:json)?|```$", "", raw, flags=re.MULTILINE).strip()
    try:
        turns = json.loads(raw)
        if isinstance(turns, list) and len(turns) >= 4:
            cleaned = []
            for t in turns[:10]:
                spk = "Ava" if str(t.get("speaker", "")).strip().lower() == "ava" else "Andrew"
                line = str(t.get("line", "")).strip()
                if line:
                    cleaned.append({"speaker": spk, "line": line})
            if len(cleaned) >= 4:
                return cleaned
    except Exception:
        pass

    return [
        {"speaker": "Andrew", "line": f"Welcome back. Today we're digging into {title}. On paper it sounds promising, but where does the real bottleneck live?"},
        {"speaker": "Ava", "line": "The core bottleneck is unnecessary compute and memory movement during inference, which this architecture cuts down directly."},
        {"speaker": "Andrew", "line": "Okay, but does that speedup hold up under production load without hurting accuracy?"},
        {"speaker": "Ava", "line": "Across the reported benchmarks, it preserves baseline quality while delivering measurable latency and throughput gains."},
    ]


async def _render_turn(speaker: str, text: str, out_mp3: Path) -> None:
    voice = HOST_B_VOICE if speaker == "Ava" else HOST_A_VOICE
    rate = "+6%" if speaker == "Ava" else "+3%"
    communicate = edge_tts.Communicate(text, voice, rate=rate)
    await communicate.save(str(out_mp3))


def generate_podcast_episode(safe_id: str, title: str, research_brief: str) -> str | None:
    """
    Generates a two-host MP3 podcast breakdown inside publish/assets/podcast_<safe_id>.mp3.
    Returns 'assets/podcast_<safe_id>.mp3' on success, or None on failure.
    """
    out_dir = Path("publish") / "assets"
    out_dir.mkdir(parents=True, exist_ok=True)
    work_dir = out_dir / f"_pod_tmp_{safe_id}"
    work_dir.mkdir(parents=True, exist_ok=True)

    final_mp3 = out_dir / f"podcast_{safe_id}.mp3"
    ffmpeg_bin = imageio_ffmpeg.get_ffmpeg_exe()

    try:
        dialogue = _generate_dialogue(title, research_brief)
        turn_files: list[Path] = []

        for idx, turn in enumerate(dialogue):
            part_path = work_dir / f"turn_{idx:02d}.mp3"
            asyncio.run(_render_turn(turn["speaker"], turn["line"], part_path))
            if part_path.exists():
                turn_files.append(part_path)

        if not turn_files:
            return None

                # Generate a 220ms stereo silence clip for natural speaker turn pacing
        pause_mp3 = work_dir / "pause.mp3"
        subprocess.run(
            [
                ffmpeg_bin,
                "-y",
                "-f",
                "lavfi",
                "-i",
                "anullsrc=r=24000:cl=mono",
                "-t",
                "0.22",
                "-c:a",
                "libmp3lame",
                "-b:a",
                "128k",
                str(pause_mp3),
            ],
            capture_output=True,
        )

        interleaved: list[Path] = []
        for i, p in enumerate(turn_files):
            interleaved.append(p)
            if i < len(turn_files) - 1 and pause_mp3.exists():
                interleaved.append(pause_mp3)

        concat_list = work_dir / "pod_list.txt"
        concat_list.write_text(
            "\n".join(f"file '{p.resolve().as_posix()}'" for p in interleaved),
            encoding="utf-8",
        )

        # Normalize to -16 LUFS broadcast standard and encode uniform stereo 128kbps MP3
        audio_filters = ["-af", "loudnorm=I=-16:TP=-1.5:LRA=11"] if getattr(config, "FREE_TIER_MODE", False) else []
        subprocess.run(
            [
                ffmpeg_bin,
                "-y",
                "-f",
                "concat",
                "-safe",
                "0",
                "-i",
                str(concat_list),
                *audio_filters,
                "-ac",
                "2",
                "-ar",
                "44100",
                "-c:a",
                "libmp3lame",
                "-b:a",
                "128k",
                str(final_mp3),
            ],
            capture_output=True,
        )

        if final_mp3.exists():
            if getattr(config, "FREE_TIER_MODE", False):
                _write_podcast_srt(final_mp3, out_dir / f"podcast_{safe_id}.srt")
            shutil.rmtree(work_dir, ignore_errors=True)
            print(f"🎙️ [Podcast] Generated 2-host audio episode: publish/assets/podcast_{safe_id}.mp3", flush=True)
            return f"assets/podcast_{safe_id}.mp3"
        return None
    except Exception as e:
        print(f"⚠️ [Podcast] Generation skipped due to error: {e}", flush=True)
        return None
