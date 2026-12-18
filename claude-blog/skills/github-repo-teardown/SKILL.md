---
name: github-repo-teardown
description: Editorial blueprint for "GitHub Repo of the Day" issues using a Hook -> Storytelling Curiosity-Gap -> Paywall-Gated Starter Guide structure.
---

# GitHub Repo of the Day — Curiosity-Gap & Gated Starter Guide

## Core Structure (Two Zones Divided by Paywall)
Every "GitHub Repo of the Day" article MUST follow this exact two-part arc:

### ZONE 1: FREE PUBLIC HOOK & STORYTELLING (ABOVE THE PAYWALL)
1. **H1 Title + Sharp Pain-Point Hook:**
   - Open with a concrete engineering failure, expensive workflow bottleneck, or surprising benchmark result—never a generic "Check out this repo" announcement.
   - Keep the reader hooked by focusing on *what breaks today* and *how a clever architectural shift solves it*.
2. **Storytelling Curiosity-Gap (2–3 Domain-Specific H2 Sections):**
   - **Section A (The Friction):** Tell the story of why existing tools or naive LLM/engineering setups choke on this problem in production.
   - **Section B (The Mechanism):** Place `[DIAGRAM: architecture]` immediately below this heading. Walk through the exact system architecture, data flow, and design trade-offs under the hood.
   - **Section C (The Proof & Use Cases):** Place `[CHART: benchmarks]` immediately below this heading, paired with a compact 3–4 column comparison table and 2–3 concrete production use cases.
3. **STRICT ANONYMIZATION RULE (ZERO LEAKS IN ZONE 1):**
   - **NEVER** mention the repository name, GitHub username/org, unique package/CLI command name, or `github.com` URL anywhere in Zone 1 (including H1, H2s, prose, tables, or diagram captions).
   - Refer to the project purely by its architectural function (e.g., *"this local-first deterministic rendering engine"* or *"this zero-dependency AST router"*). A reader must NOT be able to Google the repo name from Zone 1 alone.

---

<!-- SUBSTACK_PAYWALL -->

### ZONE 2: SUBSCRIBER QUICKSTART & REPO ACCESS (BELOW THE PAYWALL)
4. **## Subscriber Quickstart & Repository Access:**
   - Immediately below `<!-- SUBSTACK_PAYWALL -->`, write this exact H2 heading.
   - **Rewritten 5-Minute Starter Guide:** Rewrite the repository's raw `README.md` into a crisp, noise-free engineering quickstart:
     - Exact prerequisites (Python/Node version, OS notes, API keys).
     - Copy-pasteable `git clone` and install commands.
     - One minimal, runnable "Hello World" code or CLI snippet stripped of marketing fluff.
   - **Setup Gotchas & Edge Cases:** Call out 2–3 real configuration traps or dependency caveats spotted in `pyproject.toml`, `package.json`, or the source tree.
   - **Official Repository Link (At the Very Bottom):** End the section with a clean reference block containing the clickable GitHub URL, primary language, license, and star count so subscribers can star and clone it immediately.
