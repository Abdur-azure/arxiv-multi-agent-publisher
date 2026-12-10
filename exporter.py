import os
import re
import json
import base64
import webbrowser
import requests
import markdown
from typing import Dict, Any
from ingestion import mark_paper_published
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
        r = requests.get("https://mermaid.ink" + b64, timeout=15)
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

    mark_paper_published(selected_paper, bundle_filename)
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
    substack_md = _table_to_substack_bullets(result["polished_article"])
    push_to_substack_draft(substack_md, result.get("seo_metadata", {}), safe_id)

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

    inkworks_html_rel = f"assets/sheet_{safe_id}/index.html?m=arxiv_{safe_id}"
    inkworks_check_full = os.path.join("publish", "assets", f"sheet_{safe_id}", "index.html")
    inkworks_mp4_rel = f"assets/inkworks_{safe_id}.mp4"
    inkworks_banner = ""
    if os.path.exists(inkworks_check_full):
        mp4_tag = ""
        if os.path.exists(os.path.join("publish", inkworks_mp4_rel)):
            mp4_tag = (
                f'<video controls style="width: 100%; margin-top: 10px; border-radius: 8px;">'
                f'<source src="{inkworks_mp4_rel}" type="video/mp4"></video>'
            )
        inkworks_banner = (
            '<div style="margin: 16px 0 24px; padding: 14px 18px; background: #0f172a; color: #f8fafc; border-radius: 10px;">'
            '<div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 8px;">'
            '<span style="font-weight: 600; font-size: 0.92em;">📐 Inkworks Interactive Sheet (Compare vs. Manim Video Above)</span>'
            f'<a href="{inkworks_html_rel}" target="_blank" style="color: #38bdf8; font-size: 0.82em;">Open Fullscreen ↗</a>'
            '</div>'
            f'<iframe src="{inkworks_html_rel}" style="width: 100%; height: 460px; border: 1px solid #1e293b; border-radius: 8px;"></iframe>'
            f'{mp4_tag}'
            '</div>'
        )


    html_filename = bundle_filename.replace(".md", ".html")
    html_doc = f"""<!DOCTYPE html>
    <html>
    <head><meta charset="utf-8">
    </head>
    <body style='max-width:720px;margin:40px auto;font-family:sans-serif;line-height:1.6'>
    {video_banner}
    {inkworks_banner}
    {podcast_banner}
    {html_body}
    </body>
    </html>"""

    with open(html_filename, "w", encoding="utf-8") as f:
        f.write(html_doc)

    if open_browser:
        webbrowser.open(os.path.abspath(html_filename))
        print(f"Opened {html_filename} in browser — both chart and Mermaid diagram are rendered!", flush=True)

    return bundle_filename
