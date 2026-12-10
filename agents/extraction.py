import json
import re
import time
from datetime import datetime
from state import ContentPipelineState
from config import lite_llm, pace_call, get_text_content, GateDecision


def agent_1_transcript_cleaner(state: ContentPipelineState):
    pace_call()
    prompt = f"""Distill this research paper into a clear, plain-English 1200-word technical brief
    for CTOs and Senior Architects. Preserve the paper title, authors, arXiv URL, core problem,
    proposed mechanism, exact experimental benchmark numbers, and explicit limitations.
    Explicitly list 'Not reported in paper' for any metric (such as latency, dollar cost, or hardware) that the authors did not measure.
    Paper text: {state['raw_transcript']}"""
    res = lite_llm.invoke(prompt)
    return {"clean_transcript": get_text_content(res)}

def agent_2_claim_miner(state: ContentPipelineState):
    pace_call()
    feedback = f"\nFix previous issue: {state['gate1_feedback']}" if state.get("gate1_feedback") else ""
    prompt = f"""Extract ONLY concrete architectural claims, failure modes, latency numbers,
    or cost trade-offs from the text below. Output a numbered list of atomic claims.{feedback}
    Text: {state['clean_transcript']}"""
    res = lite_llm.invoke(prompt)
    text_content = get_text_content(res)
    claims = [line.strip() for line in text_content.split("\n") if line.strip()]
    return {"extracted_claims": claims}


def agent_3_seo_mapper(state: ContentPipelineState):
    pace_call()
    prompt = f"""Based on these claims, output a valid JSON object with keys:
    'primary_keyword' (str), 'long_tail_keywords' (list of 5 str), and 'search_intent' (str).
    Claims: {state['extracted_claims']}"""
    res = lite_llm.invoke(prompt)
    text_content = get_text_content(res)
    try:
        cleaned = re.sub(r"```json|```", "", text_content).strip()
        kw_data = json.loads(cleaned)
    except Exception:
        kw_data = {"primary_keyword": "token routing llm", "long_tail_keywords": [], "search_intent": "architectural"}
    return {"seo_keywords": kw_data}


def agent_4_aeo_question_gen(state: ContentPipelineState):
    pace_call()
    prompt = f"""Convert these technical claims into 6 exact natural-language H2 questions
    that CTOs and Staff Engineers type into Google, ChatGPT, Anthropic, Grok and Perplexity. Output one question per line.
    Claims: {state['extracted_claims']}"""
    res = lite_llm.invoke(prompt)
    text_content = get_text_content(res)
    questions = [line.strip("- 0123456789.") for line in text_content.split("\n") if "?" in line]
    return {"aeo_questions": questions}


def gatekeeper_1(state: ContentPipelineState):
    pace_call()
    judge = lite_llm.with_structured_output(GateDecision)
    res = judge.invoke(
        f"Check if there are at least 4 concrete technical claims and at least 4 natural developer questions.\n"
        f"Claims: {state['extracted_claims']}\nQuestions: {state['aeo_questions']}"
    )
    return {
        "gate1_status": res.decision,
        "gate1_feedback": res.reason,
        "gate1_retries": state.get("gate1_retries", 0) + 1
    }


def route_gate_1(state: ContentPipelineState):
    if state["gate1_status"] == "PASS" or state["gate1_retries"] >= 2:
        return "agent_5_info_gain_filter"
    return "agent_2_claim_miner"
