# Privacy Policy

*Last updated: December 2026*

Mitch-yt-dlp is a **local desktop application** — it runs entirely on your machine. Your privacy is a core design principle.

---

## What Mitch-yt-dlp does NOT do

- **No telemetry** — the app does not send usage data, analytics, crash reports, or any diagnostic information back to the developer or any third party.
- **No data collection** — nothing you type into the UI (URLs, folder paths, options) is ever sent anywhere by the app.
- **No network requests of its own** — the app never contacts the internet on its own. Previewing and downloading are performed by [yt-dlp](https://github.com/yt-dlp/yt-dlp) only when you press Preview or Start download, and the interface itself is loaded from files bundled with the app.
- **No third-party trackers or ads** — the application contains no advertising, tracking pixels, or embedded analytics.

## What does happen

### Network activity by yt-dlp

When you preview or start a download, yt-dlp makes HTTP/HTTPS requests to the video platform you provided (YouTube, Vimeo, etc.) to fetch metadata and media streams. These are the same requests yt-dlp would make from the command line. Mitch-yt-dlp does not intercept, log, or redirect them.

If you enable **Cookies from browser**, yt-dlp reads cookies from the browser profile you selected on this PC and sends them only to the sites involved in that request. If you choose a **Cookies file**, yt-dlp reads that local Netscape-format file directly. In both cases the cookies stay on your PC; Mitch-yt-dlp stores only the selected browser name or file path in its settings and never copies or uploads cookie contents.

### Files written to disk

- Downloaded media is saved to the **output folder you chose**.
- Preferences (output folder, format, toggles, advanced fields) are saved to `%APPDATA%\Mitch-yt-dlp\webview-settings.json`.
- If **Skip already downloaded** is enabled, downloaded video IDs are recorded in `%APPDATA%\Mitch-yt-dlp\archive.txt`.
- yt-dlp may cache extracted information in its standard cache directory (`%APPDATA%\yt-dlp/`). This is a feature of yt-dlp itself, not something Mitch-yt-dlp adds.
- The window uses the Microsoft Edge WebView2 Runtime, which keeps its own local browser data as part of the pywebview shell.
- No logs are persisted by the app — status messages and toasts are ephemeral and disappear when you close the app.

### FFmpeg bundling

The standalone EXE includes [FFmpeg](https://ffmpeg.org/) binaries obtained from the trusted [gyan.dev](https://www.gyan.dev/ffmpeg/builds/) Windows builds. FFmpeg runs locally on your machine for audio conversion, embedding, SponsorBlock cuts, and clip trimming, and does not communicate over the network.

## Your control

- You can **audit the source code** — the entire application is open-source (MIT). See [src/](../src/).
- You can **delete saved data** at any time by removing `%APPDATA%\Mitch-yt-dlp\` or using **Reset saved preferences** in the About dialog.
- You can **build from source** instead of using the pre-built EXE if you prefer, using `python -m PyInstaller build.spec`.
- You can **block the app in your firewall** — the download functionality will still work, as yt-dlp only needs outbound HTTPS to the video platforms.

## Questions?

Open a [discussion](https://github.com/mitchelljfranklin/mitch-yt-dlp/discussions) or a [GitHub issue](https://github.com/mitchelljfranklin/mitch-yt-dlp/issues).
