import json
import re
from state import ContentPipelineState
from config import lite_llm, pace_call, get_text_content


def agent_10_aeo_formatter(state: ContentPipelineState):
    pace_call()
    draft = state["draft_with_tradeoffs"]
    headings = re.findall(r"^## .+$", draft, flags=re.MULTILINE)[:2]
    prompt = f"""Using ONLY facts from the article below, write a 45-to-55-word direct factual answer block for each H2 heading.
    Output ONLY valid JSON mapping each exact heading string to its answer paragraph.
    Headings: {headings}\nArticle: {draft}"""
    raw = re.sub(r"```json|```", "", lite_llm.invoke(prompt).content).strip()
    try:
        answers = json.loads(raw)
        for h, ans in answers.items():
            draft = draft.replace(h, f"{h}\n\n**{ans.strip()}**", 1)
    except Exception:
        pass
    return {"draft_aeo": draft}


def agent_11_geo_entity_tagger(state: ContentPipelineState):
    pace_call()
    prompt = f"""Extract the 5 most important technical protocols, benchmarks, or architectural terms from the article below,
    and write a 1-sentence plain-English definition for each. Output ONLY a 5-bullet Markdown list. Do NOT rewrite the article.
    Article: {state['draft_aeo'][:3000]}"""
    glossary = get_text_content(lite_llm.invoke(prompt))
    return {"draft_geo_entities": f"{state['draft_aeo']}\n\n### Core Protocols & Benchmarks Glossary\n\n{glossary}"}


def agent_12_table_builder(state: ContentPipelineState):
    pace_call()
    prompt = f"""Output ONLY a compact 4-row Markdown comparison table (using | and ---) contrasting
    the core architectural approaches in these insights. No intro or outro text.
    Insights: {state['filtered_insights']}"""
    res = lite_llm.invoke(prompt)
    table_md = get_text_content(res)
    return {"draft_with_tables": f"{state['draft_geo_entities']}\n\n### Architectural Comparison\n\n{table_md}"}


def agent_13_anchor_suggestor(state: ContentPipelineState):
    pace_call()
    selected_paper = state["selected_paper"]
    prompt = f"""List 3 authoritative technical standards, benchmarks, or frameworks mentioned in these 
    insights that should be linked as references. Output ONLY a 3-bullet Markdown list.
    Insights: {state['filtered_insights']}"""
    res = lite_llm.invoke(prompt)
    refs = get_text_content(res)
    primary_source = (
        f"- **Primary Research Paper:** [{selected_paper['title']}]({selected_paper['abs_url']}) "
        f"by {selected_paper['authors']} ({selected_paper['published_date']})\n"
        f"- **Original Source PDF:** [Download Full Paper PDF]({selected_paper['pdf_url']})"
    )
    return {
        "draft_with_anchors": f"{state['draft_with_tables']}\n\n### Technical References & Primary Source\n\n{primary_source}\n{refs}"
    }


def agent_14_seo_meta_optimizer(state: ContentPipelineState):
    pace_call()
    prompt = f"""Generate SEO metadata for this article as valid JSON with keys:
    'seo_title' (max 60 chars), 'url_slug' (kebab-case), and 'meta_description' (max 155 chars).
    Keywords: {state['seo_keywords']}\nArticle title/intro: {state['draft_with_anchors'][:1000]}"""
    res = lite_llm.invoke(prompt)
    try:
        cleaned = re.sub(r"```json|```", "", res.content).strip()
        meta = json.loads(cleaned)
    except Exception:
        meta = {"seo_title": "Token Routing & Agents as a Service", "url_slug": "token-routing-agents-as-a-service", "meta_description": "Architectural guide to token routing and AaaS."}
    return {"seo_metadata": meta}


def gatekeeper_3(state: ContentPipelineState):
    # Deterministic Python Gate (0 API Tokens!)
    text = state["draft_with_anchors"]
    has_table = "|" in text and "---" in text
    has_h2 = "## " in text
    if has_table and has_h2:
        return {"gate3_status": "PASS", "gate3_feedback": "OK", "gate3_retries": state.get("gate3_retries", 0) + 1}
    return {
        "gate3_status": "REJECT",
        "gate3_feedback": "Missing Markdown comparison table or H2 structure.",
        "gate3_retries": state.get("gate3_retries", 0) + 1
    }


def route_gate_3(state: ContentPipelineState):
    if state["gate3_status"] == "PASS" or state["gate3_retries"] >= 2:
        return "agent_15_mermaid_coder"
    return "agent_12_table_builder"
