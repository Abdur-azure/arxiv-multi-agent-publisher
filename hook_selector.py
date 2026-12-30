"""
Structurizes viral hook markdown libraries into categorized rhetorical archetypes
and ranks the top 3 templates for any article, X post, or Substack Note/comment.
"""

import json
import re
from pathlib import Path
from config import lite_llm, get_text_content

HOOKS_DIR = Path("skills") / "viral_hooks"
INDEX_PATH = HOOKS_DIR / "hooks_index.json"

# Maps raw markdown headings from both libraries into unified rhetorical archetypes
CATEGORY_TO_ARCHETYPE: dict[str, str] = {
    "playbooks & systems": "systems_playbook",
    "tools & workflows": "systems_playbook",
    "step-by-step guides": "step_by_step_how_to",
    "step-by-step how-tos": "step_by_step_how_to",
    "frameworks & breakdowns": "framework_breakdown",
    "lists & frameworks": "framework_breakdown",
    "lists, rules & habits": "framework_breakdown",
    "results & proof": "proof_and_metrics",
    "exact numbers & receipts": "proof_and_metrics",
    "contrarian & hot takes": "contrarian_reframe",
    "contrarian & unpopular takes": "contrarian_reframe",
    "bold predictions & shifts": "contrarian_reframe",
    "curiosity & psychology": "curiosity_gap",
    "curiosity gaps": "curiosity_gap",
    "nobody talks about secrets": "curiosity_gap",
    "mistakes & mindset": "failure_and_mistakes",
    "expensive mistakes": "failure_and_mistakes",
    "hard-won lessons": "failure_and_mistakes",
    "comparisons & before/after": "before_after_contrast",
    "questions that start debates": "debate_question",
    "callouts & pattern interrupts": "punchy_pattern_interrupt",
    "short punchy openers": "punchy_pattern_interrupt",
    "behind-the-scenes & case studies": "case_study_breakdown",
    "transformation stories": "case_study_breakdown",
    "turning points": "case_study_breakdown",
    "authority & borrowed credibility": "authority_insight",
    "money, career & life": "career_and_leverage",
    "advice to your younger self": "career_and_leverage",
    "relatable struggles & pov": "relatable_pov",
}

def _classify_slots(template: str) -> dict:
    low = template.lower()
    return {
        "needs_numbers": any(k in low for k in ("[number]", "[amount]", "[percent]", "[$", "[impressions]", "[followers]")),
        "needs_comparison": any(k in low for k in ("vs.", "vs ", "instead of", "not that", "[old", "[new", "[a]", "[b]")),
        "needs_system": any(k in low for k in ("[system]", "[tool]", "[workflow]", "[framework]", "[method]", "[platform]")),
        "needs_mistake": any(k in low for k in ("mistake", "wrong", "fail", "cost me", "warning", "stop ")),
        "is_question": "?" in template,
        "word_count": len(template.split()),
    }

def build_structured_index(force_rebuild: bool = False) -> dict:
    """Parses all .md files in skills/viral_hooks/ into a categorized JSON index."""
    if INDEX_PATH.exists() and not force_rebuild:
        try:
            return json.loads(INDEX_PATH.read_text(encoding="utf-8"))
        except Exception:
            pass

    HOOKS_DIR.mkdir(parents=True, exist_ok=True)
    md_files = sorted(HOOKS_DIR.glob("*.md"))
    by_archetype: dict[str, list[dict]] = {}
    total = 0

    for md_file in md_files:
        raw_cat = "general"
        archetype = "punchy_pattern_interrupt"
        for line in md_file.read_text(encoding="utf-8").splitlines():
            h_match = re.match(r"^##\s+(?:\d+\.\s+)?(.+?)(?:\s*\(\d+[–-]\d+\))?\s*$", line.strip())
            if h_match:
                raw_cat = h_match.group(1).strip()
                archetype = CATEGORY_TO_ARCHETYPE.get(raw_cat.lower(), "punchy_pattern_interrupt")
                continue

            t_match = re.match(r"^-\s+`(\d+)`\s+(.+)$", line.strip())
            if t_match:
                hook_id = f"{md_file.stem}:{t_match.group(1)}"
                tmpl = t_match.group(2).strip()
                entry = {
                    "id": hook_id,
                    "archetype": archetype,
                    "source_category": raw_cat,
                    "template": tmpl,
                    "slots": _classify_slots(tmpl),
                }
                by_archetype.setdefault(archetype, []).append(entry)
                total += 1

    index_data = {
        "total_hooks": total,
        "archetypes": {k: len(v) for k, v in by_archetype.items()},
        "hooks": by_archetype,
    }
    if total > 0:
        INDEX_PATH.write_text(json.dumps(index_data, indent=2, ensure_ascii=False), encoding="utf-8")
    return index_data

def _detect_article_signals(title: str, brief_or_article: str) -> dict:
    blob = f"{title}\n{brief_or_article[:3500]}".lower()
    return {
        "has_numbers": bool(re.search(r"\b\d+(?:\.\d+)?\s*(?:%|x|ms|s|k|m|episodes|steps)\b", blob)),
        "has_failures": any(k in blob for k in ("fail", "break", "bottleneck", "mistake", "wrong", "trap", "ceiling", "degrade")),
        "has_system": any(k in blob for k in ("architecture", "pipeline", "framework", "gate", "algorithm", "repo", "workflow")),
        "has_comparison": any(k in blob for k in ("vs", "baseline", "outperform", "instead of", "compared to", "triples", "cuts")),
    }

def select_top_hooks(
    title: str,
    summary: str,
    channel: str = "x_post",
    allowed_archetypes: list[str] | None = None,
    top_k: int = 3,
) -> list[dict]:
    """
    Ranks and returns the top 3 rhetorically matched hook templates for the given content.
    channel: 'x_post' | 'substack_note' | 'substack_comment'
    """
    index_data = build_structured_index()
    hooks_map: dict[str, list[dict]] = index_data.get("hooks", {})
    if not hooks_map:
        return []

    signals = _detect_article_signals(title, summary)
    candidates: list[tuple[int, dict]] = []

    for arch, items in hooks_map.items():
        if allowed_archetypes and arch not in allowed_archetypes:
            continue
        for item in items:
            slots = item["slots"]
            score = 0
            if signals["has_numbers"] and slots["needs_numbers"]:
                score += 3
            if signals["has_failures"] and slots["needs_mistake"]:
                score += 3
            if signals["has_system"] and slots["needs_system"]:
                score += 2
            if signals["has_comparison"] and slots["needs_comparison"]:
                score += 3
            if channel == "substack_comment" and (slots["is_question"] or arch in ("contrarian_reframe", "curiosity_gap", "authority_insight")):
                score += 3
            if 7 <= slots["word_count"] <= 18:
                score += 2
            # Diverse deterministic tie-breaker across files/IDs
            score += (sum(ord(c) for c in item["id"]) % 3)
            candidates.append((score, item))

    candidates.sort(key=lambda x: x[0], reverse=True)
    shortlist = [c[1] for c in candidates[:24]]
    if not shortlist:
        return []

    rerank_prompt = f"""You are a rhetorical editor selecting the {top_k} highest-converting hook templates for a {channel}.

CONTENT TITLE: {title}
CORE THESIS & DATA:
{summary[:1800]}

CANDIDATE TEMPLATES (24 pre-filtered hooks):
{json.dumps([{"id": h["id"], "archetype": h["archetype"], "template": h["template"]} for h in shortlist], ensure_ascii=False)}

Pick the EXACT {top_k} templates that fit the rhetorical angle, real metrics, and audience psychology of this piece best (choose 3 DISTINCT archetypes for variety).
Return ONLY valid JSON:
[
  {{
    "id": "template id",
    "archetype": "archetype name",
    "template": "exact template text",
    "rhetorical_fit": "1-sentence reason why this structure fits the thesis"
  }}
]
"""
    try:
        raw = get_text_content(lite_llm.invoke(rerank_prompt)).strip()
        raw = re.sub(r"^```(?:json)?|```$", "", raw, flags=re.MULTILINE).strip()
        picked = json.loads(raw)
        if isinstance(picked, list) and picked:
            return picked[:top_k]
    except Exception:
        pass

    return shortlist[:top_k]

if __name__ == "__main__":
    idx = build_structured_index(force_rebuild=True)
    print(f"Indexed {idx['total_hooks']} hooks across {len(idx['archetypes'])} archetypes:", idx["archetypes"])
