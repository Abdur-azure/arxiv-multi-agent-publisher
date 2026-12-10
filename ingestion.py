import os
import re
import requests
from datetime import datetime
from typing import Tuple, Dict, Any
import arxiv
import pandas as pd
from pypdf import PdfReader
from langchain_google_genai import ChatGoogleGenerativeAI
from dotenv import load_dotenv

EXCEL_PATH = os.path.join("source", "arxiv_papers_queue.xlsx")
BASE_QUERY = "cat:cs.SE AND cat:cs.MA AND cat:cs.AI"
MAX_RESULTS = 50


def fetch_arxiv_delta(since_date_str: str = None) -> pd.DataFrame:
    """Fetches papers from arXiv (since_date to today if provided), sorted oldest -> newest."""
    query = BASE_QUERY
    if since_date_str:
        start_stamp = since_date_str.replace("-", "") + "0000"
        end_stamp = datetime.now().strftime("%Y%m%d") + "2359"
        query = f"({BASE_QUERY}) AND submittedDate:[{start_stamp} TO {end_stamp}]"

    client = arxiv.Client(page_size=50, delay_seconds=5.0, num_retries=3)
    search = arxiv.Search(
        query=query,
        max_results=MAX_RESULTS,
        sort_by=arxiv.SortCriterion.SubmittedDate,
        sort_order=arxiv.SortOrder.Descending,
    )

    rows = []
    for result in client.results(search):
        arxiv_id = result.get_short_id()
        rows.append({
            "arxiv_id": arxiv_id,
            "published_date": result.published.strftime("%Y-%m-%d"),
            "title": " ".join(result.title.split()),
            "authors": ", ".join(a.name for a in result.authors),
            "categories": ", ".join(result.categories),
            "abstract": " ".join(result.summary.split()),
            "abs_url": result.entry_id,
            "pdf_url": result.pdf_url,
            "status": "Pending",
            "output_bundle": "",
        })

    df_fetched = pd.DataFrame(rows)
    if not df_fetched.empty:
        # Sort oldest -> newest so latest papers always sit at the bottom
        df_fetched = df_fetched.sort_values(by=["published_date", "arxiv_id"], ascending=True).reset_index(drop=True)
    return df_fetched


def prepare_next_paper() -> Tuple[Dict[str, Any], str]:
    """Syncs arXiv queue, selects the best pending paper, extracts PDF text, and returns (selected_paper, raw_notes)."""
    os.makedirs("source", exist_ok=True)

    # 1. Load existing Excel or initialize fresh
    if os.path.exists(EXCEL_PATH):
        df = pd.read_excel(EXCEL_PATH, dtype=str).fillna("")
    else:
        df = fetch_arxiv_delta()
        df.to_excel(EXCEL_PATH, index=False, engine="openpyxl")

    # 2. ALWAYS check for newly published papers since latest_date and append without duplicates
    if df["status"].isin(["Pending", "In_Progress"]).sum() < 30:
        try:
            latest_date = df["published_date"].max() if not df.empty else None
            delta_df = fetch_arxiv_delta(since_date_str=latest_date)
            if not delta_df.empty:
                df["_base_id"] = df["arxiv_id"].str.replace(r"v\d+$", "", regex=True)
                delta_df["_base_id"] = delta_df["arxiv_id"].str.replace(r"v\d+$", "", regex=True)
                new_only = delta_df[~delta_df["_base_id"].isin(df["_base_id"])].copy()
                if not new_only.empty:
                    df = pd.concat([df, new_only], ignore_index=True)
                    print(f"Synced {len(new_only)} new paper(s) from arXiv into {EXCEL_PATH}!", flush=True)
                df.drop(columns=["_base_id"], inplace=True)
                df.to_excel(EXCEL_PATH, index=False, engine="openpyxl")
        except Exception as e:
            print(f"arXiv sync skipped ({e}); continuing with local queue.", flush=True)

    pending_mask = df["status"].isin(["Pending", "In_Progress"])
    if not pending_mask.any():
        raise RuntimeError("No Pending papers left in queue and no new papers found on arXiv.")

    # 3. Pick the best Pending row from top 10 and lock as In_Progress
    candidates = df[pending_mask].head(10)
    if len(candidates) > 1:
        from config import lite_llm
        cand_list = "\n".join(f"IDX {idx}: {row['title']} — {row['abstract'][:300]}..." for idx, row in candidates.iterrows())
        pick_prompt = f"""Pick the single paper IDX below that has the most surprising empirical benchmark, production trade-off, or contrarian engineering lesson for CTOs and r/LocalLLaMA. Reply with ONLY the integer IDX number.\n{cand_list}"""
        picked_str = re.sub(r"\D", "", str(lite_llm.invoke(pick_prompt).content))
        target_idx = int(picked_str) if picked_str and int(picked_str) in candidates.index else candidates.index[0]

    else:
        target_idx = candidates.index[0]

    selected_paper = df.loc[target_idx].to_dict()
    df.at[target_idx, "status"] = "In_Progress"
    df.to_excel(EXCEL_PATH, index=False, engine="openpyxl")

    print(f"PICKED FOR THIS RUN -> [{selected_paper['arxiv_id']}] ({selected_paper['published_date']}): {selected_paper['title']}", flush=True)

    # 4. Download PDF temporarily -> Extract full text -> Delete PDF immediately
    temp_pdf = f"temp_{selected_paper['arxiv_id'].replace('/', '_')}.pdf"
    try:
        resp = requests.get(selected_paper["pdf_url"], timeout=30)
        resp.raise_for_status()
        with open(temp_pdf, "wb") as f:
            f.write(resp.content)

        reader = PdfReader(temp_pdf)
        full_pages = [page.extract_text() or "" for page in reader.pages]
        paper_body = "\n".join(full_pages)
        # Trim bibliography/references section to save tokens while keeping full methodology & results
        paper_body = re.split(r"\n\s*(?:References|REFERENCES|Bibliography)\s*\n", paper_body)[0]
        # Strip non-printable PDF control characters that cause API 503/500 drops
        paper_body = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", " ", paper_body)

    finally:
        if os.path.exists(temp_pdf):
            os.remove(temp_pdf)
            print(f"Deleted temporary PDF: {temp_pdf}", flush=True)

    # 5. Build grounded input payload for your existing pipeline
    raw_notes = (
        f"PAPER TITLE: {selected_paper['title']}\n"
        f"AUTHORS: {selected_paper['authors']}\n"
        f"PUBLISHED: {selected_paper['published_date']}\n"
        f"ARXIV URL: {selected_paper['abs_url']}\n"
        f"ABSTRACT: {selected_paper['abstract']}\n\n"
        f"FULL PAPER CONTENT:\n{paper_body}"
    )
    return selected_paper, raw_notes


def mark_paper_published(selected_paper: Dict[str, Any], bundle_filename: str):
    """Call this at the very end of the pipeline once the .md file is saved."""
    latest_df = pd.read_excel(EXCEL_PATH, dtype=str).fillna("")
    latest_df.loc[latest_df["arxiv_id"] == selected_paper["arxiv_id"], ["status", "output_bundle"]] = [
        "Published",
        bundle_filename,
    ]
    latest_df.to_excel(EXCEL_PATH, index=False, engine="openpyxl")
    print(f"Marked [{selected_paper['arxiv_id']}] as Published -> {bundle_filename}", flush=True)

def reset_paper_to_pending(selected_paper: Dict[str, Any]):
    """Resets an interrupted paper back to Pending so the next run picks it up cleanly."""
    if not selected_paper or not os.path.exists(EXCEL_PATH):
        return
    latest_df = pd.read_excel(EXCEL_PATH, dtype=str).fillna("")
    latest_df.loc[latest_df["arxiv_id"] == selected_paper["arxiv_id"], "status"] = "Pending"
    latest_df.to_excel(EXCEL_PATH, index=False, engine="openpyxl")
    print(f"Reset [{selected_paper['arxiv_id']}] back to 'Pending' in {EXCEL_PATH}.", flush=True)

