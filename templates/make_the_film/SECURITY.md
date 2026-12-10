# Security

`make-the-film` is a plain-text Agent Skill with no bundled server, network service, or telemetry. Any rendering, encoding, or audio synthesis runs in your agent's environment: your own machine, or a cloud runtime you connect.

Nothing is uploaded or published by the skill itself. If you connect a cloud runtime (for example with the [colab-gpu](https://github.com/JamesDimachkie/colab-gpu) companion skill), rendering runs on that provider's machine and files travel over that provider's API. Keep secrets, credentials, personal data, and private media out of any repository, cloud machine, or build directory you share.

## Reporting a vulnerability

Report security issues privately through GitHub's private vulnerability reporting on this repository (the Security tab, "Report a vulnerability"), rather than in a public issue. If private reporting is unavailable, open an issue requesting a private contact without disclosing exploit details.
