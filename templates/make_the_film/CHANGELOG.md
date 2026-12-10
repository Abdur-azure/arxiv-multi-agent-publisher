# Changelog

## [Unreleased]

- `README.md` links to the full announcement film with sound.
- `README.md` says why: renderers are written from scratch and `SKILL.md` is complete at 57 lines, with the test results behind both. The custom-renderer note is now recommended.
- `README.md` links to [colab-gpu](https://github.com/JamesDimachkie/colab-gpu), a companion skill for agents without a strong GPU.
- Fixed the `TOOLING.md` contact-sheet command, which stopped at the first 15 seconds of a film. It now writes paginated sheets (`sheet-%03d.png`) across the full clip.
- `TOOLING.md` says which GPUs have a video encoder: `h264_nvenc` fails on compute-only GPUs such as the A100, where `libx264` is the encoder to use.
- `TOOLING.md` prepends the NVIDIA library directory to `LD_LIBRARY_PATH` in place of overwriting the variable.
- `SECURITY.md` covers cloud runtimes as well as local ones.
- CI uses current `actions/checkout` and `actions/setup-python` releases, and `check_skill.py` also checks the "complete at 57 lines" claim.

## [1.0.0] - 2026-11-29

- Initial `make-the-film` Agent Skill (`skills/make-the-film/SKILL.md` and `skills/make-the-film/TOOLING.md`).
- Five-step visual production loop: find what happens, proof your biggest doubt, build to a workprint, look/name/change, and deliver verified picture and sound.
- Local and cloud GPU headroom guidance, headless Linux NVIDIA EGL setup, `ffmpeg` decode/loudness/contact-sheet checks, and explicit reporting for unheard audio in `TOOLING.md`.
- Hero banner, animated showcase preview, example prompts, contributing guide, security policy, and automated repository validation (`check_skill.py`).
