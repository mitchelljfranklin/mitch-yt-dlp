# pywebview prototype (review only)

An experimental desktop front end for Mitch-yt-dlp built with
[pywebview](https://pywebview.flowrl.com/) and the approved mockup under
[`docs/mockups/pywebview/`](mockups/pywebview/index.html).

The shipped ttkbootstrap app (`src/main.py`, `src/app.py`) and its packaging are
**unchanged**. Nothing in this prototype is wired into `src/main.py`,
`build.spec`, or `requirements.txt` yet.

## Run it

From the repository root (the bundled FFmpeg under `bin/` is found relative to
the current directory):

```powershell
pip install -r requirements-webview.txt   # existing runtime deps + pywebview 6.x
python setup_ffmpeg.py                    # skip if bin/ffmpeg.exe already exists
python src/web_main.py
```

`requirements-webview.txt` is optional and only adds `pywebview>=6,<7` on top of
`requirements.txt`. Set `MITCH_WEBVIEW_DEBUG=1` before launching to enable the
webview developer tools.

The prototype stores its own preferences and archive so trying it never changes
the Tk app's settings:

| File | Purpose |
|---|---|
| `%APPDATA%\Mitch-yt-dlp\webview-settings.json` | Prototype preferences |
| `%APPDATA%\Mitch-yt-dlp\archive.txt` | "Skip already downloaded" archive |
| `%APPDATA%\Mitch-yt-dlp\settings.json` | Existing Tk app preferences (untouched) |

## What works

- **Live preview** — yt-dlp extraction before download; title, uploader, views,
  duration, thumbnail, extractor, playlist count, and approximate size.
- **Format picker** — Best quality, 1080p, 720p, Audio only (MP3 192, M4A 256,
  Opus 160, or original audio).
- **Playlist scope** — whole playlist, this video only, or picked items
  (`1-5, 8, 12`); bare playlist links cannot pick "This video only".
- **Finishing touches** — English subtitles (manual + optional auto-generated),
  embed subtitles, embed thumbnail, metadata + chapters, SponsorBlock
  (`sponsor`, `intro`, `selfpromo`), and skip already downloaded.
- **Advanced** — cookies from Edge/Chrome/Firefox, speed limit (`5 MB/s`),
  parallel fragments (1–16), clip range (`00:30-12:00`), and filename template.
- **Output folder** — remembered path, native Browse dialog, Open in Explorer.
- **Queue** — sequential background worker, live progress/speed/ETA/bytes,
  playlist progress, Stop (cooperative cancel), and remove waiting/finished
  items. Failures stay in the queue with yt-dlp's cleaned error message.
- **About dialog** — app, yt-dlp, FFmpeg status, settings/archive paths, and
  "Reset saved preferences".
- **Clipboard Paste** — reads Windows clipboard text and previews it.

## Known limits / not done yet

- This is a review prototype, not a release: no EXE bundling yet. `webview_app.py`
  resolves `src/web/` in development and `sys._MEIPASS/web` when frozen, so
  `build.spec` only needs to add `src/web` to `datas` when the prototype is
  approved.
- The "Custom format" label is visual only; format presets are fixed.
- Subtitle languages are fixed to English (`en.*`), format `srt/vtt/best`.
- SponsorBlock categories are fixed to `sponsor`, `intro`, `selfpromo`.
- The queue is sequential: one active download at a time, with parallel
  fragments inside that download. Stop cancels cooperatively, so it may take
  until the current callback/fragment before ending.
- Preview and downloads need network access; YouTube may ask for cookies from
  the Advanced panel on networks it challenges with "confirm you're not a bot".
- No commit or integration has been made; everything here is uncommitted work
  for review.

## Files

| Path | Role |
|---|---|
| `src/web_main.py` | Prototype entry point (`python src/web_main.py`) |
| `src/webview_app.py` | pywebview window runner and JS bridge (`WebApi`) |
| `src/web_downloader.py` | Preview extraction, request validation, yt-dlp option building, download queue |
| `src/web_settings.py` | Prototype settings/archive paths and validation |
| `src/web/index.html`, `styles.css`, `app.js`, `logo.png` | Functional UI derived from the mockup |
| `requirements-webview.txt` | Optional pywebview dependency |
| `docs/mockups/pywebview/` | Approved visual mockup and feature board |

## Tests

The new modules are covered by headless tests (no GUI, no network):

```powershell
python -m pytest
python -m ruff check src tests setup_ffmpeg.py
python -m ruff format --check src tests setup_ffmpeg.py
```

`tests/test_web_settings.py`, `tests/test_web_downloader.py`, and
`tests/test_webview_app.py` cover settings validation, parsing, option mapping,
preview fallbacks, queue lifecycle/cancellation, folder/clipboard bridge calls,
and the window runner without requiring pywebview to be installed.
