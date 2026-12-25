# PublishAgency

Automated technical publishing pipeline that turns **arXiv papers** and **trending GitHub repositories** into researched, humanized, illustrated articles—complete with optional explainer video, 2-host audio podcast, Substack draft upload, and multi-channel social packs.

## Setup

```bash
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
```

Create a `.env` file in the repo root:

| Variable | Required | Default | Purpose |
| --- | --- | --- | --- |
| `GEMINI_API_KEY` | Yes | — | Google Gemini API key |
| `USE_CLAUDE_BLOG` | No | `true` | `true` uses `claude_blog_worker`; `false` uses the 24-node LangGraph pipeline |
| `GITHUB_TOKEN` | No | — | Raises GitHub API rate limits in `--mode github` |
| `SUBSTACK_PUBLICATION_URL` | No | — | Substack publication URL for draft upload |
| `SUBSTACK_CONNECT_SID` | No | — | Substack `connect.sid` cookie for draft upload |
| `USE_3D_EXPLAINER` | No | `true` | Toggle 3D explainer video format |

## Usage

```bash
# Process the next pending arXiv paper
python main.py --mode arxiv

# Process today's trending GitHub repo (or a specific repo)
python main.py --mode github
python main.py --mode github --repo owner/name

# Fast local iteration (no video/podcast rendering, no Substack draft or queue edits)
python main.py --mode github --repo owner/name --skip-media --dry-run
```

### CLI Flags
- `--mode {arxiv,github}` — Source queue to pull from (default: `arxiv`).
- `--repo <slug|url>` — Target a specific GitHub repo when `--mode github`.
- `--skip-media` — Skip explainer video (`.mp4`) and podcast (`.mp3`) generation.
- `--dry-run` — Skip Substack draft upload, queue updates, and auto-opening the HTML preview.

## Outputs & Caching
- **Generated bundles:** `publish/bundle_<id>.md` and `publish/bundle_<id>.html`
- **Media assets:** `publish/assets/` (`chart_*.png`, `arch_*.png`, `explainer_*.mp4`, `podcast_*.mp3`)
- **Disk LLM cache:** `.cache/` (gitignored) — saves Gemini responses by SHA-256 hash so re-runs don't burn free-tier quota
- **Repo snapshot:** `repomix-output.xml` — refreshed automatically via `.git/hooks/pre-commit` when `npx` is available
