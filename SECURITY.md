# Security Policy

---

## Reporting a Vulnerability

If you discover a security vulnerability in Mitch-yt-dlp, please **do not** open a public GitHub issue. Instead:

1. Email the maintainer at **mitchelljfranklin** at GitHub's domain, or
2. Use GitHub's [private vulnerability reporting](https://github.com/mitchelljfranklin/mitch-yt-dlp/security/advisories/new) feature.

You can expect:

- **Acknowledgment** within 48 hours
- A **status update** within 5 business days
- A **fix or mitigation** as soon as possible, depending on severity
- **Credit** in the release notes (unless you prefer to remain anonymous)

## Scope

The security policy covers:
- The Mitch-yt-dlp application code in this repository (Python bridge, download engine, and HTML/CSS/JavaScript UI)
- The PyInstaller build configuration
- The bundled FFmpeg distribution and checksum verification pipeline (`setup_ffmpeg.py`)
- The bundled Deno runtime and yt-dlp extras packaging configuration

The policy does **not** cover:
- Vulnerabilities in upstream dependencies (yt-dlp, yt-dlp-ejs, pywebview, WebView2, pythonnet, Deno, FFmpeg) — those should be reported to their respective maintainers. We track upstream advisories and update dependencies promptly.
- Issues caused by misconfiguration of the user's operating system or network

## Dependency management

| Dependency | Upstream | Constraint |
|---|---|---|
| yt-dlp | [yt-dlp/yt-dlp](https://github.com/yt-dlp/yt-dlp) | `yt-dlp[default,deno]>=2024.0` (unpinned by design; latest stable resolved on release) |
| yt-dlp-ejs | [yt-dlp/ejs](https://github.com/yt-dlp/ejs) | Installed with yt-dlp's `default` extra and bundled in the EXE |
| Deno | [deno.com](https://deno.com/) | Installed with yt-dlp's `deno` extra (`>=2.9.8`) and bundled in the EXE |
| pywebview | [r0x0r/pywebview](https://github.com/r0x0r/pywebview) | `>=6,<7` |
| Python | [python.org](https://www.python.org/) | 3.14 |
| PyInstaller | [pyinstaller/pyinstaller](https://github.com/pyinstaller/pyinstaller) | `>=6.22.3,<7` |
| FFmpeg | [gyan.dev builds](https://www.gyan.dev/ffmpeg/builds/) | Latest essentials build (SHA-256 verified) |

We monitor [Dependabot](https://docs.github.com/en/code-security/dependabot) alerts and update dependencies in a timely manner.

## Build integrity

- The **official EXE** is built via the [Release workflow](.github/workflows/release.yml) (after the [Build workflow](.github/workflows/build.yml) passes on the commit) from the source in this repository. You can verify the artifact by comparing its SHA-256 hash with the `.sha256` file attached to each release produced by the current workflow, or with a local build; older releases created before checksum generation may not include a `.sha256` asset.
- The `setup_ffmpeg.py` script downloads FFmpeg **only** from gyan.dev over HTTPS and verifies the published SHA-256 checksum before extraction. The download is ephemeral — the zip is deleted after extraction.
- The interface assets (`src/web/`) are bundled into the EXE at build time and no remote scripts or styles are loaded. Preview thumbnails are loaded directly from the URL returned by yt-dlp, and SponsorBlock (when enabled) queries `sponsor.ajay.app`; see [PRIVACY.md](PRIVACY.md).

## Supported versions

Only the latest release is actively supported. We encourage all users to update promptly.

---

*For questions that are not security-sensitive, open a [discussion](https://github.com/mitchelljfranklin/mitch-yt-dlp/discussions) or a regular [issue](https://github.com/mitchelljfranklin/mitch-yt-dlp/issues).*
