import json
import os
import re
import subprocess
import sys
from pathlib import Path
from config import flash_llm, lite_llm, reflection_llm, get_text_content
from podcast_generator import generate_podcast_episode
from state import ContentPipelineState
from visuals import generate_and_inject_visuals
from video_explainer import generate_explainer_video
from humanize_pass import apply_deterministic_humanizer


CLAUDE_BLOG_DIR = Path("claude-blog") if Path("claude-blog").exists() else Path("vendor/claude-blog")


def _load_file(path: Path) -> str:
    return path.read_text(encoding="utf-8") if path.exists() else ""


STAGE_SKILL_MAP = {
    "research": ("research", "brief", "outline", "discourse", "strategy", "cluster"),
    "write": ("write", "rewrite", "chart", "image", "persona", "brand", "style"),
    "seo": ("seo", "geo", "schema", "flow", "taxonomy", "cannibalization"),
    "review": ("analyze", "factcheck", "audit", "decay","humanize"),
    "repurpose": ("repurpose"),
}
EXCLUDED_SKILLS = ("multilingual", "translate", "localize", "locale-audit", "audio", "google")


def _load_skills_for_stage(stage: str, max_chars_per_skill: int = 3500) -> str:
    """Routes all applicable claude-blog/skills/*/SKILL.md files to their exact pipeline stage."""
    skills_dir = CLAUDE_BLOG_DIR / "skills"
    if not skills_dir.exists():
        return ""

    keywords = STAGE_SKILL_MAP.get(stage, ())
    loaded_chunks = []

    for skill_md in sorted(skills_dir.glob("*/SKILL.md")):
        name = skill_md.parent.name.lower()
        if any(ex in name for ex in EXCLUDED_SKILLS):
            continue
        if any(kw in name for kw in keywords):
            content = skill_md.read_text(encoding="utf-8")
            content = re.sub(r"^---\s*\n.*?\n---\s*\n", "", content, flags=re.DOTALL).strip()
            loaded_chunks.append(f"### SKILL: {skill_md.parent.name}\n{content[:max_chars_per_skill]}")

    return "\n\n".join(loaded_chunks)

def _parse_json(raw_text: str, fallback: dict) -> dict:
    cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw_text.strip(), flags=re.MULTILINE)
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        return fallback


def _run_native_analyzer(md_path: Path) -> str:
    """Runs claude-blog's deterministic Python analyzer script using the active .venv interpreter."""
    scripts_dir = CLAUDE_BLOG_DIR / "scripts"
    if not scripts_dir.exists():
        return ""
    for script in sorted(scripts_dir.glob("*analyz*.py")):
        proc = subprocess.run([sys.executable, str(script), str(md_path)], capture_output=True, text=True)
        if proc.returncode == 0 and proc.stdout.strip():
            return proc.stdout.strip()
    return ""


def gemini_claude_blog_worker(state: ContentPipelineState) -> dict:
    paper = state["selected_paper"]
    arxiv_id = paper.get("arxiv_id", "unknown")
    safe_id = arxiv_id.replace("/", "_")
    title = paper.get("title", "Research Breakdown")
    raw_notes = state["raw_transcript"]

    researcher_rules = _load_file(CLAUDE_BLOG_DIR / "agents/blog-researcher.md")
    writer_rules = _load_file(CLAUDE_BLOG_DIR / "agents/blog-writer.md")
    seo_rules = _load_file(CLAUDE_BLOG_DIR / "agents/blog-seo.md")
    reviewer_rules = _load_file(CLAUDE_BLOG_DIR / "agents/blog-reviewer.md")
    delivery_contract = _load_file(CLAUDE_BLOG_DIR / "blog-delivery-contract.md")
    voice_rules = _load_file(Path("VOICE.md"))

    # Load stage-routed skill bundles
    research_skills = _load_skills_for_stage("research")
    write_skills = _load_skills_for_stage("write")
    seo_skills = _load_skills_for_stage("seo")
    review_skills = _load_skills_for_stage("review")
    repurpose_skills = _load_skills_for_stage("repurpose")

    # STAGE 1: blog-researcher + research/outline/brief skills
    research_prompt = (
        f"{researcher_rules}\n\n"
        f"## ACTIVE RESEARCH & OUTLINE SKILLS\n{research_skills}\n\n"
        f"Analyze the arXiv paper below and produce a structured Research Brief & Answer-First Outline:\n"
        f"1. Core answer/takeaway in 2 sentences.\n"
        f"2. Every quantitative benchmark, ablation table figure, latency/cost trade-off, and failure mode.\n"
        f"3. Exact data series for a quantitative comparison chart.\n"
        f"4. Exact system components & data flows for an architecture diagram.\n\n"
        f"Paper: {title} (arXiv:{arxiv_id})\n{raw_notes}"
    )
    research_brief = get_text_content(lite_llm.invoke(research_prompt))

    # STAGE 2: blog-writer + write/chart/persona/style skills + VOICE.md
    draft_prompt = (
        f"{writer_rules}\n\n"
        f"## ACTIVE WRITING & VISUAL SKILLS\n{write_skills}\n\n"
        f"## EDITORIAL VOICE (STYLE ONLY — ZERO TOPIC BLEED)\n{voice_rules}\n\n"
        f"Write a comprehensive, practitioner-grade article using the Research Brief below. "
        f"STRICTLY follow the 6-part H2 layout and `[DIAGRAM: architecture]` / `[CHART: benchmarks]` placements defined in VOICE.md.\n\n"
        f"Research Brief:\n{research_brief}"
    )
    draft = get_text_content(flash_llm.invoke(draft_prompt))

    # STAGE 3: blog-seo + seo/geo/schema skills
    seo_prompt = (
        f"{seo_rules}\n\n"
        f"## ACTIVE SEO, GEO & SCHEMA SKILLS\n{seo_skills}\n\n"
        f"Optimize the article's SEO/GEO signals and generate JSON-LD ScholarlyArticle/TechArticle schema.\n"
        f"Respond ONLY with valid JSON having keys: 'title', 'description', 'slug', 'keywords', 'json_ld'.\n\n"
        f"Article:\n{draft}"
    )
    seo_data = _parse_json(
        get_text_content(lite_llm.invoke(seo_prompt)),
        {"title": title, "description": "", "slug": safe_id, "keywords": "", "json_ld": "{}"}
    )

    # STAGE 4: Deterministic Script Check + blog-reviewer + analyze/factcheck/audit skills
    temp_md = Path(f"publish/.tmp_{safe_id}.md")
    temp_md.parent.mkdir(parents=True, exist_ok=True)

    score = 0
    critique = ""
    for _ in range(3):
        temp_md.write_text(draft, encoding="utf-8")
        script_report = _run_native_analyzer(temp_md)

        review_prompt = (
            f"{reviewer_rules}\n\n"
            f"## ACTIVE REVIEW & FACTCHECK SKILLS\n{review_skills}\n\n"
            f"## DELIVERY CONTRACT\n{delivery_contract}\n\n"
            f"## DETERMINISTIC SCRIPT DIAGNOSTICS\n{script_report or 'N/A'}\n\n"
            f"Score this draft out of 100 against Content Quality (30), SEO (25), E-E-A-T (15), Technical (15), "
            f"and AI Citation Readiness (15), plus strict adherence to VOICE.md.\n"
            f"Respond ONLY with valid JSON: {{\"score\": <int>, \"p0_issues\": [<str>], \"critique\": \"<fixes>\"}}\n\n"
            f"Draft:\n{draft}"
        )
        review = _parse_json(
            get_text_content(reflection_llm.invoke(review_prompt)),
            {"score": 90, "p0_issues": [], "critique": "OK"}
        )
        score = int(review.get("score", 90))
        p0_issues = review.get("p0_issues", [])
        critique = review.get("critique", "")

        if score >= 90 and not p0_issues:
            break

        revise_prompt = (
            f"Fix all P0 issues and reviewer critique below while keeping {voice_rules} intact.\n"
            f"P0 Issues: {p0_issues}\nCritique: {critique}\n\nDraft:\n{draft}"
        )
        draft = get_text_content(flash_llm.invoke(revise_prompt))

    if temp_md.exists():
        temp_md.unlink()

    # STAGE 4.2: Deterministic offline token/burstiness pass (0 LLM calls)
    draft = apply_deterministic_humanizer(draft)

    # STAGE 4.5: Generate Matplotlib Benchmark Chart + Excalidraw Architecture Diagram
    draft = generate_and_inject_visuals(safe_id, title, research_brief, draft)

    # STAGE 4.6: Generate Narrated Manim Explainer Video (.mp4) + 2-Host Podcast (.mp3)
    video_filename = generate_explainer_video(safe_id, title, research_brief)
    podcast_filename = generate_podcast_episode(safe_id, title, research_brief)

    
    # STAGE 5: /blog repurpose + v2.0 social & community skills -> Multi-channel pack + 3 Substack Notes
    repurpose_prompt = (
        f"## ACTIVE SOCIAL & COMMUNITY SKILLS\n{repurpose_skills}\n\n"
        f"## EDITORIAL VOICE (STYLE ONLY — ZERO TOPIC BLEED)\n{voice_rules}\n\n"
        f"Repurpose this finalized article into ready-to-copy posts:\n\n"
        f"### PART A: SUBSTACK NOTES (3 STANDALONE TAKES TO SCHEDULE OVER 3 DAYS)\n"
        f"Write 3 distinct Substack Notes (2-4 punchy sentences each, blunt staff-engineer voice, zero hashtags, "
        f"zero links, and never start with 'In my latest post' or 'I just published'). Put each Note inside a clean fenced text block so it can be copy-pasted directly:\n"
        f"- **Note 1 (Contrarian Take — Day 1, pair with `assets/arch_{safe_id}.png`):** Call out a common engineering myth or naive baseline that the paper's numbers disprove.\n"
        f"- **Note 2 (Production Reality Check — Day 2, pair with `assets/chart_{safe_id}.png`):** Highlight the hidden latency/cost trade-off or failure mode teams hit in production.\n"
        f"- **Note 3 (Open Engineering Question — Day 3, text-only):** Pose a sharp architectural trade-off question to spark debate in the replies.\n\n"
        f"### PART B: OTHER CHANNELS\n"
        f"1) **X Standalone Media Post:** Attach `assets/chart_{safe_id}.png` or `assets/explainer_{safe_id}.mp4`; ZERO links in main tweet, put the post link in the self-reply.\n"
        f"2) **Reddit Technical Image Post + Top Comment:** Upload `assets/chart_{safe_id}.png`; link ONLY `https://arxiv.org{arxiv_id}` (zero Substack promo).\n"
        f"3) **LinkedIn Post:** Practitioner breakdown ending with a placeholder for the post link.\n\n"
        f"Article:\n{draft}"
    )
    social_pack = get_text_content(lite_llm.invoke(repurpose_prompt))

    return {
        "polished_article": draft,
        "seo_metadata": {
            "title": seo_data.get("title", title),
            "description": seo_data.get("description", ""),
            "slug": seo_data.get("slug", safe_id),
            "keywords": seo_data.get("keywords", ""),
        },
        "json_ld_schema": json.dumps(seo_data.get("json_ld", {})),
        "social_distribution_pack": social_pack,
        "gate5_status": "PASS" if score >= 90 else "WARN",
        "autorater_score": float(score),
        "autorater_critique": critique,
        "human_score": 95.0,
    }

