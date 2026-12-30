import time
import json
import sys
import config
from datetime import datetime
from langgraph.graph import StateGraph, END
from config import CURRENT_AGENT, USE_CLAUDE_BLOG
from state import ContentPipelineState
import argparse
from ingestion import prepare_next_paper, reset_paper_to_pending
from github_ingestion import prepare_github_repo, mark_repo_published, reset_repo_to_pending, NoNewRepoError
from agents.extraction import (
    agent_1_transcript_cleaner,
    agent_2_claim_miner,
    agent_3_seo_mapper,
    agent_4_aeo_question_gen,
    gatekeeper_1,
    route_gate_1,
)
from agents.drafting import (
    agent_5_info_gain_filter,
    agent_6_skeleton_builder,
    agent_7_prose_writer,
    agent_8_code_injector,
    agent_9_tradeoff_injector,
    gatekeeper_2,
    route_gate_2,
)
from agents.optimization import (
    agent_10_aeo_formatter,
    agent_11_geo_entity_tagger,
    agent_12_table_builder,
    agent_13_anchor_suggestor,
    agent_14_seo_meta_optimizer,
    gatekeeper_3,
    route_gate_3,
)
from agents.publishing import (
    agent_15_mermaid_coder,
    agent_16_cliche_exterminator,
    agent_20_ai_humanizer_validator,
    gatekeeper_4,
    route_gate_4,
    agent_18_social_distribution_pack,
    agent_19_autorater,
    gatekeeper_5,
)
from exporter import save_and_preview_bundle
from agents.claude_blog_worker import gemini_claude_blog_worker


def build_graph():
    workflow = StateGraph(ContentPipelineState)

    nodes = [
        ("agent_1_transcript_cleaner", agent_1_transcript_cleaner),
        ("agent_2_claim_miner", agent_2_claim_miner),
        ("agent_3_seo_mapper", agent_3_seo_mapper),
        ("agent_4_aeo_question_gen", agent_4_aeo_question_gen),
        ("gatekeeper_1", gatekeeper_1),
        ("agent_5_info_gain_filter", agent_5_info_gain_filter),
        ("agent_6_skeleton_builder", agent_6_skeleton_builder),
        ("agent_7_prose_writer", agent_7_prose_writer),
        ("agent_8_code_injector", agent_8_code_injector),
        ("agent_9_tradeoff_injector", agent_9_tradeoff_injector),
        ("gatekeeper_2", gatekeeper_2),
        ("agent_10_aeo_formatter", agent_10_aeo_formatter),
        ("agent_11_geo_entity_tagger", agent_11_geo_entity_tagger),
        ("agent_12_table_builder", agent_12_table_builder),
        ("agent_13_anchor_suggestor", agent_13_anchor_suggestor),
        ("agent_14_seo_meta_optimizer", agent_14_seo_meta_optimizer),
        ("gatekeeper_3", gatekeeper_3),
        ("agent_15_mermaid_coder", agent_15_mermaid_coder),
        ("agent_16_cliche_exterminator", agent_16_cliche_exterminator),
        ("gatekeeper_4", gatekeeper_4),
        ("agent_18_social_distribution_pack", agent_18_social_distribution_pack),
        ("agent_20_ai_humanizer_validator", agent_20_ai_humanizer_validator),
        ("agent_19_autorater", agent_19_autorater),
        ("gatekeeper_5", gatekeeper_5),
    ]

    def _with_visibility(node_name: str, func):
        def wrapped(state):
            config.LAST_ACTIVE_AGENT = node_name
            token = CURRENT_AGENT.set(node_name)
            start_ts = datetime.now().strftime("%H:%M:%S")
            print(f"\n[{start_ts}] ▶ ENTERING NODE: {node_name}", flush=True)
            try:
                return func(state)
            finally:
                CURRENT_AGENT.reset(token)
        return wrapped

    if getattr(config, "USE_CLAUDE_BLOG", True):
        workflow.add_node("claude_blog_worker", _with_visibility("claude_blog_worker", gemini_claude_blog_worker))
        workflow.set_entry_point("claude_blog_worker")
        workflow.add_edge("claude_blog_worker", END)
        return workflow.compile()

    for name, func in nodes:
        workflow.add_node(name, _with_visibility(name, func))

    workflow.set_entry_point("agent_1_transcript_cleaner")
    workflow.add_edge("agent_1_transcript_cleaner", "agent_2_claim_miner")
    workflow.add_edge("agent_2_claim_miner", "agent_3_seo_mapper")
    workflow.add_edge("agent_3_seo_mapper", "agent_4_aeo_question_gen")
    workflow.add_edge("agent_4_aeo_question_gen", "gatekeeper_1")
    workflow.add_conditional_edges("gatekeeper_1", route_gate_1)

    workflow.add_edge("agent_5_info_gain_filter", "agent_6_skeleton_builder")
    workflow.add_edge("agent_6_skeleton_builder", "agent_7_prose_writer")
    workflow.add_edge("agent_7_prose_writer", "agent_8_code_injector")
    workflow.add_edge("agent_8_code_injector", "agent_9_tradeoff_injector")
    workflow.add_edge("agent_9_tradeoff_injector", "gatekeeper_2")
    workflow.add_conditional_edges("gatekeeper_2", route_gate_2)

    workflow.add_edge("agent_10_aeo_formatter", "agent_11_geo_entity_tagger")
    workflow.add_edge("agent_11_geo_entity_tagger", "agent_12_table_builder")
    workflow.add_edge("agent_12_table_builder", "agent_13_anchor_suggestor")
    workflow.add_edge("agent_13_anchor_suggestor", "agent_14_seo_meta_optimizer")
    workflow.add_edge("agent_14_seo_meta_optimizer", "gatekeeper_3")
    workflow.add_conditional_edges("gatekeeper_3", route_gate_3)

    workflow.add_edge("agent_15_mermaid_coder", "agent_16_cliche_exterminator")
    workflow.add_edge("agent_16_cliche_exterminator", "gatekeeper_4")
    workflow.add_conditional_edges("gatekeeper_4", route_gate_4)

    workflow.add_edge("agent_18_social_distribution_pack", "gatekeeper_5")
    workflow.add_edge("gatekeeper_5", "agent_19_autorater")
    workflow.add_edge("agent_19_autorater", END)

    return workflow.compile()


def _wc(val):
    if isinstance(val, str):
        return len(val.split())
    if isinstance(val, list):
        return sum(len(str(x).split()) for x in val)
    if isinstance(val, dict):
        return sum(len(str(v).split()) for v in val.values())
    return 0


def run_pipeline(
    mode: str = "arxiv",
    repo_slug: str | None = None,
    skip_media: bool = False,
    dry_run: bool = False,
    free_tier: bool = False,
):
    config.SKIP_MEDIA = skip_media
    config.DRY_RUN = dry_run
    if free_tier or config.FREE_TIER_MODE:
        config.configure_models(free_tier=True)

    # Day-2 Engagement Loop: post queued comments/Notes for any previously drafted post that is now live
    try:
        from substack_engager import flush_published_engagements
        flush_published_engagements(dry_run=dry_run)
    except Exception as eng_err:
        print(f"⚠️ [Substack Engager] Flush check skipped: {eng_err}", flush=True)

    selected_paper = None
    active_node = "Pre-Graph/Ingestion"

    try:
        if mode == "github":
            selected_paper, raw_notes = prepare_github_repo(repo_slug=repo_slug)
        else:
            selected_paper, raw_notes = prepare_next_paper()
        app = build_graph()

        initial_state = {"raw_transcript": raw_notes, "selected_paper": selected_paper}
        result = dict(initial_state)
        t0 = time.time()

        for event in app.stream(initial_state, stream_mode="updates"):
            for node_name, output in event.items():
                draft_keys = [
                    k for k in [
                        "polished_article", "draft_with_anchors", "draft_with_tables",
                        "draft_geo_entities", "draft_aeo", "draft_with_tradeoffs",
                        "draft_with_code", "draft_sections", "clean_transcript"
                    ] if result.get(k)
                ]
                in_words = _wc(result[draft_keys[0]]) if draft_keys else _wc(result["raw_transcript"])
                result.update(output)
                elapsed = round(time.time() - t0, 1)
                out_words = sum(_wc(v) for k, v in output.items() if not k.endswith(("_status", "_feedback", "_retries")))
                gate_info = f" -> {output[list(output.keys())[0]]} | Reason: {output.get(list(output.keys())[1], '')}" if "gatekeeper" in node_name else ""
                print(f"[{elapsed}s] Completed: {node_name} | In: {in_words} -> Out: {out_words}{gate_info}", flush=True)

        print(f"\n=== EXACT FINAL ARTICLE WORD COUNT: {_wc(result['polished_article'])} words ===", flush=True)
        print("=== SEO METADATA ===\n", json.dumps(result["seo_metadata"], indent=2))
        print("\n=== SOCIAL DISTRIBUTION PACK (LINKEDIN / REDDIT / X) ===\n", result["social_distribution_pack"])
        print("\n=== FINAL ARTICLE ===\n", result["polished_article"])
        print("\n=== X THREAD TEXT ===\n", result["x_thread_text"])

        save_and_preview_bundle(result, selected_paper, open_browser=not dry_run)
        if mode == "github" and not dry_run:
            mark_repo_published(selected_paper, f"bundle_{selected_paper['arxiv_id']}.md")
    except NoNewRepoError as msg:
        print(f"\nℹ️  {msg}", flush=True)
        sys.exit(0)
    except KeyboardInterrupt:
        print("\n\n 🛑 Pipeline interrupted by user.", flush=True)
        reset_repo_to_pending(selected_paper) if mode == "github" else reset_paper_to_pending(selected_paper)
        sys.exit(0)
    except Exception as e:
        paper_id = selected_paper["arxiv_id"] if selected_paper else "N/A"
        print("\n" + "=" * 70, flush=True)
        print(f" 🛑 PIPELINE STOPPED GRACEFULLY AT: [{config.LAST_ACTIVE_AGENT}]", flush=True)
        print(f"   Paper ID : {paper_id}", flush=True)
        print(f"   Reason   : {str(e).splitlines()[0][:200]}", flush=True)
        print("=" * 70, flush=True)
        reset_repo_to_pending(selected_paper) if mode == "github" else reset_paper_to_pending(selected_paper)
        sys.exit(1)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="PublishAgency Content Pipeline")
    parser.add_argument("--mode", choices=["arxiv", "github"], default="arxiv", help="Pipeline source mode")
    parser.add_argument("--repo", type=str, default=None, help="GitHub repo slug (owner/name) or URL when --mode github")
    parser.add_argument("--skip-media", action="store_true", help="Skip explainer video and podcast generation")
    parser.add_argument("--dry-run", action="store_true", help="Skip Substack draft upload, queue updates, and auto-opening browser")
    parser.add_argument("--reels", action="store_true", help="Reels mode: top free Gemini API models + Edge TTS + Whisper + HyperFrames + FFmpeg")
    args = parser.parse_args()
    run_pipeline(
        mode=args.mode,
        repo_slug=args.repo,
        skip_media=args.skip_media,
        dry_run=args.dry_run,
        free_tier=args.reels,
    )

