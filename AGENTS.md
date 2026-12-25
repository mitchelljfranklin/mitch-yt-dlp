# AGENTS.md

Windows-only desktop app: a pywebview (WebView2 / Edge Chromium) GUI wrapping yt-dlp's Python API. Five small Python modules under `src/`, static UI assets in `src/web/`, a headless pytest suite, and PyInstaller packaging. `requirements-dev.txt` + `pyproject.toml` + `build.spec` define the toolchain.

## Commands (PowerShell, from repo root)

```powershell
pip install -r requirements-dev.txt   # runtime deps + pinned ruff/pytest
python setup_ffmpeg.py                # required before building; needed for post-processing in dev
python src/main.py                    # run dev GUI (blocks until closed)
ruff check src tests setup_ffmpeg.py
ruff format --check src tests setup_ffmpeg.py
pytest                                # headless suite, no GUI or network
python -m PyInstaller build.spec      # -> dist\Mitch-yt-dlp.exe
```

- CI (`.github/workflows/build.yml`) runs lint → test → build on `windows-latest` / Python 3.14; local development uses the same 3.14 line.
- Every `uses:` is pinned to a full commit SHA with a trailing `# vX.Y.Z` comment, and the repo enables **Require SHA pinning** for Actions. Using a tag or branch ref (`actions/checkout@v7`) makes the workflow fail to start; bump pins via Dependabot's `github-actions` PRs, which preserve the comment format.
- `build.spec` resolves `src/main.py`, `src/web/`, `bin/`, and `icon.ico` relative to the **CWD** and **fails loudly** when `bin/ffmpeg.exe`/`ffprobe.exe`, the icon, or any web asset is missing. Run `setup_ffmpeg.py` and build from the repo root. Intermediates go to `build/build/` (named after the spec).
- `bin/*.exe`, `build/`, `dist/`, and all `*.exe` are gitignored; a populated `bin/` is a local prerequisite.
- Lint config is explicit in `pyproject.toml` and ruff is pinned. Ruff's defaults have changed between releases and once broke CI without a code change — change the rule list deliberately.
- The GUI needs the Microsoft Edge WebView2 Runtime on the machine running it. It is not needed in CI because tests are headless and the build job only packages files.

## Layout and wiring

- `src/main.py` — entrypoint; prepends `src/` to `sys.path`, then `from webview_app import run`.
- `src/webview_app.py` — pywebview bridge (`WebApi`) and window runner; imports `webview` lazily inside `choose_folder()`/`choose_cookies_file()`/`run()` so bridge tests run in CI without pywebview installed (tests stub `sys.modules["webview"]`).
- `src/web_downloader.py` — preview extraction, request validation, yt-dlp option building, `DownloadQueue`/`DownloadJob`, and shared yt-dlp helpers (`resolve_bundled_path`, `find_ffmpeg_location`, `is_ffmpeg_available`, `is_bare_playlist_url`, `DownloadLogger`, version/error helpers).
- `src/web_settings.py` — `%APPDATA%\Mitch-yt-dlp\webview-settings.json` load/save and `archive.txt` path; forgiving validation with exact type checks so JSON booleans cannot masquerade as ints. Cookie sources are `cookies_browser` (none, edge, chrome, brave, firefox, chromium, opera, vivaldi) and `cookies_file` (Netscape `cookies.txt` path). Video output is `format_key` (best, 1080, 720, audio) + `container` (auto, mp4, mkv, webm).
- `src/version.py` — `APP_VERSION` (four-part, currently `2.1.0.0`), must match the release tag `v<APP_VERSION>`.
- `src/web/` — `index.html`, `styles.css`, `app.js`, `logo.png`. No JS framework or build step. The page calls `window.pywebview.api` methods and receives events via `window.mitch.handleEvent(<json>)`.
- Imports are flat (`from web_downloader import DownloadQueue`), and there is intentionally no `src/__init__.py`. Both `main.py`'s `sys.path` hack and `pathex=["src"]` in `build.spec` depend on this.
- `DownloadQueue` runs one background daemon worker (`webview-download-queue`) and emits three event types through `on_event`: `queue` snapshots, throttled `progress` events (0.15 s), and `notice` toasts. `WebApi._send_event` forwards them with `window.evaluate_js("window.mitch && window.mitch.handleEvent(<json>)")`; worker events can arrive from the yt-dlp thread and are safe to send through `evaluate_js`, but the page DOM is only updated inside `handleEvent`.
- `WebApi._on_window_closing` sets `self._window = None` **before** `queue.cancel_all()` so closing never calls `evaluate_js` during teardown. Keep that ordering.
- `web_assets_directory()` resolves `sys._MEIPASS/web` when frozen and `src/web/` otherwise. `build.spec` bundles `(src/web -> web)`. `resolve_bundled_path()` uses `sys._MEIPASS` when frozen and otherwise the **CWD**, so the dev app must start from the repo root to find `bin/ffmpeg.exe`.
- Initial window is 1320×920 CSS pixels (client area ≈ 880 high so the full layout fits without scrolling); minimum size is 1024×720. Layout CSS is tuned for 1320×880 and drops to a single column below 1080 px width.

## Behaviour gotchas

- Cancellation is cooperative: `cancel()` sets the active job's event, checked in the yt-dlp progress hook, raising `yt_dlp.utils.DownloadCancelled`. Stop is not instant; `cancel_all()` cancels the active job and drops all queued jobs. The UI disables Stop only while cancelling with nothing waiting.
- `ignoreerrors: True` keeps playlists going. Errors are captured through `DownloadLogger` and attached to the job's `errors`; the queue shows "Failed · first error" plus a danger toast, and removes the item only when the user clicks remove. A non-zero yt-dlp return code without messages becomes a synthetic error (`yt-dlp exited with code N`).
- MP3/M4A/Opus mode sets `format: "bestaudio/best"` and adds `FFmpegExtractAudio` with the codec quality; "original audio" skips transcoding. Without the audio-only selector yt-dlp would fetch full video that is deleted after conversion.
- `requires_ffmpeg()` gates audio transcoding, embed thumbnail, embed metadata, SponsorBlock, clip ranges, and embedded subtitles on video formats. `validate_job_request()` rejects those requests when `is_ffmpeg_available()` is false (bundled binaries or anything on `PATH`). Subtitles on audio output still download sidecar files without embedding.
- "This video only" maps to `noplaylist`, which only picks the single video when the URL names **both** a video and a playlist (`watch?v=…&list=…`). A playlist-only URL still expands to every entry, so `is_bare_playlist_url()` rejects that combination up front. "Pick items" validates `1-5, 8, 12` (spaces around commas/ranges allowed) and passes `playlist_items` to yt-dlp.
- Preview uses one-video extraction (`noplaylist=True`) for normal links, flat extraction for bare playlists, and an extra flat lookup only to count entries when a watch URL also has a playlist hint. A playlist preview borrows the first entry's thumbnail/uploader only when the playlist itself lacks them; lookup failure leaves the video preview usable.
- **Video container**: `container` (`auto`, `mp4`, `mkv`, `webm`) is ignored for audio output. For video, `video_format_selector(format_key, container)` picks the format string: `auto` uses yt-dlp's default best selector (or the existing 1080/720 selectors), `mp4` prefers MP4/M4A streams (`[ext=mp4]`), `webm` restricts to WebM streams, and `mkv` keeps the unrestricted Auto selectors. Any non-auto container sets `merge_output_format` and adds `{"key": "FFmpegVideoRemuxer", "preferedformat": container}` so single-format downloads are remuxed too (the remuxer skips when the extension already matches). `requires_ffmpeg()` returns true for non-auto video containers. Auto on YouTube usually yields `.webm` (VP9/AV1 + Opus); MP4 is the compatibility choice; MKV can hold any streams.
- **yt-dlp Python API postprocessing**: plain keys such as `embedthumbnail`, `addmetadata`, `addchapters`, `embedsubtitles`, and `sponsorblock_remove` are CLI-translated options and are **ignored** by the `YoutubeDL` API unless `postprocessors` entries are supplied. `build_download_options()` builds the list explicitly, in CLI order: optional `FFmpegExtractAudio` (audio) or `FFmpegVideoRemuxer` (container) → `FFmpegEmbedSubtitle` (`already_have_subtitle=True`, video only) → `SponsorBlock` with `when: "after_filter"` + `ModifyChapters` (`remove_sponsor_segments`, `force_keyframes` when clipping) → `FFmpegMetadata` (`add_metadata`, `add_chapters`, `add_infojson=False`) → `EmbedThumbnail` (with `writethumbnail=True`). `EmbedThumbnail` is skipped for explicit `webm` and for `original` audio because those containers cannot hold cover art. Subtitles still download as sidecars when embedding is off or the format is audio.
- Advanced options map to: `cookiesfrombrowser` (a 1-tuple) or `cookiefile` (Netscape `cookies.txt`; **a cookies file takes precedence over a browser when both are supplied**, and the UI keeps them mutually exclusive by resetting the other when one is chosen), `ratelimit` (bytes/second parsed from friendly units), `concurrent_fragment_downloads` (omitted at 1), `download_ranges` + `force_keyframes_at_cuts` for clips, `download_archive` for skip-downloaded, and `outtmpl` from the output folder + validated filename template. `preview_url(url, cookie_options)` accepts `{cookies_browser, cookies_file}` so previews use the same cookie source as downloads.
- Cookie files are validated in `validate_cookies_file()` (must exist and start with `# Netscape HTTP Cookie File` or `# HTTP Cookie File`); `WebApi.choose_cookies_file()` picks them via `FileDialog.OPEN` and saves only the local path.
- Browser cookie extraction on current Windows Chromium browsers (Edge, Chrome, Brave) frequently fails because of **App-Bound Encryption** (`v20` cookies, yt-dlp issue 10927), and a running Edge/Chrome locks its cookie database (issue 7271). yt-dlp wraps these as the unhelpful `CookieLoadError("failed to load cookies")`, while the real detail is logged through `DownloadLogger.error`. `friendly_cookie_error()` and `collect_error_messages()` in `web_downloader.py` turn those into actionable guidance pointing to `cookies.txt` / Firefox; keep using them for preview and queue failures. Do not promise that picking Edge/Chrome/Brave cookies will work on Windows.
- Preview errors and download errors are cleaned with `clean_error_message()` (strips ANSI codes and the `ERROR:` prefix). Bridge methods return `{ok, error}` to JavaScript instead of raising.
- Clipboard Paste reads `CF_UNICODETEXT` through `user32`/`kernel32` with a short retry loop; `os.startfile` opens the output folder. Both return structured errors rather than throwing.
- `src/web/styles.css` has `[hidden] { display: none !important; }`; keep it, because several elements also have author `display` rules and rely on the `hidden` attribute.
- "Reset saved preferences" restores defaults but keeps the current output folder when it still exists. `save_settings()` also rejects missing/non-directory output paths and falls back to the current valid folder or Downloads.

## Tests

- Tests never create a webview window, never hit the network, and never touch the real user's `%APPDATA%` settings or clipboard.
- `test_web_settings.py` covers defaults, round-trips, malformed files, wrong types, allowed values, fragment limits, and path helpers.
- `test_web_downloader.py` covers parsing/validation, FFmpeg policy, yt-dlp option mapping, preview fallbacks, queue lifecycle/cancellation/removal, and shared yt-dlp helpers, using a fake `yt_dlp.YoutubeDL` and a thread-safe event collector.
- `test_webview_app.py` covers assets, bootstrap, settings, folder/dialog/open-folder/clipboard bridge calls, window closing, and `run()` using a fake `webview` module in `sys.modules`.
- `test_setup_ffmpeg.py` covers FFmpeg archive validation/extraction and cleanup. `pyproject.toml` sets `pythonpath = [".", "src"]`, so imports work without installing a package.

## Conventions (see CONTRIBUTING.md)

- Docstring every function and class; no single-letter names (`error`, not `e`); module-level constants instead of magic numbers.
- Keep UI/bridge logic in `webview_app.py` + `src/web/`, download logic in `web_downloader.py`, preferences in `web_settings.py`.
- Releases: bump `APP_VERSION` in `src/version.py` (and its docstring), push a matching `v*` tag. `.github/workflows/release.yml` re-runs lint/tests, verifies the tag matches `APP_VERSION`, installs yt-dlp/pywebview with `--upgrade` (newest stable PyPI releases), builds on Python 3.14, writes `dist/Mitch-yt-dlp.exe.sha256`, stamps the bundled Python/yt-dlp/pywebview/FFmpeg versions into the release notes, and attaches the EXE + checksum to the GitHub release.
- Repo rulesets block force-pushing/deleting `main` and moving/deleting `v*` tags. Never plan a release around rewriting history or re-tagging; if a tag is wrong, disable the ruleset in **Settings → Rules → Rulesets**, fix it, and re-enable.
