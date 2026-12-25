from typing import TypedDict, List, Dict, Any

class ContentPipelineState(TypedDict):
    # Input & Paper Metadata
    raw_transcript: str
    selected_paper: Dict[str, Any]

    # Phase 1: Extraction & Search Mapping
    clean_transcript: str
    extracted_claims: List[str]
    seo_keywords: Dict[str, object]
    aeo_questions: List[str]
    gate1_status: str
    gate1_feedback: str
    gate1_retries: int

    # Phase 2: Architecture & Drafting
    filtered_insights: List[str]
    article_blueprint: str
    draft_sections: str
    draft_with_code: str
    draft_with_tradeoffs: str
    gate2_status: str
    gate2_feedback: str
    gate2_retries: int

    # Phase 3: SEO, AEO & GEO Optimization
    draft_aeo: str
    draft_geo_entities: str
    draft_with_tables: str
    draft_with_anchors: str
    seo_metadata: Dict[str, str]
    gate3_status: str
    gate3_feedback: str
    gate3_retries: int

    # Phase 4: Visuals & De-AI Polish
    mermaid_diagram: str
    polished_article: str
    gate4_status: str
    gate4_feedback: str
    gate4_retries: int

    # Phase 5: Packaging & Inbound Distribution
    json_ld_schema: str
    social_distribution_pack: str
    gate5_status: str
    gate5_feedback: str
    autorater_score: float
    autorater_critique: str    
    human_score: float
    ai_detection_report: str
    x_thread_text: str
    x_reply_to_id: str
    x_published_ids: List[str]
    x_reply_actions: List[Dict[str, Any]]

    


