"""
Deferred Day-2 Substack Engagement Queue:
- Day 1: Generates 3 brief hook-backed items (1 pinned author comment + 2 Substack Notes) and saves them to publish/engagement_queue.json.
- Day 2: On the next `python main.py` run, checks if yesterday's draft is now published; if live, posts the 3 items via your Substack session.
"""

import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path

import requests
from config import lite_llm, get_text_content
from hook_selector import select_top_hooks

QUEUE_PATH = Path("publish") / "engagement_queue.json"


def _load_queue() -> list[dict]:
    if not QUEUE_PATH.exists():
        return []
    try:
        data = json.loads(QUEUE_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except Exception:
        return []


def _save_queue(items: list[dict]) -> None:
    QUEUE_PATH.parent.mkdir(parents=True, exist_ok=True)
    QUEUE_PATH.write_text(json.dumps(items, indent=2, ensure_ascii=False), encoding="utf-8")


def enqueue_day2_engagement(
    safe_id: str,
    title: str,
    slug: str,
    article_md: str,
    is_github: bool = False,
    draft_url: str | None = None,
) -> list[dict]:
    """
    Generates 3 brief, high-signal Substack comments/Notes using the top 3 ranked viral hooks
    and appends them to publish/engagement_queue.json for Day-2 posting.
    """
    ranked_hooks = select_top_hooks(
        title=title,
        summary=article_md[:2500],
        channel="substack_comment",
        top_k=3,
    )

    leak_rule = (
        "CRITICAL: Never mention the GitHub repository name, owner, or github.com URL."
        if is_github else ""
    )

    prompt = f"""You are a staff engineer writing 3 brief, high-signal Substack engagement pieces to publish tomorrow once this article goes live.

ARTICLE TITLE: {title}
TOP 3 RHETORICALLY RANKED HOOK TEMPLATES:
{json.dumps(ranked_hooks, indent=2, ensure_ascii=False)}

{leak_rule}

Write 3 distinct, ultra-crisp items (strictly 2-3 short sentences each, zero hashtags, zero corporate fluff):
1. `author_comment`: A pinned first comment on the published article using Hook #1 to spark technical debate in the replies.
2. `note_visual`: A Substack Note using Hook #2 (to be paired with the architecture diagram image) that delivers one sharp insight without giving away the whole post.
3. `note_contrarian`: A text-only Substack Note using Hook #3 that challenges a common assumption from the article.

Return ONLY valid JSON:
[
  {{"type": "author_comment", "hook_id": "...", "text": "..."}},
  {{"type": "note_visual", "hook_id": "...", "text": "..."}},
  {{"type": "note_contrarian", "hook_id": "...", "text": "..."}}
]

ARTICLE EXCERPT:
{article_md[:3200]}
"""
    raw = get_text_content(lite_llm.invoke(prompt)).strip()
    raw = re.sub(r"^```(?:json)?|```$", "", raw, flags=re.MULTILINE).strip()

    try:
        generated = json.loads(raw)
        if not isinstance(generated, list):
            generated = []
    except Exception:
        generated = []

    if not generated:
        return []

    queue = _load_queue()
    # Replace any existing unposted entries for the same safe_id
    queue = [q for q in queue if not (q.get("safe_id") == safe_id and q.get("status") == "pending")]

    id_match = re.search(r"/post/(\d+)", str(draft_url or ""))
    post_id = int(id_match.group(1)) if id_match else None
    arch_asset = f"publish/assets/arch_{safe_id}.png"
    entry = {
        "safe_id": safe_id,
        "post_id": post_id,
        "title": title,
        "slug": slug or safe_id,
        "status": "pending",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "items": [
            {
                "type": item.get("type", f"item_{i+1}"),
                "hook_id": item.get("hook_id", ""),
                "text": str(item.get("text", "")).strip(),
                "image_path": arch_asset if item.get("type") == "note_visual" and Path(arch_asset).exists() else None,
                "posted": False,
            }
            for i, item in enumerate(generated[:3])
            if str(item.get("text", "")).strip()
        ],
    }
    queue.append(entry)
    _save_queue(queue)
    print(f"🗂️  [Substack Engager] Queued {len(entry['items'])} Day-2 comments/Notes for '{slug}' -> {QUEUE_PATH}", flush=True)
    return entry["items"]


def _post_live_comment(session: requests.Session, pub_url: str, post_id: int, body_text: str) -> bool:
    """Posts an author comment on a published Substack post using the authenticated connect.sid cookie."""
    endpoint = f"{pub_url}/api/v1/post/{post_id}/comment"
    payload = {"body": body_text, "body_json": None, "ancestor_path": ""}
    resp = session.post(endpoint, json=payload, timeout=15)
    return resp.status_code in (200, 201)


def _post_substack_note(session: requests.Session, pub_url: str, body_text: str, image_path: str | None = None) -> bool:
    """Posts a short Substack Note using the authenticated session."""
    attachment_ids = []
    if image_path and Path(image_path).exists():
        try:
            from substack import Api
            api = Api(cookies_string=f"connect.sid={os.getenv('SUBSTACK_CONNECT_SID', '').strip()}", publication_url=pub_url)
            uploaded = api.get_image(image_path)
            img_url = uploaded.get("url") if isinstance(uploaded, dict) else str(uploaded)
            if img_url:
                att_resp = session.post(f"{pub_url}/api/v1/comment/attachment", json={"url": img_url, "type": "image"}, timeout=15)
                if att_resp.status_code in (200, 201):
                    att_id = att_resp.json().get("id")
                    if att_id:
                        attachment_ids.append(att_id)
        except Exception:
            pass

    note_payload = {
        "bodyJson": {
            "type": "doc",
            "attrs": {"schemaVersion": "v1"},
            "content": [{"type": "paragraph", "content": [{"type": "text", "text": body_text}]}],
        },
        "attachmentIds": attachment_ids,
        "replyMinimumRole": "everyone",
    }
    resp = session.post("https://substack.com", json=note_payload, timeout=15)
    return resp.status_code in (200, 201)


def flush_published_engagements(dry_run: bool = False) -> int:
    """
    Checks publish/engagement_queue.json on Day 2.
    For any queued article whose slug is now LIVE on Substack, posts its 3 queued comments/Notes.
    """
    queue = _load_queue()
    pending = [q for q in queue if q.get("status") == "pending"]
    if not pending:
        return 0

    pub_url = os.getenv("SUBSTACK_PUBLICATION_URL", "").strip().rstrip("/")
    connect_sid = os.getenv("SUBSTACK_CONNECT_SID", "").strip()
    if not pub_url or not connect_sid:
        return 0

    session = requests.Session()
    session.cookies.set("connect.sid", connect_sid, domain=".substack.com")
    session.headers.update({"User-Agent": "PublishAgency-Engager/1.0", "Content-Type": "application/json"})

    total_posted = 0
    for entry in pending:
        slug = entry.get("slug", "")
        post_id = entry.get("post_id")
        print(f"🎯 [Substack Engager] Posting queued Day-2 engagement for '{slug}'...", flush=True)

        for item in entry.get("items", []):
            if item.get("posted"):
                continue
            if dry_run:
                print(f"   [Dry Run] Would post {item['type']}: {item['text'][:90]}...", flush=True)
                continue

            ok = False
            if item["type"] == "author_comment" and post_id:
                ok = _post_live_comment(session, pub_url, int(post_id), item["text"])
            else:
                ok = _post_substack_note(session, pub_url, item["text"], item.get("image_path"))

            if ok:
                item["posted"] = True
                item["posted_at"] = datetime.now(timezone.utc).isoformat()
                total_posted += 1
                print(f"   ✅ Posted {item['type']} ({item.get('hook_id')})", flush=True)
            else:
                print(f"   ⚠️ Could not post {item['type']} (Substack endpoint returned non-200)", flush=True)

        if all(i.get("posted") for i in entry.get("items", [])):
            entry["status"] = "posted"

    _save_queue(queue)
    return total_posted
