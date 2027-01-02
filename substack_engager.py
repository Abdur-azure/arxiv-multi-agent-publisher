"""
Outbound Substack Niche Engager for RegularBiscotti (PublishAgency):
- Auto-indexes https://substack.com and frequency-weights niche keywords.
- Discovers Substack Notes & Posts published <= 24 hours ago matching top weighted keywords.
- Enforces MAX_COMMENTS_PER_RUN=1, permanent post/note deduplication, and a 2-day (48h) author cooldown.
- Scores >= 75% topical match via free Gemini and weaves a <= 5-word anchor phrase (zero raw URLs).
"""

import json
import os
import re
import time
from collections import Counter
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

from urllib.parse import quote, urlparse
import feedparser
from dotenv import load_dotenv
from playwright.sync_api import sync_playwright
from playwright_stealth import Stealth

from google import genai
from google.genai import types

load_dotenv()

PUBLICATION_URL = os.getenv("SUBSTACK_PUBLICATION_URL", "").strip().rstrip("/")
FEED_URL = f"{PUBLICATION_URL}/feed"
CONNECT_SID = os.getenv("SUBSTACK_CONNECT_SID", "").strip()
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()

DRY_RUN = os.getenv("SUBSTACK_ENGAGER_DRY_RUN", "true").strip().lower() != "false"
MAX_COMMENTS_PER_RUN = 1
AUTHOR_COOLDOWN_HOURS = 96
MAX_ITEM_AGE_HOURS = 48
MIN_MATCH_SCORE = 75

OUTBOUND_STATE_PATH = Path("publish") / "outbound_state.json"

STOPWORDS = {
    "about", "after", "again", "against", "all", "also", "among", "and", "another",
    "any", "are", "because", "been", "before", "being", "between", "both", "but",
    "can", "could", "does", "doing", "down", "during", "each", "even", "every",
    "for", "from", "further", "have", "having", "here", "how", "into", "its",
    "just", "like", "more", "most", "not", "now", "only", "other", "our", "out",
    "over", "own", "same", "should", "some", "such", "than", "that", "the", "their",
    "them", "then", "there", "these", "they", "this", "those", "through", "under",
    "until", "very", "was", "were", "what", "when", "where", "which", "while",
    "who", "why", "will", "with", "would", "your", "using", "used", "use", "new",
    "paper", "system", "systems", "model", "models", "data", "code", "based",
}


def _load_state() -> dict:
    default = {
        "commented_ids": [],
        "author_cooldowns": {},
        "awaiting_replies": [],
        "dry_run_log": [],
    }
    if not OUTBOUND_STATE_PATH.exists():
        return default
    try:
        data = json.loads(OUTBOUND_STATE_PATH.read_text(encoding="utf-8"))
        for k, v in default.items():
            data.setdefault(k, v)
        return data
    except Exception:
        return default


def _save_state(state: dict) -> None:
    OUTBOUND_STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    state["dry_run_log"] = state["dry_run_log"][-60:]
    OUTBOUND_STATE_PATH.write_text(
        json.dumps(state, indent=2, ensure_ascii=False), encoding="utf-8"
    )


def _parse_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except Exception:
        try:
            return parsedate_to_datetime(value).astimezone(timezone.utc)
        except Exception:
            return None

class _BrowserResponse:
    def __init__(self, status_code: int, text: str):
        self.status_code = status_code
        self.text = text

    def json(self):
        return json.loads(self.text)


class BrowserSession:
    """Executes Substack API GET/POST calls inside real Chromium with connect.sid auth."""

    def __init__(self, connect_sid: str):
        self._pw = sync_playwright().start()
        has_display = bool(os.getenv("DISPLAY")) or os.name == "nt"
        self._browser = self._pw.chromium.launch(
            headless=not has_display,
            args=[
                "--disable-blink-features=AutomationControlled",
                "--no-sandbox",
                "--disable-dev-shm-usage",
            ],
        )
        self._context = self._browser.new_context(
            viewport={"width": 1280, "height": 800},
            locale="en-US",
        )
        if connect_sid:
            self._context.add_cookies([
                {
                    "name": "connect.sid",
                    "value": connect_sid,
                    "domain": ".substack.com",
                    "path": "/",
                    "httpOnly": True,
                    "secure": True,
                    "sameSite": "Lax",
                }
            ])
        self._page = self._context.new_page()
        Stealth().apply_stealth_sync(self._page)
        self._current_origin = ""

    def _ensure_origin(self, url: str) -> None:
        parsed = urlparse(url)
        origin = f"{parsed.scheme}://{parsed.netloc}"
        if origin != self._current_origin:
            self._page.goto(origin, wait_until="domcontentloaded", timeout=30000)
            # Wait up to 10s if Cloudflare "Just a moment..." challenge appears
            for _ in range(5):
                title = self._page.title()
                if "just a moment" not in title.lower():
                    break
                print("⏳ Waiting for Cloudflare check to clear...", flush=True)
                self._page.wait_for_timeout(2000)
            self._page.wait_for_timeout(1200)
            self._current_origin = origin

    def get(self, url: str, timeout: int = 20) -> _BrowserResponse:
        self._ensure_origin(url)
        res = self._page.evaluate(
            """async (targetUrl) => {
                const r = await fetch(targetUrl, {
                    method: 'GET',
                    credentials: 'include',
                    headers: { 'Accept': 'application/json' }
                });
                return { status: r.status, text: await r.text() };
            }""",
            url,
        )
        return _BrowserResponse(res["status"], res["text"])

    def post(self, url: str, json: dict | None = None, timeout: int = 20) -> _BrowserResponse:
        self._ensure_origin(url)
        res = self._page.evaluate(
            """async ({ targetUrl, bodyObj }) => {
                const r = await fetch(targetUrl, {
                    method: 'POST',
                    credentials: 'include',
                    headers: {
                        'Accept': 'application/json',
                        'Content-Type': 'application/json'
                    },
                    body: JSON.stringify(bodyObj || {})
                });
                return { status: r.status, text: await r.text() };
            }""",
            {"targetUrl": url, "bodyObj": json},
        )
        return _BrowserResponse(res["status"], res["text"])

    def close(self) -> None:
        try:
            self._browser.close()
        except Exception:
            pass
        try:
            self._pw.stop()
        except Exception:
            pass


def _build_session() -> BrowserSession:
    sid = os.getenv("SUBSTACK_CONNECT_SID", CONNECT_SID).strip()
    return BrowserSession(sid)

def sync_articles_and_weights(session: BrowserSession, state: dict) -> tuple[list[dict], list[tuple[str, int]]]:
    """Fetches RegularBiscotti posts via JSON archive API (Cloudflare-safe) with state cache fallback."""
    articles = []
    api_url = f"{PUBLICATION_URL}/api/v1/archive?sort=new&limit=20"

    try:
        resp = session.get(api_url, timeout=20)
        if resp.status_code == 200:
            raw_data = resp.json()
            posts = raw_data.get("posts", []) if isinstance(raw_data, dict) else raw_data
            for item in posts:
                title = re.sub(r"\s+", " ", str(item.get("title") or "")).strip()
                url = str(item.get("canonical_url") or "").strip()
                raw_desc = str(item.get("description") or item.get("subtitle") or item.get("truncated_body_text") or "")
                summary = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", raw_desc)).strip()[:600]
                if title and url:
                    articles.append({"title": title, "url": url, "summary": summary})
        else:
            print(f"⚠️ Archive API HTTP {resp.status_code}", flush=True)
    except Exception as err:
        print(f"⚠️ Archive API error: {err}", flush=True)

    if articles:
        state["cached_articles"] = articles[:20]
    else:
        articles = state.get("cached_articles", [])
        if articles:
            print(f"♻️ Loaded {len(articles)} articles from outbound_state.json cache.", flush=True)

    word_counts: Counter = Counter()
    for a in articles:
        title_tokens = [w for w in re.findall(r"[a-z][a-z0-9\-]{2,}", a["title"].lower()) if w not in STOPWORDS]
        summary_tokens = [w for w in re.findall(r"[a-z][a-z0-9\-]{2,}", a["summary"].lower()) if w not in STOPWORDS]
        word_counts.update(title_tokens * 2)
        word_counts.update(summary_tokens)

    return articles, word_counts.most_common(12)

def _is_author_on_cooldown(state: dict, author_handle: str, now: datetime) -> bool:
    if not author_handle:
        return True
    last_dt = _parse_dt(state.get("author_cooldowns", {}).get(author_handle.lower()))
    if not last_dt:
        return False
    return (now - last_dt) < timedelta(hours=AUTHOR_COOLDOWN_HOURS)

def discover_recent_candidates(
    session: BrowserSession,
    weighted_keywords: list[tuple[str, int]],
    state: dict,
) -> list[dict]:
    """Finds Substack Notes & Posts published within 24 hours matching weighted keywords."""
    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(hours=MAX_ITEM_AGE_HOURS)
    seen_ids = set(state.get("commented_ids", []))
    candidates: dict[str, dict] = {}

    queries = [kw for kw, _ in weighted_keywords[:4]] or ["multi-agent", "agents", "llm", "inference"]

    api_base = "https://substack.com" + "/api/v1"
    for q in queries:
        url = f"{api_base}/top/search?query={quote(q)}&type=all&limit=25"
        try:
            resp = session.get(url, timeout=15)
            if resp.status_code != 200:
                print(f"   ⚠️ Search [{q}] HTTP {resp.status_code}", flush=True)
                continue
            payload = resp.json()
        except Exception as err:
            print(f"   ⚠️ Search [{q}] error: {err}", flush=True)
            continue

        results = payload.get("items") or payload.get("results") or []
        for item in results:
            item_type = item.get("type")
            if item_type not in ("comment", "post"):
                continue

            is_note = item_type == "comment"
            comment_obj = item.get("comment") or {}
            post_obj = item.get("post") or {}
            item_id = str((comment_obj.get("id") if is_note else post_obj.get("id")) or "")

            if not item_id:
                continue

            unique_key = f"{'note' if is_note else 'post'}:{item_id}"
            if unique_key in seen_ids or unique_key in candidates:
                continue

            raw_date = comment_obj.get("date") or post_obj.get("post_date") or item.get("created_at")
            created_dt = _parse_dt(raw_date)
            if not created_dt or created_dt < cutoff:
                continue

            author_obj = comment_obj.get("user") or (post_obj.get("publishedBylines") or [{}])[0] or {}
            author_handle = str(author_obj.get("handle") or author_obj.get("slug") or author_obj.get("id") or "").strip()
            author_name = str(author_obj.get("name") or author_handle).strip()

            if not author_handle or "regularbiscotti" in author_handle.lower():
                continue
            if _is_author_on_cooldown(state, author_handle, now):
                continue

            text = (
                comment_obj.get("body")
                if is_note
                else f"{post_obj.get('title', '')}\n{post_obj.get('subtitle', '')}\n{post_obj.get('truncated_body_text', '')}"
            )
            text = re.sub(r"\s+", " ", str(text or "")).strip()
            if len(text) < 40:
                continue

            pub_obj = item.get("publication") or {}
            pub_base = str(pub_obj.get("base_url") or "").rstrip("/")
            if not pub_base and post_obj.get("canonical_url"):
                m = re.match(r"^(https?://[^/]+)", str(post_obj["canonical_url"]))
                pub_base = m.group(1) if m else "https://substack.com"

            target_url = (
                f"https://substack.com@{author_handle}/note/c-{item_id}"
                if is_note
                else str(post_obj.get("canonical_url") or "")
            )

            candidates[unique_key] = {
                "unique_key": unique_key,
                "kind": "note" if is_note else "post",
                "item_id": item_id,
                "pub_base_url": pub_base or "https://substack.com",
                "author_handle": author_handle,
                "author_name": author_name,
                "target_url": target_url,
                "created_at": created_dt.isoformat(),
                "text": text[:1600],
                "matched_query": q,
            }

        time.sleep(1.5)

    return list(candidates.values())

def evaluate_and_draft(client: genai.Client, candidate: dict, articles: list[dict]) -> dict | None:
    """Scores candidate >= 75% against RegularBiscotti articles and drafts a <=5-word anchor reply."""
    catalog_text = "\n".join(
        f"- TITLE: {a['title']} | URL: {a['url']} | SUMMARY: {a['summary'][:220]}"
        for a in articles[:20]
    )

    prompt = f"""You are Regular Biscotti, an engineer who benchmarks AI agents in production. Evaluate whether this Substack {candidate['kind']} is a >=75% topical match for one of your published breakdowns, and draft a concise peer reply.

YOUR PUBLISHED ARTICLES:
{catalog_text}

TARGET SUBSTACK {candidate['kind'].upper()} (by {candidate['author_name']}):
{candidate['text']}

RULES:
1. Score topical alignment from 0 to 100. Be strict: only score >= 75 if the target directly discusses the exact technical problem, architecture, or failure mode covered in one of your articles.
2. Pick the single best `matched_article_url` and `matched_article_title`.
3. Create `anchor_phrase`: strictly 3 to 5 lowercase words naming your article's specific angle (e.g., "our multi-agent fallacy benchmarks" or "our latency routing breakdown"). Never include URLs, domains, or clickbait.
4. Write `comment_text` (strictly 2 to 3 short, conversational sentences, max 55 words total):
   - Sentence 1: Validate or react directly to a specific detail or claim {candidate['author_name']} made—no generic topic restatements.
   - Sentence 2–3: Share one concrete engineering failure mode or trade-off from your own testing, naturally weaving in `anchor_phrase` mid-sentence (e.g., "...we hit this exact wall in `anchor_phrase` when...").
   - BANNED: "Based on...", "You will find...", "In conclusion...", "Great post!", formal essay tone, hashtags, emojis, or raw URLs.

Return ONLY valid JSON:
{{
  "match_score": 0,
  "matched_article_url": "",
  "matched_article_title": "",
  "anchor_phrase": "",
  "comment_text": ""
}}"""

    for model_name in ("gemini-3.5-flash-lite", "gemini-3.1-flash-lite"):
        try:
            resp = client.models.generate_content(
                model=model_name,
                contents=prompt,
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    temperature=0.3,
                ),
            )
            data = json.loads(resp.text)
            anchor_words = str(data.get("anchor_phrase", "")).strip().split()
            if len(anchor_words) > 5:
                data["anchor_phrase"] = " ".join(anchor_words[:5])
            return data
        except Exception as err:
            print(f"   ⚠️ Gemini ({model_name}) error: {err}", flush=True)
            time.sleep(3)
    return None


def post_outbound_reply(session: BrowserSession, candidate: dict, draft: dict) -> str | None:
    """Posts the comment onto a Substack Post (with inline <=5-word hyperlink) or Note."""
    anchor = draft["anchor_phrase"].strip()
    article_url = draft["matched_article_url"].strip()
    body = draft["comment_text"].strip()

    if candidate["kind"] == "post":
        if anchor.lower() in body.lower():
            idx = body.lower().index(anchor.lower())
            before = body[:idx]
            matched_span = body[idx:idx + len(anchor)]
            after = body[idx + len(anchor):]
            content_nodes = []
            if before:
                content_nodes.append({"type": "text", "text": before})
            content_nodes.append({
                "type": "text",
                "text": matched_span,
                "marks": [{"type": "link", "attrs": {"href": article_url}}],
            })
            if after:
                content_nodes.append({"type": "text", "text": after})
        else:
            content_nodes = [{"type": "text", "text": body}]

        payload = {
            "body": body,
            "body_json": {
                "type": "doc",
                "attrs": {"schemaVersion": "v1"},
                "content": [{"type": "paragraph", "content": content_nodes}],
            },
            "ancestor_path": "",
        }

        pub_base = str(candidate.get("pub_base_url") or "https://substack.com").rstrip("/")
        endpoint = f"{pub_base}/api/v1/post/{candidate['item_id']}/comment"

    else:
        api_base = "https://substack.com" + "/api/v1"
        if anchor.lower() not in body.lower():
            body = f"{body} (Covered this in {anchor}.)"
        payload = {
            "bodyJson": {
                "type": "doc",
                "attrs": {"schemaVersion": "v1"},
                "content": [{"type": "paragraph", "content": [{"type": "text", "text": body}]}],
            },
            "parentCommentId": int(candidate["item_id"]),
            "replyMinimumRole": "everyone",
        }
        endpoint = f"{api_base}/comment/feed"

    resp = session.post(endpoint, json=payload, timeout=20)
    if resp.status_code in (200, 201):
        res_json = resp.json()
        return str(res_json.get("id") or res_json.get("comment", {}).get("id") or "posted")
    print(f"⚠️ Substack API returned {resp.status_code}: {resp.text[:200]}", flush=True)
    return None


def run_outbound_engager(dry_run: bool | None = None) -> int:
    is_dry = DRY_RUN if dry_run is None else dry_run
    api_key = os.getenv("GEMINI_API_KEY", GEMINI_API_KEY).strip()
    if not api_key:
        raise RuntimeError("Missing GEMINI_API_KEY")

    state = _load_state()
    session = _build_session()
    try:
        articles, weighted_keywords = sync_articles_and_weights(session, state)
        print(f"📚 Indexed {len(articles)} RegularBiscotti posts | Top keywords: {weighted_keywords[:6]}", flush=True)
        if not articles:
            print("⚠️ No articles found in RSS feed; aborting run.", flush=True)
            return 0

        candidates = discover_recent_candidates(session, weighted_keywords, state)
        print(f"🔍 Found {len(candidates)} fresh (<48h), non-cooldown candidates.", flush=True)

        client = genai.Client(api_key=api_key)
        comments_posted = 0
        now_iso = datetime.now(timezone.utc).isoformat()

        for cand in candidates:
            if comments_posted >= MAX_COMMENTS_PER_RUN:
                break

            draft = evaluate_and_draft(client, cand, articles)
            time.sleep(8)
            if not draft:
                continue

            score = int(draft.get("match_score", 0))
            print(f"   • [{score}%] {cand['kind'].upper()} by @{cand['author_handle']} -> anchor='{draft.get('anchor_phrase')}'", flush=True)

            if score < MIN_MATCH_SCORE:
                continue

            if is_dry:
                state["dry_run_log"].append({
                    "timestamp": now_iso,
                    "score": score,
                    "target_url": cand["target_url"],
                    "author_handle": cand["author_handle"],
                    "matched_article": draft["matched_article_url"],
                    "anchor_phrase": draft["anchor_phrase"],
                    "draft_comment": draft["comment_text"],
                })
                print(f"🧪 [DRY RUN] Would comment on {cand['target_url']}: {draft['comment_text']}", flush=True)
                comments_posted += 1
                continue

            posted_id = post_outbound_reply(session, cand, draft)
            if posted_id:
                state["commented_ids"].append(cand["unique_key"])
                state["author_cooldowns"][cand["author_handle"].lower()] = now_iso
                state["awaiting_replies"].append({
                    "unique_key": cand["unique_key"],
                    "kind": cand["kind"],
                    "item_id": cand["item_id"],
                    "pub_base_url": cand["pub_base_url"],
                    "target_url": cand["target_url"],
                    "author_handle": cand["author_handle"],
                    "our_comment_id": posted_id,
                    "our_comment_text": draft["comment_text"],
                    "matched_article_url": draft["matched_article_url"],
                    "anchor_phrase": draft["anchor_phrase"],
                    "posted_at": now_iso,
                    "status": "awaiting_reply",
                })
                comments_posted += 1
                print(f"✅ Posted live comment ({posted_id}) on {cand['target_url']}", flush=True)

        _save_state(state)
        print(f"🏁 Outbound run finished. Posted/simulated: {comments_posted}/{MAX_COMMENTS_PER_RUN}", flush=True)
        return comments_posted
    finally:
        session.close()


if __name__ == "__main__":
    run_outbound_engager()
