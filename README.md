<p align="center">
  <a href="images/MitchYTLogo.png">
    <img src="images/MitchYTLogo.png" alt="Mitch YT-DLP Logo" height="110">
  </a>
</p>

<h1 align="center">Mitch-yt-dlp</h1>

<p align="center">
  <strong>A modern Windows GUI for <a href="https://github.com/yt-dlp/yt-dlp">yt-dlp</a></strong>
</p>

<p align="center">
    <a href="https://github.com/mitchelljfranklin/mitch-yt-dlp/releases">
      <img src="https://img.shields.io/github/v/release/mitchelljfranklin/mitch-yt-dlp?color=blue&style=for-the-badge" alt="Version">
    </a>
    <a href="https://github.com/mitchelljfranklin/mitch-yt-dlp/blob/main/LICENSE">
      <img src="https://img.shields.io/github/license/mitchelljfranklin/mitch-yt-dlp?color=blue&style=for-the-badge" alt="License">
    </a>
    <a href="https://github.com/mitchelljfranklin/mitch-yt-dlp">
      <img src="https://img.shields.io/github/stars/mitchelljfranklin/mitch-yt-dlp?color=gold&style=for-the-badge" alt="GitHub stars">
    </a>
    <br />
    <a href="https://github.com/mitchelljfranklin/mitch-yt-dlp/releases">📦 What's new</a>
</p>

---

## Features

- **Modern desktop interface** — a dark, focused pywebview window with a native WebView2 renderer and a built-in app logo
- **Live preview** — paste a link and see the title, channel, duration, thumbnail, playlist count, and estimated size (for Best quality) before downloading
- **Download presets** — Best quality, 1080p, 720p, or Audio only (MP3, M4A, Opus, or original audio)
- **Video container choice** — Auto keeps the best streams (often WebM for YouTube), or pick MP4 (most compatible), MKV, or WebM; FFmpeg remuxes single-format files when needed
- **Playlist control** — download a whole playlist, just the video in a mixed link, or picked items like `1-5, 8, 12`
- **Finishing touches** — English subtitles (manual + auto-generated, optional embed), embedded thumbnail, metadata + chapters, SponsorBlock cuts, and an archive for skipping videos you already downloaded
- **Power tools** — cookies from Brave, Edge, Chrome, Firefox, Chromium, Opera, or Vivaldi, a Netscape-format `cookies.txt` file option, friendly speed limits (`5 MB/s`), parallel fragments, clip ranges (`00:30-12:00`), and filename templates
- **Live download queue** — speed, ETA, bytes, playlist progress, per-item status, Stop for cooperative cancellation, and remove for waiting or finished items
- **Clear failure reporting** — playlists keep going, and failed items stay in the queue with yt-dlp's cleaned error message
- **Remembers your setup** — output folder, format, toggles, advanced fields, and archive are restored on the next launch
- **Standalone `.exe`** — no Python installation needed; yt-dlp (with default extras), a Deno JavaScript runtime, pywebview, and FFmpeg are bundled

## Quick Start

### Option 1: Download the EXE (recommended)

Grab the latest `Mitch-yt-dlp.exe` from [Releases](https://github.com/mitchelljfranklin/mitch-yt-dlp/releases) — no Python setup required.

Mitch-yt-dlp uses the **Microsoft Edge WebView2 Runtime** for its window. It is included with Windows 11 and most Windows 10 installations; if it is missing, install the Evergreen Runtime from [Microsoft](https://developer.microsoft.com/microsoft-edge/webview2/).

If YouTube asks you to confirm you are not a bot, cookies are optional. On Windows, Edge/Chrome/Brave cookies are protected by App-Bound Encryption and may fail to load directly; export a Netscape-format `cookies.txt` file from your signed-in browser (for example with the “Get cookies.txt LOCALLY” extension) and choose it under **Advanced → Cookies file**, leaving **Cookies from browser** on None. Firefox cookies can be read directly when Firefox is installed.

### Option 2: Run from source

```powershell
git clone https://github.com/mitchelljfranklin/mitch-yt-dlp
cd mitch-yt-dlp
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
python setup_ffmpeg.py
python src/main.py
```

Run `python src/main.py` from the repository root so the development app finds the bundled FFmpeg binaries in `bin/`.

## Building from source

```powershell
# Install runtime + build dependencies
pip install -r requirements-dev.txt

# Download FFmpeg Windows binaries (required by build.spec)
python setup_ffmpeg.py

# Build the standalone EXE
python -m PyInstaller build.spec
# Verify bundled UI, FFmpeg, Deno, and yt-dlp extras
python verify_build.py
# Output: dist\Mitch-yt-dlp.exe
```

`build.spec` fails loudly when `bin/ffmpeg.exe`, `bin/ffprobe.exe`, `icon.ico`, the four required web UI files under `src/web/` (`index.html`, `styles.css`, `app.js`, `logo.png`), or the Deno runtime from `requirements.txt` are missing.

## How it works

Mitch-yt-dlp imports [yt-dlp](https://github.com/yt-dlp/yt-dlp) as a Python
library rather than shelling out to a CLI process. The interface is plain
HTML/CSS/JavaScript rendered by [pywebview](https://pywebview.flowrl.com/) in
a native Windows WebView2 window, with a small Python bridge for previews,
settings, folders, clipboard access, and the download queue.

| Component | Technology |
|---|---|
| UI Framework | [pywebview](https://pywebview.flowrl.com/) 6 (WebView2 / Edge Chromium) |
| Interface | HTML, CSS, and vanilla JavaScript in `src/web/` |
| Download Engine | [yt-dlp](https://github.com/yt-dlp/yt-dlp) (Python API with `default` extras and `yt-dlp-ejs`) |
| YouTube JS runtime | [Deno](https://deno.com/) (bundled in EXE) |
| Audio & media processing | [FFmpeg](https://ffmpeg.org/) (bundled in EXE) |
| Packaging | [PyInstaller](https://pyinstaller.org/) |

![Mitch-yt-dlp interface](images/app.png)

## Requirements

- **Windows 10/11** (64-bit)
- **Microsoft Edge WebView2 Runtime** (preinstalled on Windows 11 and most Windows 10 systems)
- **For source installs**: Python 3.14+, plus FFmpeg and FFprobe in `bin/` (via `setup_ffmpeg.py`) or on `PATH` for merging separate video/audio streams, video container remuxing, audio conversion, embeds, SponsorBlock, and clip trimming. Video downloads require FFmpeg; `requirements.txt` installs yt-dlp's default extras and Deno for YouTube JavaScript challenges.

  The released EXE bundles Python, yt-dlp, Deno, pywebview, and FFmpeg — no other dependencies.

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md) for guidelines on reporting bugs, requesting features, and submitting PRs.

While I believe AI can be a powerful tool for development—and I personally use 'Mitch-AI' to help manage documentation and reviews—it must remain a tool in the hands of a capable developer. In this project, you are the pilot; you are responsible for coding, confirming, and refining your contributions. To help those using AI tools, I've created an AGENTS.md file specifically for your assistants to follow. Please ensure your agent adheres to these guidelines, as non-compliant code will be rejected regardless of how well it functions. Most importantly, please ensure you fully understand the code you are submitting; a 'black box' approach where AI generates code that the human contributor doesn't understand is not permitted here.

## Privacy & Security

- [PRIVACY.md](PRIVACY.md) — what data the app does (and does not) collect
- [SECURITY.md](SECURITY.md) — how to report vulnerabilities

## License

MIT — see [LICENSE](LICENSE) for details.

---

<p align="center">
  Built with ❤️ using <a href="https://pywebview.flowrl.com/">pywebview</a> and <a href="https://github.com/yt-dlp/yt-dlp">yt-dlp</a>
</p>
