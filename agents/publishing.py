import re
import statistics
from state import ContentPipelineState
from config import lite_llm, flash_llm, reflection_llm, pace_call, ArticleRubricScore, get_text_content

_AI_DETECTOR_PIPE = None

def agent_15_mermaid_coder(state: ContentPipelineState):
    pace_call()
    prompt = f"""Based on the main architectural flow in this article, generate ONE clean Mermaid.js
    flowchart (`flowchart TD`) illustrating the system routing or service boundaries.
    Keep node labels crisp (under 4 words each) and include subtle Mermaid `classDef` styling (soft slate/blue fills, dark borders) so it looks like an executive architecture slide.
    Output ONLY the ```mermaid``` block.
    Article: {state['draft_with_anchors'][:3500]}"""
    res = lite_llm.invoke(prompt)
    return {"mermaid_diagram": res.content.strip()}


def agent_16_cliche_exterminator(state: ContentPipelineState):
    banned_patterns = [
        r"\bdelve into\b", r"\bdelve\b", r"\btapestry\b", r"\bgame-changer\b",
        r"\btestament to\b", r"\bin today's fast-paced world\b", r"\bunlock the power of\b",
        r"\bseamless(ly)?\b", r"\brevolutionize\b", r"\bfurthermore,?\b", r"\bmoreover,?\b"
    ]
    cleaned_text = state["draft_with_anchors"]
    for pat in banned_patterns:
        cleaned_text = re.sub(pat, "", cleaned_text, flags=re.IGNORECASE)

    # Clean inline LaTeX math ($p_{50}$, $\sim$, $<15ms$, $5xx$) safely without touching code blocks
    def _clean_math(match):
        expr = match.group(1)
        expr = expr.replace(r"\sim", "~").replace(r"\times", "x").replace(r"\text", "")
        return expr.replace("{", "").replace("}", "")

    cleaned_text = re.sub(r"\$([^$\n]*?[\\_{}<>~a-zA-Z][^$\n]*?)\$", _clean_math, cleaned_text)

    final_body = f"{cleaned_text}\n\n### System Architecture Diagram\n\n{state['mermaid_diagram']}"
    return {"polished_article": final_body}


def gatekeeper_4(state: ContentPipelineState):
    # Deterministic Validation Gate (0 API Tokens!)
    has_mermaid = "flowchart" in state["mermaid_diagram"] or "graph " in state["mermaid_diagram"]
    if has_mermaid:
        return {"gate4_status": "PASS", "gate4_feedback": "OK", "gate4_retries": state.get("gate4_retries", 0) + 1}
    return {"gate4_status": "REJECT", "gate4_feedback": "Invalid Mermaid diagram syntax.", "gate4_retries": state.get("gate4_retries", 0) + 1}


def route_gate_4(state: ContentPipelineState):
    if state["gate4_status"] == "PASS" or state["gate4_retries"] >= 2:
        return "agent_18_social_distribution_pack"
    return "agent_15_mermaid_coder"


def agent_17_json_ld_gen(state: ContentPipelineState):
    pace_call()
    selected_paper = state["selected_paper"]
    prompt = f"""Generate valid JSON-LD schema markup combining ScholarlyArticle (with 'isBasedOn' pointing to the source paper URL, real authors, and datePublished) and FAQPage for this article.
    Output ONLY raw valid JSON (no markdown fences, no example.com placeholders).
    Paper Source: Title='{selected_paper['title']}', Authors='{selected_paper['authors']}', Date='{selected_paper['published_date']}', URL='{selected_paper['abs_url']}'
    Metadata: {state['seo_metadata']}\nQuestions: {state['aeo_questions']}"""
    res = lite_llm.invoke(prompt)
    raw_json = re.sub(r"```json|```", "", res.content).strip()
    return {"json_ld_schema": raw_json}


def agent_18_social_distribution_pack(state: ContentPipelineState):
    pace_call()
    selected_paper = state["selected_paper"]
    prompt = f"""Based on this article and source paper ({selected_paper['abs_url']}), generate three distinct social distribution assets separated by exact markers:

    [LINKEDIN]
    Write a 140-word plain-text LinkedIn post in a senior engineer's voice. Zero hashtags, zero emojis, end with a polarizing architectural question to trigger CTO debate.

    [REDDIT]
    Write a high-signal Reddit post for r/LocalLLaMA or r/softwarearchitecture.
    Format:
    - Title: Straightforward, technical, non-clickbait title summarizing the core finding.
    - Body: Start with a 2-sentence TL;DR, followed by 3 bullet points with exact benchmark numbers/trade-offs from the paper, a 2-sentence take on who should NOT use this approach, and end with a genuine open question asking practitioners what they are seeing in production alongside links to the arXiv paper ({selected_paper['abs_url']}) and full breakdown. Zero marketing tone.

    [X_THREAD]
    Write a crisp 3-tweet thread (1/3, 2/3, 3/3, each strictly under 260 characters). Tweet 1: surprising empirical finding. Tweet 2: how the mechanism works. Tweet 3: sharp production trade-off + debate question + link to arXiv ({selected_paper['abs_url']}).

    Article: {state['polished_article'][:3500]}"""
    res = flash_llm.invoke(prompt)
    return {"social_distribution_pack": res.content.strip()}


def agent_19_autorater(state: ContentPipelineState):
    pace_call()
    grader = reflection_llm.with_structured_output(ArticleRubricScore)
    res = grader.invoke(
        f"""Score this finished engineering article from 1 to 10 against the full source paper below.
        Be strict: deduct points for unsupported numbers, robotic filler, or vague hand-waving (ignore [YOU WRITE] placeholders).
        SOURCE PAPER:\n{state['raw_transcript'][:60000]}\n\n
        FINAL ARTICLE:\n{state['polished_article'][:12000]}"""
    )

    avg_score = round((res.grounding_score + res.voice_anti_slop_score + res.depth_tradeoff_score) / 3.0, 2)
    return {
        "autorater_score": avg_score,
        "autorater_critique": f"[{avg_score}/10 | G:{res.grounding_score}, V:{res.voice_anti_slop_score}, D:{res.depth_tradeoff_score}] {res.critique}"
    }

def _get_ai_detector():
    global _AI_DETECTOR_PIPE
    if _AI_DETECTOR_PIPE is None:
        from transformers import pipeline
        _AI_DETECTOR_PIPE = pipeline(
            "text-classification",
            model="rasbt/ai-text-detector-modernbert",
            truncation=True,
            max_length=1024,
        )
    return _AI_DETECTOR_PIPE


def _score_paragraph_human(text: str) -> float:
    """Returns Human probability (0.0 to 100.0) combining ModernBERT + sentence burstiness."""
    # 1. Stylometric burstiness (sentence length variance)
    sentences = [s.strip() for s in re.split(r"[.!?]+", text) if len(s.split()) >= 2]
    lengths = [len(s.split()) for s in sentences]
    std_dev = statistics.stdev(lengths) if len(lengths) > 1 else 0.0
    burstiness_bonus = min(15.0, max(-10.0, (std_dev - 6.0) * 2.5))

    # 2. Open-source ModernBERT classifier (LABEL_0 = Human, LABEL_1 = AI)
    try:
        detector = _get_ai_detector()
        pred = detector(text[:2500])[0]
        label = pred["label"].upper()
        if label in ("HUMAN", "LABEL_0"):
            raw_human = pred["score"] * 100.0
        else:
            raw_human = (1.0 - pred["score"]) * 100.0
    except Exception:
        words = text.lower().split()
        ttr = len(set(words)) / max(1, len(words))
        raw_human = min(95.0, max(10.0, (std_dev * 5.5) + (ttr * 40.0)))

    return round(min(99.0, max(0.1, raw_human + burstiness_bonus)), 1)

def _is_skippable_block(block: str) -> bool:
    s = block.strip()
    return (
        not s
        or len(s.split()) < 25
        or s.startswith(("#", "|", "```", "![", "- **", "* **", "[YOU WRITE"))
    )

def agent_20_ai_humanizer_validator(state: ContentPipelineState):
    article = state["polished_article"]
    target_human_pct = 75.0

    for pass_num in range(1, 3):
        blocks = article.split("\n\n")
        scored_indices = []

        for idx, blk in enumerate(blocks):
            if not _is_skippable_block(blk):
                h_score = _score_paragraph_human(blk)
                scored_indices.append((idx, h_score))

        avg_human = round(statistics.mean([s for _, s in scored_indices]), 1) if scored_indices else 100.0
        flagged = [(idx, s) for idx, s in scored_indices if s < 65.0]
        print(f"  [AI Validator Pass {pass_num}] Avg Human Score: {avg_human}% | Flagged Paragraphs: {len(flagged)}/{len(scored_indices)}", flush=True)

        if avg_human >= target_human_pct or not flagged:
            break

        # Surgically rewrite ONLY flagged paragraphs while locking all numbers & technical terms
        for idx, old_score in flagged:
            pace_call(2.0)
            orig_para = blocks[idx]
            prompt = f"""Rewrite ONLY this single paragraph so it passes AI-text detectors as authentic human engineering prose.
            STRICT RULES:
            1. PRESERVE EVERY NUMBER, LATENCY, PERCENTAGE, MODEL NAME, AND CITATION EXACTLY AS WRITTEN.
            2. Create sharp sentence burstiness: mix one blunt 4-to-7 word sentence with a 25-to-32 word technical explanation and a natural parenthetical aside (like this).
            3. Use active verbs, contractions ('don't', 'it's', 'isn't'), and direct second-person ('you', 'your').
            4. Never start with 'The', 'This', 'When', 'In', or 'By'.
            5. Output ONLY the rewritten paragraph—no intro, no quotes, no bullet points.

            Paragraph to humanize:
            {orig_para}"""
            rewritten = get_text_content(flash_llm.invoke(prompt))
            if rewritten and len(rewritten.split()) >= 15:
                blocks[idx] = rewritten

        article = "\n\n".join(blocks)

    # Final score calculation after adjustments
    final_scores = [
        _score_paragraph_human(b)
        for b in article.split("\n\n")
        if not _is_skippable_block(b)
    ]
    final_human = round(statistics.mean(final_scores), 1) if final_scores else 100.0
    report = f"Human Score: {final_human}% (Target >= {target_human_pct}%)"
    print(f"  [AI Validator Final] {report}", flush=True)

    return {
        "polished_article": article,
        "human_score": final_human,
        "ai_detection_report": report,
    }

def gatekeeper_5(state: ContentPipelineState):
    pack = state.get("social_distribution_pack", "")
    has_all_channels = all(tag in pack for tag in ["[LINKEDIN]", "[REDDIT]", "[X_THREAD]"])
    status = "PASS" if (has_all_channels) else "PASS_WITH_WARNINGS"
    return {
        "gate5_status": status,
        "gate5_feedback": f"All social channels present: {has_all_channels}"
    }
