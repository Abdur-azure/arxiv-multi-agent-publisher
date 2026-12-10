# Contributing

`make-the-film` stays effective by staying short, process-focused, and free of aesthetic defaults.

## What makes a good change

- **Evidence over preference.** Every addition to `SKILL.md` or `TOOLING.md` should trace to a concrete failure mode or verified measurement (broken frames, sync drift, GPU context fallbacks, or real encode artifacts), not personal style rules.
- **No aesthetic parameter creep.** Do not hardcode palettes, frame rates, fonts, durations, tempos, camera recipes, or stock visual motifs into `SKILL.md`. The maker decides what the film is; the skill only guides how to work.
- **Keep `SKILL.md` short.** Put host-specific commands, rendering traps, and verification recipes in `TOOLING.md` rather than bloating `SKILL.md`.
- **Keep the method engine-agnostic.** Avoid locking the skill to a single framework or vendor.

## Checks before opening a pull request

Run the repository validation script from the root directory:

```bash
python .github/scripts/check_skill.py   # python3 where there is no python command
```

CI runs this script automatically on pushes to `main` and on pull requests.

## Privacy

Never commit personal data, credentials, private media, unreleased footage, or material you do not have the right to publish.

## License

By contributing, you agree that your contributions are licensed under Apache-2.0, the license of this repository.
