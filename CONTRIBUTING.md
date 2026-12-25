# Contributing to Mitch-yt-dlp

Thanks for your interest in contributing!

## Reporting Bugs

1. Search [existing issues](https://github.com/mitchelljfranklin/mitch-yt-dlp/issues) first
2. Use the **Bug Report** template when opening a new issue
3. Include:
   - Your Windows version
   - Steps to reproduce
   - The URL you tried to download (if shareable)
   - The app version shown in the title-bar pill / About dialog
   - Any error messages shown
   - The yt-dlp version shown in the top-right of the window

## Feature Requests

Use the **Feature Request** template and describe:
- What problem the feature solves
- How you'd expect it to work
- Any relevant mockups or examples

## Development Setup

Python 3.14 or newer is required (the same version CI builds with). The app also needs the Microsoft Edge WebView2 Runtime, which ships with Windows 11 and most Windows 10 systems.

```powershell
git clone https://github.com/mitchelljfranklin/mitch-yt-dlp
cd mitch-yt-dlp
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements-dev.txt
python setup_ffmpeg.py
python src/main.py
```

`requirements-dev.txt` adds pytest and a pinned ruff on top of the runtime
dependencies, so local checks match CI exactly. `requirements.txt` includes
`pywebview>=6,<7` (plus its Windows `pythonnet`/`clr_loader` dependencies) and
`yt-dlp[default,deno]>=2024.0` (EJS solver scripts, optional libraries, and the
Deno runtime).

The dev app must be launched from the repository root so it finds
`bin/ffmpeg.exe`. Set `MITCH_WEBVIEW_DEBUG=1` to open WebView2 developer tools.

## Checks

Run these before opening a pull request (CI runs the same commands):

```powershell
ruff check src tests setup_ffmpeg.py verify_build.py
ruff format --check src tests setup_ffmpeg.py verify_build.py
pytest
python -m PyInstaller build.spec
python verify_build.py
```

`build.spec` fails if `bin/ffmpeg.exe`, `bin/ffprobe.exe`, `icon.ico`, any of
the four required web files (`index.html`, `styles.css`, `app.js`, `logo.png`),
or the Deno runtime is missing, so install `requirements.txt` and run
`setup_ffmpeg.py` first. PyInstaller intermediates land in `build/build/`; the
finished EXE is `dist/Mitch-yt-dlp.exe`.

## Project Structure

```
mitch-yt-dlp/
├── src/
│   ├── main.py           # Entry point
│   ├── webview_app.py    # pywebview window + JavaScript bridge
│   ├── web_downloader.py # Preview, option building, queue, yt-dlp helpers
│   ├── web_settings.py   # Preference persistence (%APPDATA%)
│   ├── version.py        # APP_VERSION, kept in sync with release tags
│   └── web/              # index.html, styles.css, app.js, logo.png
├── tests/                # pytest suite (no GUI/network required)
├── images/               # README logo and screenshot
├── bin/                  # FFmpeg binaries (populated by setup_ffmpeg.py)
├── pyproject.toml        # ruff + pytest configuration
├── requirements.txt      # Runtime/build dependencies
├── requirements-dev.txt  # Runtime deps + pinned ruff/pytest
├── setup_ffmpeg.py       # Downloads and SHA-256-verifies FFmpeg Windows builds
└── build.spec            # PyInstaller packaging config
```

## Code Style

- **Human-readable names** — no single-letter variables (use `error` not `e`, `percentage` not `pct`, `options` not `opts`)
- Every Python function and class must have a **docstring** describing what it does
- Keep UI/bridge logic in `webview_app.py` and `src/web/`, download logic in `web_downloader.py`, and preferences in `web_settings.py`
- **Threading**: yt-dlp work runs on the queue worker thread; progress and queue updates reach the page as `handleEvent` bridge events, and JavaScript updates the DOM on the page side
- Use module-level constants for intervals, limits, status values, and event names — no magic numbers
- Imports inside `src/` are flat (`from web_downloader import DownloadQueue`) because both `main.py` and `build.spec` add `src/` to the import path
- Keep the UI dependency-free (vanilla HTML/CSS/JS, no bundler)
- Test on Windows before submitting a PR

## Pull Requests

1. Fork the repo and create a feature branch
2. Make your changes and run the checks above
3. Test that `python -m PyInstaller build.spec` produces a working EXE
4. Open a PR with a clear description

## Releases

Releases are built by `.github/workflows/release.yml` when a `v*` tag is pushed:

1. Bump `APP_VERSION` in `src/version.py` (four-part, e.g. `2.1.0.1`) — and its docstring
2. Commit and push to `main`
3. Tag and push the matching version (run as two commands; Windows PowerShell 5.1 does not support `&&`):

   ```powershell
   git tag v2.1.0.1
   git push origin v2.1.0.1
   ```

The workflow refuses to publish if the tag and `APP_VERSION` disagree. Its
read-only build job installs with `pip install --upgrade`, runs lint/tests,
builds the EXE, generates the SHA-256 checksum, and uploads both as artifacts.
A separate publish job with `contents: write` creates or updates a **draft**
GitHub release, stamps the resolved Python, yt-dlp, pywebview, Deno, and FFmpeg
versions into the notes, uploads `Mitch-yt-dlp.exe` and
`Mitch-yt-dlp.exe.sha256`, and publishes the release last. Each release
bundles the newest stable yt-dlp and pywebview from PyPI.

Published tags are immutable. The `Protect release tags` ruleset rejects moving
or deleting anything matching `v*`, and the `Protect main` ruleset rejects
force-pushes to and deletion of the default branch. If you tag the wrong commit,
delete the tag first — that also fails, so disable the ruleset temporarily in
**Settings → Rules → Rulesets**, fix the tag, and re-enable it. Avoid the
situation by checking out the intended commit before tagging.

## Questions?

Open a [discussion](https://github.com/mitchelljfranklin/mitch-yt-dlp/discussions) or email the maintainer.
