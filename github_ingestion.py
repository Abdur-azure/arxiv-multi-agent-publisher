import base64
import json
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
import pandas as pd
import requests

REPO_EXCEL_PATH = os.path.join("source", "github_repos_queue.xlsx")
GH_API = "https://api.github.com"


class NoNewRepoError(Exception):
    """Raised before any LLM call when no unpublished repository is available."""


def _github_headers() -> dict:
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "PublishAgency-RepoOfTheDay",
    }
    token = os.getenv("GITHUB_TOKEN", "").strip()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    return headers


def _parse_repo_slug(repo_arg: str) -> str:
    cleaned = repo_arg.strip().rstrip("/")
    m = re.search(r"github\.com/([^/]+/[^/]+)", cleaned)
    if m:
        return m.group(1).removesuffix(".git")
    return cleaned


def _load_repo_df() -> pd.DataFrame:
    os.makedirs("source", exist_ok=True)
    cols = ["repo_full_name", "url", "stars", "language", "license", "description", "fetched_date", "status", "output_bundle"]
    if os.path.exists(REPO_EXCEL_PATH):
        df = pd.read_excel(REPO_EXCEL_PATH, dtype=str).fillna("")
        for c in cols:
            if c not in df.columns:
                df[c] = ""
        return df[cols]
    return pd.DataFrame(columns=cols)


def _save_repo_df(df: pd.DataFrame) -> None:
    os.makedirs("source", exist_ok=True)
    df.to_excel(REPO_EXCEL_PATH, index=False, engine="openpyxl")


def _fetch_daily_trending_slugs() -> list[str]:
    """Scrapes today's live GitHub Trending page (since=daily) for trending owner/repo slugs."""
    slugs: list[str] = []
    for url in (
        "https://github.com/trending?since=daily",
        "https://github.com/trending/python?since=daily",
        "https://github.com/trending/typescript?since=daily",
        "https://github.com/trending/rust?since=daily",
    ):
        try:
            r = requests.get(url, headers={"User-Agent": "Mozilla/5.0"}, timeout=15)
            if r.status_code != 200:
                continue
            for m in re.finditer(r'<h2[^>]*class="[^"]*lh-condensed[^"]*"[^>]*>.*?href="/([^/"]+/[^/"]+)"', r.text, re.DOTALL):
                slug = m.group(1).strip()
                if slug and slug not in slugs and not slug.startswith(("trending", "sponsors", "login")):
                    slugs.append(slug)
        except Exception:
            continue
    return slugs[:20]


def _sync_trending_repos(df: pd.DataFrame) -> pd.DataFrame:
    """Fetches today's trending repos (live Trending + API fallback) and appends unseen ones to source/github_repos_queue.xlsx."""
    seen = {name.lower() for name in df["repo_full_name"].tolist() if name}
    today_str = datetime.now().strftime("%Y-%m-%d")
    new_rows = []

    # 1. Primary: Today's live GitHub Trending repos (since=daily)
    for slug in _fetch_daily_trending_slugs():
        if slug.lower() in seen:
            continue
        resp = requests.get(f"{GH_API}/repos/{slug}", headers=_github_headers(), timeout=15)
        if resp.status_code != 200:
            continue
        item = resp.json()
        full_name = item.get("full_name", slug)
        if full_name.lower() in seen or item.get("fork"):
            continue
        seen.add(full_name.lower())
        new_rows.append({
            "repo_full_name": full_name,
            "url": item.get("html_url", f"https://github.com/{full_name}"),
            "stars": str(item.get("stargazers_count", 0)),
            "language": item.get("language") or "Multi-language",
            "license": (item.get("license") or {}).get("spdx_id") or "See repository",
            "description": " ".join((item.get("description") or "").split()),
            "fetched_date": today_str,
            "status": "Pending",
            "output_bundle": "",
        })

    # 2. Fallback: High-momentum AI/agent repos created in the last 14 days
    if len(new_rows) < 5:
        since = (datetime.now(timezone.utc) - timedelta(days=14)).strftime("%Y-%m-%d")
        resp = requests.get(
            f"{GH_API}/search/repositories",
            params={"q": f"created:>{since} (agent OR llm OR rag OR inference OR mcp) stars:>100", "sort": "stars", "order": "desc", "per_page": 20},
            headers=_github_headers(),
            timeout=20,
        )
        if resp.status_code == 200:
            for item in resp.json().get("items", []):
                full_name = item.get("full_name", "")
                if not full_name or full_name.lower() in seen or item.get("fork"):
                    continue
                seen.add(full_name.lower())
                new_rows.append({
                    "repo_full_name": full_name,
                    "url": item.get("html_url", f"https://github.com/{full_name}"),
                    "stars": str(item.get("stargazers_count", 0)),
                    "language": item.get("language") or "Multi-language",
                    "license": (item.get("license") or {}).get("spdx_id") or "See repository",
                    "description": " ".join((item.get("description") or "").split()),
                    "fetched_date": today_str,
                    "status": "Pending",
                    "output_bundle": "",
                })

    if new_rows:
        df = pd.concat([df, pd.DataFrame(new_rows)], ignore_index=True)
        _save_repo_df(df)
        print(f"Synced {len(new_rows)} new trending GitHub repo(s) into {REPO_EXCEL_PATH}!", flush=True)
    return df


def _fetch_file_text(full_name: str, file_path: str, max_chars: int = 12000) -> str:
    resp = requests.get(
        f"{GH_API}/repos/{full_name}/contents/{file_path}",
        headers=_github_headers(),
        timeout=20,
    )
    if resp.status_code != 200:
        return ""
    data = resp.json()
    if isinstance(data, dict) and data.get("encoding") == "base64":
        raw = base64.b64decode(data.get("content", "")).decode("utf-8", errors="replace")
        return raw[:max_chars]
    return ""


def prepare_github_repo(repo_slug: str | None = None) -> tuple[dict, str]:
    """
    Checks source/github_repos_queue.xlsx for duplicates BEFORE calling any LLM,
    locks the selected repo as In_Progress, and returns (repo_meta, raw_repo_context).
    """
    df = _load_repo_df()
    today_str = datetime.now().strftime("%Y-%m-%d")

    if repo_slug:
        full_name = _parse_repo_slug(repo_slug)
        existing = df[df["repo_full_name"].str.lower() == full_name.lower()]
        if not existing.empty and (existing["status"] == "Published").any():
            raise NoNewRepoError(f"No new repo for today ({full_name} is already Published in {REPO_EXCEL_PATH}).")

        resp = requests.get(f"{GH_API}/repos/{full_name}", headers=_github_headers(), timeout=20)
        resp.raise_for_status()
        repo = resp.json()
        full_name = repo["full_name"]

        if existing.empty:
            new_row = pd.DataFrame([{
                "repo_full_name": full_name,
                "url": repo.get("html_url", f"https://github.com/{full_name}"),
                "stars": str(repo.get("stargazers_count", 0)),
                "language": repo.get("language") or "Multi-language",
                "license": (repo.get("license") or {}).get("spdx_id") or "See repository",
                "description": " ".join((repo.get("description") or "").split()),
                "fetched_date": today_str,
                "status": "In_Progress",
                "output_bundle": "",
            }])
            df = pd.concat([df, new_row], ignore_index=True)
        else:
            df.loc[df["repo_full_name"].str.lower() == full_name.lower(), "status"] = "In_Progress"
        _save_repo_df(df)
    else:
        if df["status"].isin(["Pending", "In_Progress"]).sum() < 10:
            df = _sync_trending_repos(df)

        pending = df[df["status"].isin(["Pending", "In_Progress"])].copy()
        if pending.empty:
            raise NoNewRepoError(f"No new repo for today (all repositories in {REPO_EXCEL_PATH} are already Published).")

        pending["_stars_num"] = pd.to_numeric(pending["stars"], errors="coerce").fillna(0)
        target_idx = pending.sort_values(by="_stars_num", ascending=False).index[0]
        full_name = df.loc[target_idx, "repo_full_name"]
        df.at[target_idx, "status"] = "In_Progress"
        _save_repo_df(df)

        resp = requests.get(f"{GH_API}/repos/{full_name}", headers=_github_headers(), timeout=20)
        resp.raise_for_status()
        repo = resp.json()

    owner, repo_name = full_name.split("/", 1)
    safe_id = f"gh_{owner}_{repo_name}"
    html_url = repo.get("html_url", f"https://github.com/{full_name}")
    stars = repo.get("stargazers_count", 0)
    language = repo.get("language") or "Multi-language"
    license_name = (repo.get("license") or {}).get("spdx_id") or "See repository"
    description = repo.get("description") or ""
    default_branch = repo.get("default_branch", "main")

    # Fetch README.md
    readme_text = ""
    readme_resp = requests.get(f"{GH_API}/repos/{full_name}/readme", headers=_github_headers(), timeout=20)
    if readme_resp.status_code == 200:
        rdata = readme_resp.json()
        if rdata.get("encoding") == "base64":
            readme_text = base64.b64decode(rdata.get("content", "")).decode("utf-8", errors="replace")[:18000]

    # Fetch top-level tree + manifests
    tree_paths: list[str] = []
    tree_resp = requests.get(
        f"{GH_API}/repos/{full_name}/git/trees/{default_branch}",
        headers=_github_headers(),
        timeout=20,
    )
    if tree_resp.status_code == 200:
        tree_paths = [t["path"] for t in tree_resp.json().get("tree", [])[:60]]

    manifest_chunks = []
    for candidate in ("pyproject.toml", "package.json", "requirements.txt", "Cargo.toml", "go.mod", "Dockerfile"):
        if candidate in tree_paths:
            txt = _fetch_file_text(full_name, candidate, max_chars=4000)
            if txt:
                manifest_chunks.append(f"### FILE: {candidate}\n```\n{txt}\n```")

    raw_context = (
        f"REPOSITORY METADATA (CONFIDENTIAL — DO NOT REVEAL NAME/URL IN ZONE 1):\n"
        f"- Full Name: {full_name}\n"
        f"- Repo Name: {repo_name}\n"
        f"- Owner: {owner}\n"
        f"- URL: {html_url}\n"
        f"- Stars: {stars:,} | Language: {language} | License: {license_name}\n"
        f"- Tagline: {description}\n\n"
        f"### TOP-LEVEL FILE TREE\n"
        + "\n".join(f"- {p}" for p in tree_paths)
        + "\n\n"
        + "\n\n".join(manifest_chunks)
        + f"\n\n### RAW README.md (REWRITE FOR ZONE 2 STARTER GUIDE)\n{readme_text}"
    )

    repo_meta = {
        "arxiv_id": safe_id,
        "title": f"{description or repo_name} ({language})",
        "url": html_url,
        "authors": [owner],
        "repo_full_name": full_name,
        "repo_owner": owner,
        "repo_name": repo_name,
        "stars": stars,
        "language": language,
        "license": license_name,
    }

    print(f"📦 [GitHub Ingestion] Locked {full_name} as In_Progress ({stars:,} ★ | {language})", flush=True)
    return repo_meta, raw_context


def mark_repo_published(selected_item: dict, bundle_filename: str) -> None:
    """Marks a GitHub repo as Published in source/github_repos_queue.xlsx once bundle export finishes."""
    if not selected_item or not selected_item.get("repo_full_name") or not os.path.exists(REPO_EXCEL_PATH):
        return
    df = _load_repo_df()
    mask = df["repo_full_name"].str.lower() == selected_item["repo_full_name"].lower()
    df.loc[mask, ["status", "output_bundle"]] = ["Published", bundle_filename]
    _save_repo_df(df)
    print(f"Marked [{selected_item['repo_full_name']}] as Published -> {bundle_filename}", flush=True)


def reset_repo_to_pending(selected_item: dict) -> None:
    """Resets an interrupted GitHub repo back to Pending in source/github_repos_queue.xlsx."""
    if not selected_item or not selected_item.get("repo_full_name") or not os.path.exists(REPO_EXCEL_PATH):
        return
    df = _load_repo_df()
    mask = df["repo_full_name"].str.lower() == selected_item["repo_full_name"].lower()
    df.loc[mask, "status"] = "Pending"
    _save_repo_df(df)
    print(f"Reset [{selected_item['repo_full_name']}] back to 'Pending' in {REPO_EXCEL_PATH}.", flush=True)