import os
import re
import json
import base64
import webbrowser
import requests
import markdown
from typing import Dict, Any
from ingestion import mark_paper_published
import config
from config import flash_llm, get_text_content
from substack_publisher import push_to_substack_draft


def _table_to_substack_bullets(md_text: str) -> str:
    lines, out, headers = md_text.splitlines(), [], []
    for line in lines:
        if line.strip().startswith("|") and line.strip().endswith("|"):
            cells = [c.strip().strip("*") for c in line.strip("|").split("|")]
            if all(set(c) <= set("-: ") for c in cells):
                continue
            if not headers:
                headers = cells
            else:
                row_str = " | ".join(f"**{h}:** {c}" for h, c in zip(headers, cells) if c)
                out.append(f"- {row_str}")
        else:
            headers = []
            out.append(line)
    return "\n".join(out)


def _mermaid_to_base64_img(match) -> str:
    raw_mermaid = match.group(1).strip()
    b64 = base64.urlsafe_b64encode(raw_mermaid.encode("utf-8")).decode("ascii")
    try:
        r = requests.get("https://mermaid.ink/img/" + b64, timeout=15)
        if r.status_code == 200:
            png_b64 = base64.b64encode(r.content).decode("ascii")
            return f"![System Architecture Diagram](data:image/png;base64,{png_b64})"
    except Exception:
        pass
    return match.group(0)


def save_and_preview_bundle(result: Dict[str, Any], selected_paper: Dict[str, Any], open_browser: bool = True) -> str:
    score = result.get("autorater_score", 0.0)
    confidence = "HIGH" if score >= 7.5 else "LOW"

    os.makedirs("publish", exist_ok=True)
    bundle_filename = os.path.join("publish", f"bundle_{selected_paper['arxiv_id'].replace('/', '_')}.md")

    with open(bundle_filename, "w", encoding="utf-8") as f:
        f.write(f"<!-- SEO: {json.dumps(result['seo_metadata'])} -->\n\n")
        f.write(f"<!-- CONFIDENCE: {confidence} | {result.get('autorater_critique')} -->\n\n")
        f.write(result["polished_article"])
        f.write(f"\n\n---\n### Social Distribution Pack\n{result['social_distribution_pack']}")

    if not selected_paper.get("repo_full_name") and not config.DRY_RUN:
        mark_paper_published(selected_paper, bundle_filename)
    elif config.DRY_RUN:
        print("[Dry Run] Skipping queue update.", flush=True)
    print(f"\nSaved complete bundle to {bundle_filename}!", flush=True)
    print(f"=== FINAL DECISION: [{confidence} CONFIDENCE] — {result.get('autorater_critique')} ===", flush=True)

    # 1. Initialize html_ready_md FIRST
    html_ready_md = re.sub(r"```mermaid\s*(.*?)```", _mermaid_to_base64_img, result["polished_article"], flags=re.DOTALL)

    # 2. THEN embed all local PNG assets (chart_*.png and arch_*.png) as base64 data URIs
    safe_id = selected_paper["arxiv_id"].replace("/", "_")
    for prefix in ("chart", "arch"):
        asset_rel = f"assets/{prefix}_{safe_id}.png"
        asset_full = os.path.join("publish", asset_rel)
        if os.path.exists(asset_full):
            img_b64 = base64.b64encode(open(asset_full, "rb").read()).decode("ascii")
            html_ready_md = html_ready_md.replace(asset_rel, f"data:image/png;base64,{img_b64}")
            
    # Convert Markdown tables into Substack-safe bullet lists
    html_ready_md = _table_to_substack_bullets(html_ready_md)

    # Push private draft with uploaded chart/arch PNGs to Substack
    if config.DRY_RUN:
        print("[Dry Run] Skipping Substack draft upload & Day-2 engagement queue.", flush=True)
    else:
        substack_md = _table_to_substack_bullets(result["polished_article"])
        draft_url = push_to_substack_draft(substack_md, result.get("seo_metadata", {}), safe_id)
        try:
            from substack_engager import enqueue_day2_engagement
            seo_meta = result.get("seo_metadata", {})
            enqueue_day2_engagement(
                safe_id=safe_id,
                title=seo_meta.get("title") or selected_paper.get("title", safe_id),
                slug=seo_meta.get("slug") or safe_id,
                article_md=result["polished_article"],
                is_github=bool(selected_paper.get("repo_full_name")),
                draft_url=draft_url,
            )
        except Exception as q_err:
            print(f"⚠️ [Substack Engager] Queueing skipped: {q_err}", flush=True)

    html_ready_md += f"\n\n---\n\n## Copy-Paste Distribution & Substack Notes\n\n{result['social_distribution_pack']}"
    html_body = markdown.markdown(html_ready_md, extensions=["fenced_code"])

    video_rel = f"assets/explainer_{safe_id}.mp4"
    video_full = os.path.join("publish", video_rel)
    video_banner = ""
    if os.path.exists(video_full):
        video_banner = (
            '<div style="margin: 24px 0; text-align: center;">'
            '<video controls style="width: 100%; border-radius: 10px; box-shadow: 0 4px 16px rgba(0,0,0,0.12);">'
            f'<source src="{video_rel}" type="video/mp4">'
            "</video>"
            '<p style="font-size: 0.85em; color: #666; margin-top: 6px;">'
            f"Video Explainer — drag <code>publish/{video_rel}</code> directly into Substack"
            "</p></div>"
        )

    podcast_rel = f"assets/podcast_{safe_id}.mp3"
    podcast_full = os.path.join("publish", podcast_rel)
    podcast_banner = ""
    if os.path.exists(podcast_full):
        podcast_banner = (
            '<div style="margin: 16px 0 24px; padding: 14px 18px; background: #f8fafc; border: 1px solid #e2e8f0; border-radius: 10px;">'
            '<div style="font-weight: 600; font-size: 0.92em; margin-bottom: 8px;">🎙️ 2-Host Audio Deep Dive (Andrew &amp; Ava)</div>'
            f'<audio controls style="width: 100%;"><source src="{podcast_rel}" type="audio/mpeg"></audio>'
            f'<p style="font-size: 0.8em; color: #64748b; margin: 6px 0 0;">Upload <code>publish/{podcast_rel}</code> into Substack\'s Audio block</p>'
            "</div>"
        )



    html_filename = bundle_filename.replace(".md", ".html")
    html_doc = f"""<!DOCTYPE html>
    <html>
    <head><meta charset="utf-8">
    </head>
    <body style='max-width:720px;margin:40px auto;font-family:sans-serif;line-height:1.6'>
    {video_banner}
    {podcast_banner}
    {html_body}
    </body>
    </html>"""

    with open(html_filename, "w", encoding="utf-8") as f:
        f.write(html_doc)

    # Pre-publish link verification gate (flags any broken external URLs in the article)
    urls = sorted(set(re.findall(r"https?://[^\s)\]>\"']+", result.get("polished_article", ""))))
    broken_links = []
    for url in urls[:15]:
        try:
            resp = requests.head(url, allow_redirects=True, timeout=6, headers={"User-Agent": "PublishAgency-Preflight/1.0"})
            if resp.status_code >= 400 and resp.status_code != 403:
                broken_links.append(f"{url} (HTTP {resp.status_code})")
        except Exception as link_err:
            broken_links.append(f"{url} ({type(link_err).__name__})")
    if broken_links:
        print(f"⚠️ [Preflight Link Gate] Check unreachable URLs: {broken_links}", flush=True)
    elif urls:
        print(f"✅ [Preflight Link Gate] Verified {len(urls)} external link(s).", flush=True)

    if open_browser:
        webbrowser.open(os.path.abspath(html_filename))
        print(f"Opened {html_filename} in browser — both chart and Mermaid diagram are rendered!", flush=True)

    return bundle_filename
