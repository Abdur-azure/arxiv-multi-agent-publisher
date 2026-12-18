import os
import re
from substack import Api
from substack.post import Post

def _clean_article_for_substack(md_text: str) -> str:
    """Strips only the leading YAML frontmatter block, inline SVGs, and dead relative links."""
    md_text = re.sub(r"\A---\s*\ntitle:.*?\n---\s*\n", "", md_text.strip(), flags=re.DOTALL)
    md_text = re.sub(r"!\[[^\]]*\]\(data:image/svg\+xml[^)]*\)\s*", "", md_text)
    md_text = re.sub(r"(?m)^\[[^\]]+\]\(/[^)]+\)\s*$", "", md_text)
    md_text = re.sub(r"(!\[[^\]]*\]\(assets/[^)]+\))", r"\n\n\1\n\n", md_text)
    return re.sub(r"\n{3,}", "\n\n", md_text).strip()


def push_to_substack_draft(
    md_article: str,
    seo_metadata: dict,
    safe_id: str,
) -> str | None:
    """
    Uploads local chart/arch PNGs to Substack CDN and creates an unpublished draft.
    Returns the draft edit URL on success, or None if Substack credentials are not set.
    """
    pub_url = os.getenv("SUBSTACK_PUBLICATION_URL", "").strip().rstrip("/")
    connect_sid = os.getenv("SUBSTACK_CONNECT_SID", "").strip()

    if not pub_url or not connect_sid:
        print("[Substack] Skipping draft upload (SUBSTACK_PUBLICATION_URL or SUBSTACK_CONNECT_SID not set).", flush=True)
        return None

    try:
        api = Api(
            cookies_string=f"connect.sid={connect_sid}",
            publication_url=pub_url,
        )
        user_id = api.get_user_id()

        title = seo_metadata.get("title") or f"arXiv Breakdown: {safe_id}"
        subtitle = seo_metadata.get("description", "")

        post = Post(
            title=title,
            subtitle=subtitle,
            user_id=user_id,
        )

        slug = seo_metadata.get("slug", "").strip()

        media_notes = []
        if os.path.exists(os.path.join("publish", f"assets/explainer_{safe_id}.mp4")):
            media_notes.append(f"publish/assets/explainer_{safe_id}.mp4")
        if os.path.exists(os.path.join("publish", f"assets/podcast_{safe_id}.mp3")):
            media_notes.append(f"publish/assets/podcast_{safe_id}.mp3")
        if media_notes:
            post.from_markdown(f"*[Attach local media before publishing: {' | '.join(media_notes)}]*")

        # Upload local PNG assets (chart_*.png and arch_*.png) to Substack CDN first
        cdn_map: dict[str, str] = {}
        for prefix in ("chart", "arch"):
            rel_path = f"assets/{prefix}_{safe_id}.png"
            full_path = os.path.join("publish", rel_path)
            if os.path.exists(full_path):
                uploaded = api.get_image(full_path)
                cdn_url = uploaded.get("url") if isinstance(uploaded, dict) else str(uploaded)
                if cdn_url:
                    cdn_map[rel_path] = cdn_url

        # Walk through Markdown blocks and append structured Substack nodes
        for block in _clean_article_for_substack(md_article).split("\n\n"):
            chunk = block.strip()
            if not chunk:
                continue

            # Replace local image references with Substack CDN image blocks
            img_match = re.match(r"!\[(.*?)\]\((assets/[^)]+)\)", chunk)
            if img_match:
                alt_text, rel_path = img_match.group(1), img_match.group(2)
                if rel_path in cdn_map:
                    post.captioned_image(src=cdn_map[rel_path])
                    if alt_text:
                        post.from_markdown(f"*{alt_text}*")
                continue

            # Substack Paywall Divider (gates Zone 2 Starter Guide + Repo Link)
            if "<!-- SUBSTACK_PAYWALL -->" in chunk:
                post.add({"type": "paywall"})
                continue

            # Headings (H1/H2/H3)
            if chunk.startswith("### "):
                post.add({"type": "heading", "level": 3, "content": [{"content": chunk[4:].strip(), "type": "text"}]})
            elif chunk.startswith("## "):
                post.add({"type": "heading", "level": 2, "content": [{"content": chunk[3:].strip(), "type": "text"}]})
            elif chunk.startswith("# "):
                # Skip duplicate top H1 since Post(title=...) already sets the main title
                continue
            elif chunk.startswith("```"):
                code_body = re.sub(r"^```[a-zA-Z0-9_-]*\n?|```$", "", chunk).strip()
                post.add({"type": "codeBlock", "content": [{"content": code_body, "type": "text"}]})
            else:
                post.from_markdown(chunk)

        draft_payload = post.get_draft()
        if slug:
            draft_payload["slug"] = slug
        draft = api.post_draft(draft_payload)
        draft_id = draft.get("id")
        if draft_id and slug:
            try:
                api.update_draft(draft_id, slug=slug)
            except Exception:
                pass

        edit_url = f"{pub_url}/publish/post/{draft_id}" if draft_id else f"{pub_url}/publish/posts"
        print(f"🚀 [Substack] Created private draft: {edit_url}", flush=True)
        return edit_url

    except Exception as e:
        print(f"⚠️ [Substack] Draft upload skipped due to error: {e}", flush=True)
        return None
