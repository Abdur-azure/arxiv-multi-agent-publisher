<h1 align="center">
  <img src=".github/media/banner.jpg" alt="make-the-film: Sumi-e ink, 16-bit pixel art, 3D voxels, stop-motion claymation, volumetric fur, and a ray-marched canyon storm dragon — all written in code" width="100%">
</h1>

<p align="center">
  <a href="https://agentskills.io"><img src="https://img.shields.io/badge/Agent%20Skill-agentskills.io-111111" alt="Agent Skill"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-Apache--2.0-blue" alt="License: Apache-2.0"></a>
  <a href="skills/make-the-film/SKILL.md"><img src="https://img.shields.io/badge/SKILL.md-57%20lines-111111" alt="SKILL.md: 57 lines"></a>
</p>

<h3 align="center">One line in. One film out.</h3>

<p align="center">
  A 57-line Agent Skill for coding agents making short films and motion pieces from scratch — custom renderers, synthesized audio on the same clock, zero video frameworks, zero templates.
</p>

<p align="center">
  <img src=".github/media/preview.webp" alt="Excerpts from a 32-second film made with make-the-film across custom code renderers: sumi-e ink, 16-bit pixel art, 3D voxels, stop-motion claymation, volumetric fur, ray-marched canyon, and particle storm dragon" width="84%">
</p>

<p align="center">
  <em>Excerpts from a 32-second announcement film made with this skill — sumi-e fluid ink, 16-bit pixel art, 3D voxels, stop-motion claymation, volumetric fur, a ray-marched canyon, and a particle storm dragon, all written in Python, NumPy, and OpenGL/GLSL shaders with a synthesized stereo score. No video generation models, no Blender, no Remotion.</em>
</p>

<p align="center">
  <a href="https://x.com/Jimosax/status/2127275816841310270"><strong>Watch the full 32-second film, with sound, on X</strong></a>
</p>

**Why from scratch?** Whatever an agent is handed shows up in the film. In 19 test runs of one prompt, starter code copied itself into all 10 films that saw it and none of the 9 that didn't, and the films agents built in Blender or a video framework were weaker than the ones they wrote from scratch. So the recommended setup below has the agent write the renderer and the stereo score for each film itself, on one clock: that is where the range of looks above comes from, and why the sound hits when the picture does.

---

## Install

In a terminal with Node.js (works with Claude Code, Codex, Cursor, Gemini CLI, GitHub Copilot, OpenCode, and any agent that reads [Agent Skills](https://agentskills.io)):

```bash
npx skills add JamesDimachkie/make-the-film
```

Or copy [skills/make-the-film/](skills/make-the-film) directly into your agent's skills directory (`~/.claude/skills/make-the-film`, `~/.agents/skills/make-the-film`, or `.agents/skills/make-the-film` inside a project).

## How it works

`make-the-film` governs **how** the agent works while leaving every creative decision — subject, aesthetic, pacing, renderer, and sound — to the maker. No palettes, fonts, tempos, or style templates are hardcoded.

[SKILL.md](skills/make-the-film/SKILL.md) is complete at 57 lines, by design. It replaced a 36,000-word skill that lost to a one-sentence prompt, and three sensible checks added later lost 5 of 6 blind comparisons and came back out. It stays one working loop instead of a growing library of presets.

| Step | What the agent does | Done when |
|---|---|---|
| **What counts** | Picks an animate subject where things act, react, and change one another rather than a static object turning under nice light. | Subject has real motion and causality. |
| **1. Find what happens** | States the film in two sentences (`"this happens, so that happens"`) and renders a first image within minutes. | Causal arc locked and a first frame inspected. |
| **2. Proof your biggest doubt** | Tests the riskiest visual, contact point, or transition cheaply before building out the rest. | Doubt confirmed or staging revised from what the test showed. |
| **3. Build to a workprint** | Gets the full timeline running end to end with synced sound early, keeping the workprint as a baseline. | Full cut plays end to end with sound and inspected frames. |
| **4. Look, name, change** | Inspects where films break (first frame, last frame, every join, fast motion, small text), names what a viewer would miss, and fixes the root cause. | Nothing unresolved remains across the cut. |
| **5. Deliver what you saw** | Verifies the exported file by measurement (clean decode, exact duration, A/V sync, loudness/peak headroom) and by eye on decoded frames, reporting unheard audio honestly. | Clean master + editable sources verified on the final file. |

## Usage

Give your coding agent one or two plain sentences describing what you want and let it load `make-the-film`:

> Make a fast-paced 10-second animated miniature world or character piece with an instant frame-one hook and a twist payoff.

Below a `---` divider, one operational note is recommended and one is optional:

- **Custom renderer (recommended, for the widest visual range):** Tell the agent to write the renderer for the film in its own code (using low-level libraries such as NumPy, OpenGL/GLSL, CUDA, Skia, Cairo, or Pillow, with `ffmpeg` for encoding) rather than reaching for a 3D package or video framework.
- **Workprint gate (optional):** Ask for a lower-resolution workprint with synced stereo sound (for example, `960x540`) and pause for review before rendering a `1920x1080` master.

See [examples/prompts.md](examples/prompts.md) for more starting prompts.

## Repository layout

```text
make-the-film/
├── skills/make-the-film/
│   ├── SKILL.md          # 57-line core five-step workflow
│   └── TOOLING.md        # Cloud/local GPU headroom, headless NVIDIA EGL, ffmpeg checks
├── examples/
│   └── prompts.md        # Sample open briefs and workflow notes
└── .github/
    ├── media/            # README hero banner and animated showcase preview
    ├── scripts/          # Automated skill structure and hygiene checks
    └── workflows/ci.yml  # GitHub Actions validation
```

## Requirements

- `ffmpeg` and `ffprobe` on `PATH`
- **Recommended for best results: a strong local or cloud NVIDIA GPU** (for example an L4, A100, H100, or RTX workstation/cloud VM with headless EGL or CUDA; see [skills/make-the-film/TOOLING.md](skills/make-the-film/TOOLING.md)). Fast GPU frame times let the agent iterate freely on complex shaders, volumetric effects, and motion blur across multiple review passes instead of settling for one slow CPU render. CPU-only machines work too, especially for crisp 2D, pixel, or vector films.
- **No strong GPU of your own?** [colab-gpu](https://github.com/JamesDimachkie/colab-gpu) is a companion skill: your agent rents a Google Colab GPU through Google's own Colab MCP server, on your Colab plan, runs the renders there, and brings every frame home.

## Contributing, security, and license

- [CONTRIBUTING.md](CONTRIBUTING.md) — evidence-based changes, no aesthetic parameter creep, and local validation (`python .github/scripts/check_skill.py`).
- [SECURITY.md](SECURITY.md) — execution scope (your machine or a cloud runtime you connect) and private vulnerability reporting.
- [CHANGELOG.md](CHANGELOG.md) — release history.
- [LICENSE](LICENSE) — Apache-2.0.
