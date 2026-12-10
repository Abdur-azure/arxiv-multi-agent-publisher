import os
import re
import ast
import json
from state import ContentPipelineState
from config import lite_llm, flash_llm, reflection_llm, pace_call, get_text_content, GateDecision
from langchain_core.messages import SystemMessage, HumanMessage, AIMessage

CLIENT_TEMPLATE = "default"  # <-- Switch client voice & audience here!
TEMPLATE_DIR = os.path.join("templates", CLIENT_TEMPLATE)


def _load_client_template():
    voice_path = os.path.join(TEMPLATE_DIR, "voice_samples.txt")
    cfg_path = os.path.join(TEMPLATE_DIR, "config.json")
    voice = open(voice_path, encoding="utf-8").read().strip() if os.path.exists(voice_path) else (
        open("voice_samples.txt", encoding="utf-8").read().strip() if os.path.exists("voice_samples.txt") else ""
    )
    cfg = json.load(open(cfg_path, encoding="utf-8")) if os.path.exists(cfg_path) else {
        "audience": "CTOs and Principal Architects",
        "publication_style": "The Pragmatic Engineer or Stratechery"
    }
    return voice, cfg


def agent_5_info_gain_filter(state: ContentPipelineState):
    pace_call()
    prompt = f"""Filter these claims. Discard generic beginner AI advice and keep ONLY
    non-trivial production insights, cost trade-offs, and architectural scar tissue.
    Claims: {state['extracted_claims']}"""
    res = flash_llm.invoke(prompt)
    text_content = get_text_content(res)
    insights = [line.strip() for line in text_content.split("\n") if line.strip()]
    return {"filtered_insights": insights}


def agent_6_skeleton_builder(state: ContentPipelineState):
    pace_call()
    prompt = f"""Create a structured Markdown outline (H1, H2, H3) organizing these AEO questions and filtered insights 
    into a high-authority international publication format (like The Pragmatic Engineer or Stratechery) for CTOs and Principal Architects.
    Follow this exact 5-part narrative arc:
    1. H1 Headline: Authoritative, insight-driven title revealing a non-obvious engineering truth (no clickbait).
    2. Section 1 (The Industry Blind Spot): Contrast common engineering assumptions against the paper's counterintuitive finding.
    3. Section 2 (Under the Hood): Explain the core architectural mechanism in plain English.
    4. Section 3 (Empirical Receipts & Where It Breaks): Present the exact benchmark wins alongside honest failure modes and trade-offs.
    5. Section 4 (The Architectural Playbook): Actionable design rules senior leaders can apply immediately, ending with a subtle forward-looking synthesis of the next unsolved bottleneck in this space.
    Questions: {state['aeo_questions']}\nInsights: {state['filtered_insights']}"""
    res = lite_llm.invoke(prompt)
    return {"article_blueprint": get_text_content(res)}

def _build_voice_few_shot_messages(voice_ref: str):
    """Converts paragraphs from voice_samples.txt into real chat turns so the LLM mimics token cadence."""
    chunks = [p.strip() for p in voice_ref.split("\n\n") if len(p.strip().split()) >= 35]
    messages = []
    for i, chunk in enumerate(chunks[:3], start=1):
        messages.append(HumanMessage(
            content=f"Write section {i} of the engineering teardown in your exact natural voice—no AI filler, no listicles, keep every number grounded."
        ))
        messages.append(AIMessage(content=chunk))
    return messages

def agent_7_prose_writer(state: ContentPipelineState):
    pace_call()
    voice_ref, cfg = _load_client_template()
    feedback = f"\nCRITICAL FACT-CHECK FIX REQUIRED: {state['gate2_feedback']}" if state.get("gate2_feedback") else ""

    system_msg = SystemMessage(content=(
        f"You are writing a plain-English engineering teardown for {cfg.get('audience', 'CTOs and Principal Architects')}.\n"
        "RULES:\n"
        "1. Every benchmark, metric, model name, and claim MUST come strictly from the SOURCE PAPER BRIEF. Never invent numbers.\n"
        "2. Match the exact sentence rhythm, blunt phrasing, contractions, and paragraph structure of your previous turns.\n"
        "3. Never use bold-colon bullets ('* **Label:**'), AI transitions ('furthermore', 'moreover', 'delve', 'crucial', 'landscape'), or code blocks.\n"
        "4. Keep all `##` H2 headings from the Blueprint and insert exactly 3 `[YOU WRITE: <1-line question>]` prompts."
        f"{feedback}"
    ))

    few_shot_turns = _build_voice_few_shot_messages(voice_ref)

    user_msg = HumanMessage(content=(
        f"Now write the complete article following this Blueprint and strictly grounded in the Source Paper Brief.\n\n"
        f"Blueprint:\n{state['article_blueprint']}\n\n"
        f"SOURCE PAPER BRIEF:\n{state['clean_transcript']}"
    ))

    res = flash_llm.invoke([system_msg, *few_shot_turns, user_msg])
    return {"draft_sections": get_text_content(res)}

def agent_8_code_injector(state: ContentPipelineState):
    pace_call()
    os.makedirs(os.path.join("publish", "assets"), exist_ok=True)
    selected_paper = state["selected_paper"]
    chart_rel_path = f"assets/chart_{selected_paper['arxiv_id'].replace('/', '_')}.png"
    chart_full_path = os.path.join("publish", chart_rel_path)

    prompt = f"""Write ONE concise Python script (max 20 lines, NO comments) using `matplotlib` (`matplotlib.use('Agg')`) to plot the key empirical numbers from the brief below and save to '{chart_full_path.replace(chr(92), "/")}' (`dpi=150, bbox_inches='tight'`). Output ONLY a single ```python``` block.

    SOURCE PAPER BRIEF:
    {state['clean_transcript']}"""

    snippet_md = flash_llm.invoke(prompt).content.strip()
    if snippet_md.startswith("```python") and not snippet_md.endswith("```"):
        snippet_md += "\n```"
    code_match = re.search(r"```python\s*(.*?)```", snippet_md, flags=re.DOTALL)

    chart_md = ""
    if code_match:
        try:
            exec(code_match.group(1), {})
            if os.path.exists(chart_full_path):
                chart_md = f"![Empirical Benchmark Chart]({chart_rel_path})\n\n"
        except Exception as e:
            print(f"  [Chart Gen Warning]: {e}", flush=True)

    body = chart_md if chart_md else f"{snippet_md}\n\n"
    return {"draft_with_code": f"{state['draft_sections']}\n\n### Empirical Benchmark Visual & Simulation\n\n{body}"}


def agent_9_tradeoff_injector(state: ContentPipelineState):
    pace_call()
    prompt = f"""Output ONLY 3 concise bullet points covering the latency, cost, and failure mode trade-offs from the brief below. 
    Do NOT include any heading or rewrite the article.
    SOURCE PAPER BRIEF: {state['clean_transcript']}"""
    tradeoffs_md = flash_llm.invoke(prompt).content
    return {"draft_with_tradeoffs": f"{state['draft_with_code']}\n\n### Architectural Trade-Offs & Failure Modes\n\n{tradeoffs_md}"}


def gatekeeper_2(state: ContentPipelineState):
    draft = state["draft_with_tradeoffs"]

    voice_text, _ = _load_client_template()
    voice_words = voice_text.lower().split()

    if any(" ".join(voice_words[i:i+6]) in draft.lower() for i in range(max(0, len(voice_words) - 5))):
        return {
            "gate2_status": "REJECT",
            "gate2_feedback": "Verbatim text leaked from voice_samples.txt! Rewrite using ONLY facts from the Source Paper Brief.",
            "gate2_retries": state.get("gate2_retries", 0) + 1
        }

    ai_slop_triggers = [
        "enterprise architectures often", "in today's", "to address these challenges",
        "as the authors point out", "subverts this assumption", "testament to", "delve"
    ]
    found_slop = [phrase for phrase in ai_slop_triggers if phrase in draft.lower()]
    if found_slop:
        return {
            "gate2_status": "REJECT",
            "gate2_feedback": f"AI-sounding filler detected ({', '.join(found_slop)}). Rewrite those openings with blunt, direct engineering verdicts.",
            "gate2_retries": state.get("gate2_retries", 0) + 1
        }

    py_blocks = re.findall(r"```python\n(.*?)```", draft, flags=re.DOTALL)
    json_blocks = re.findall(r"```json\n(.*?)```", draft, flags=re.DOTALL)

    # 1. Deterministic AST & JSON verification (0 API tokens)
    if not py_blocks and not json_blocks and "![Empirical Benchmark Chart]" not in draft:
        return {"gate2_status": "REJECT", "gate2_feedback": "Missing code or JSON block.", "gate2_retries": state.get("gate2_retries", 0) + 1}

    for block in py_blocks:
        if "..." in block or "NotImplementedError" in block:
            return {"gate2_status": "REJECT", "gate2_feedback": "Python snippet contains placeholder stubs.", "gate2_retries": state.get("gate2_retries", 0) + 1}
        try:
            ast.parse(block)
            exec_globals = {}
            exec(block, exec_globals)
        except Exception as e:
            return {"gate2_status": "REJECT", "gate2_feedback": f"Python execution error: {e}", "gate2_retries": state.get("gate2_retries", 0) + 1}

    for jblock in json_blocks:
        try:
            json.loads(jblock)
        except Exception as e:
            return {"gate2_status": "REJECT", "gate2_feedback": f"Invalid JSON syntax: {e}", "gate2_retries": state.get("gate2_retries", 0) + 1}

    # 2. LLM check for architectural trade-offs
    pace_call()
    judge = reflection_llm.with_structured_output(GateDecision)
    prose_only_draft = re.sub(r"```python.*?```", "[RUNNABLE SIMULATION CODE OMITTED]", draft, flags=re.DOTALL)
    res = judge.invoke(
        f"""You are a strict scientific fact-checker. Compare the DRAFT ARTICLE against the SOURCE PAPER BRIEF.
        REJECT immediately if the draft invents ANY number, benchmark, latency/throughput claim, or mechanism not explicitly supported by the Source Brief.
        SOURCE PAPER (FULL GROUND TRUTH):\n{state['raw_transcript'][:60000]}\n\n
        DRAFT ARTICLE:\n{prose_only_draft[:4000]}"""
    )

    return {
        "gate2_status": res.decision,
        "gate2_feedback": res.reason,
        "gate2_retries": state.get("gate2_retries", 0) + 1
    }

def route_gate_2(state: ContentPipelineState):
    if state["gate2_status"] == "PASS" or state["gate2_retries"] >= 2:
        return "agent_10_aeo_formatter"
    return "agent_7_prose_writer"
