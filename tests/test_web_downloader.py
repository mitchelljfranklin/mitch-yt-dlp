import os
import threading
import time

import pytest
import yt_dlp

import web_downloader
from web_downloader import (
    STATUS_ACTIVE,
    STATUS_CANCELLED,
    STATUS_COMPLETED,
    STATUS_ERROR,
    STATUS_QUEUED,
    DownloadQueue,
    build_download_options,
    normalize_parallel_fragments,
    parse_clip_range,
    parse_rate_limit,
    parse_time_seconds,
    preview_url,
    requires_ffmpeg,
    validate_filename_template,
    validate_job_request,
    validate_playlist_items,
    validate_url,
)


def make_payload(tmp_path, **overrides):
    """Build a valid page payload pointing at *tmp_path* for override tests."""
    payload = {
        "url": "https://example.com/video",
        "output_directory": str(tmp_path),
        "format_key": "best",
        "container": "auto",
        "audio_codec": "mp3",
        "playlist_scope": "all",
        "playlist_items": "",
        "subtitles": False,
        "subtitle_auto": False,
        "subtitle_embed": False,
        "embed_thumbnail": False,
        "embed_metadata": False,
        "sponsorblock": False,
        "skip_downloaded": False,
        "cookies_browser": "none",
        "cookies_file": "",
        "speed_limit": "",
        "parallel_fragments": 4,
        "clip_range": "",
        "filename_template": "%(title)s.%(ext)s",
        "title": "",
        "thumbnail": "",
    }
    payload.update(overrides)
    return payload


def make_request(tmp_path, **overrides):
    """Build a validated-style request dictionary for option tests."""
    request = make_payload(tmp_path, **overrides)
    request.pop("title", None)
    request.pop("thumbnail", None)
    return request


def write_cookies_file(tmp_path, header="# Netscape HTTP Cookie File"):
    """Write a minimal Netscape cookies.txt file and return its path."""
    cookies_path = tmp_path / "cookies.txt"
    cookies_path.write_text(
        f"{header}\n.example.com\tTRUE\t/\tFALSE\t0\ttest_cookie\tvalue\n",
        encoding="utf-8",
    )
    return cookies_path


def make_fake_youtube_dl(download=None, progress_events=(), return_code=0):
    """Return a fake ``YoutubeDL`` class and a holder for its options/URLs."""
    holder = {}

    class FakeYoutubeDL:
        def __init__(self, options):
            self.options = options
            holder["options"] = options

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def download(self, urls):
            holder["urls"] = urls
            if download is not None:
                return download(self.options, urls, holder)
            for progress_data in progress_events:
                self.options["progress_hooks"][0](progress_data)
            return return_code

    return FakeYoutubeDL, holder


class EventCollector:
    """Thread-safe list of bridge events with a predicate waiter."""

    def __init__(self):
        self.events = []
        self._condition = threading.Condition()

    def __call__(self, event):
        with self._condition:
            self.events.append(event)
            self._condition.notify_all()

    def wait_for(self, predicate, timeout=5.0):
        """Return the first event matching *predicate* or fail on timeout."""
        deadline = time.monotonic() + timeout
        with self._condition:
            while True:
                for event in self.events:
                    if predicate(event):
                        return event
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise AssertionError(f"never received event: {self.events}")
                self._condition.wait(remaining)


def wait_for_job_status(collector, job_id, status, timeout=5.0):
    """Wait for a queue snapshot showing *job_id* with *status*."""
    return collector.wait_for(
        lambda event: (
            event.get("type") == "queue"
            and any(
                job["id"] == job_id and job["status"] == status
                for job in event.get("jobs", [])
            )
        ),
        timeout,
    )


@pytest.fixture
def patched_engine(monkeypatch, tmp_path):
    """Disable environment FFmpeg discovery and archive writes by default."""
    monkeypatch.setattr(web_downloader, "find_ffmpeg_location", lambda: None)
    monkeypatch.setattr(web_downloader, "is_ffmpeg_available", lambda: True)
    monkeypatch.setattr(
        web_downloader, "archive_file_path", lambda: str(tmp_path / "archive.txt")
    )


# ---------------------------------------------------------------------------
# Shared yt-dlp helpers
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "url",
    [
        "https://www.youtube.com/playlist?list=PL123",
        "https://www.youtube.com/playlist?list=PL123&index=4",
        "https://example.com/gallery?playlist_id=42",
    ],
)
def test_is_bare_playlist_url_detects_playlists_without_a_video(url):
    assert web_downloader.is_bare_playlist_url(url) is True


@pytest.mark.parametrize(
    "url",
    [
        "https://www.youtube.com/watch?v=abc123&list=PL123",
        "https://www.youtube.com/shorts/abc123?list=PL123",
        "https://www.youtube.com/embed/abc123?list=PL123",
        "https://www.youtube.com/live/abc123?list=PL123",
        "https://www.youtube.com/v/abc123?list=PL123",
        "https://youtu.be/abc123?list=PL123",
        "https://www.youtube.com/watch?v=abc123",
        "https://example.com/video",
        "https://soundcloud.com/artist/sets/album",
    ],
)
def test_is_bare_playlist_url_ignores_videos_and_unknown_urls(url):
    assert web_downloader.is_bare_playlist_url(url) is False


def test_clean_error_message_strips_colour_and_prefix():
    message = web_downloader.clean_error_message(
        "\x1b[0;31mERROR:\x1b[0m Video unavailable"
    )

    assert message == "Video unavailable"


def test_download_logger_records_only_cleaned_errors():
    logger = web_downloader.DownloadLogger()

    logger.debug("debug")
    logger.info("info")
    logger.warning("warning")
    logger.error("ERROR: \x1b[0;31mVideo unavailable\x1b[0m")

    assert logger.error_messages == ["Video unavailable"]


def test_resolve_bundled_path_prefers_pyinstaller_directory(tmp_path, monkeypatch):
    monkeypatch.setattr(web_downloader.sys, "_MEIPASS", str(tmp_path), raising=False)

    assert web_downloader.resolve_bundled_path("bin") == os.path.join(
        str(tmp_path), "bin"
    )


def test_find_ffmpeg_location_requires_both_binaries(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    binary_directory = tmp_path / "bin"
    binary_directory.mkdir()
    (binary_directory / "ffmpeg.exe").write_bytes(b"ffmpeg")

    assert web_downloader.find_ffmpeg_location() is None

    (binary_directory / "ffprobe.exe").write_bytes(b"ffprobe")

    assert web_downloader.find_ffmpeg_location() == str(binary_directory)


def test_is_ffmpeg_available_falls_back_to_path(monkeypatch):
    monkeypatch.setattr(web_downloader, "find_ffmpeg_location", lambda: None)
    available_programs = set()
    monkeypatch.setattr(
        web_downloader.shutil,
        "which",
        lambda name: rf"C:\ffmpeg\{name}.exe" if name in available_programs else None,
    )

    assert web_downloader.is_ffmpeg_available() is False

    available_programs.add("ffmpeg")
    assert web_downloader.is_ffmpeg_available() is False

    available_programs.add("ffprobe")
    assert web_downloader.is_ffmpeg_available() is True


def test_find_deno_runtime_prefers_bundled_copy(tmp_path, monkeypatch):
    deno_directory = tmp_path / "deno"
    deno_directory.mkdir()
    deno_executable = deno_directory / "deno.exe"
    deno_executable.write_bytes(b"deno")
    monkeypatch.setattr(web_downloader.sys, "_MEIPASS", str(tmp_path), raising=False)

    assert web_downloader.find_deno_runtime() == str(deno_executable)


def test_apply_js_runtime_options_uses_deno_path(monkeypatch):
    monkeypatch.setattr(
        web_downloader, "find_deno_runtime", lambda: r"C:\deno\deno.exe"
    )
    options = {}

    web_downloader.apply_js_runtime_options(options)

    assert options["js_runtimes"] == {"deno": {"path": r"C:\deno\deno.exe"}}


def test_apply_js_runtime_options_omits_runtime_when_missing(monkeypatch):
    monkeypatch.setattr(web_downloader, "find_deno_runtime", lambda: None)
    options = {}

    web_downloader.apply_js_runtime_options(options)

    assert "js_runtimes" not in options


@pytest.mark.parametrize(
    "message, cookie_source, expected",
    [
        (
            "Could not copy Chrome cookie database. See https://github.com/yt-dlp/yt-dlp/issues/7271",
            {"cookies_browser": "edge"},
            "database is locked",
        ),
        (
            "Failed to decrypt with DPAPI. See https://github.com/yt-dlp/yt-dlp/issues/10927",
            {"cookies_browser": "brave"},
            "App-Bound Encryption",
        ),
        (
            "could not find chrome cookies database in C:\\Users\\home\\AppData",
            {"cookies_browser": "chrome"},
            "Could not find Google Chrome cookies",
        ),
        (
            "failed to load cookies",
            {"cookies_browser": "none", "cookies_file": r"C:\cookies.txt"},
            "selected cookies file",
        ),
        (
            "failed to load cookies",
            {"cookies_browser": "brave", "cookies_file": r"C:\cookies.txt"},
            "selected cookies file",
        ),
        (
            "failed to load cookies",
            {"cookies_browser": "brave"},
            "Could not load cookies from Brave",
        ),
        ("Video unavailable", {"cookies_browser": "none"}, "Video unavailable"),
    ],
)
def test_friendly_cookie_error_translates_known_failures(
    message, cookie_source, expected
):
    friendly = web_downloader.friendly_cookie_error(message, cookie_source)

    assert expected in friendly


def test_collect_error_messages_prefers_logged_cookie_detail_over_generic():
    messages = web_downloader.collect_error_messages(
        RuntimeError("failed to load cookies"),
        [
            "Failed to decrypt with DPAPI. See https://github.com/yt-dlp/yt-dlp/issues/10927"
        ],
        {"cookies_browser": "brave", "cookies_file": ""},
    )

    assert len(messages) == 1
    assert "App-Bound Encryption" in messages[0]
    assert "failed to load cookies" not in messages[0]


def test_collect_error_messages_keeps_plain_errors():
    assert web_downloader.collect_error_messages(
        RuntimeError("network down"), [], {"cookies_browser": "none"}
    ) == ["network down"]
    assert web_downloader.collect_error_messages(
        None, ["ERROR: Video unavailable"], {"cookies_browser": "none"}
    ) == ["Video unavailable"]


# ---------------------------------------------------------------------------
# Parsing helpers
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text, expected",
    [
        ("5 MB/s", 5 * 1024**2),
        ("500 KB/s", 500 * 1024),
        ("1.5M", int(1.5 * 1024**2)),
        ("1000", 1000),
        (" 2 g ", 2 * 1024**3),
        ("1 MBytes", 1024**2),
    ],
)
def test_parse_rate_limit_accepts_friendly_rates(text, expected):
    assert parse_rate_limit(text) == expected


@pytest.mark.parametrize("text", ["", "   ", None])
def test_parse_rate_limit_blank_is_none(text):
    assert parse_rate_limit(text) is None


@pytest.mark.parametrize("text", ["fast", "0", "-5 MB/s", "5 X/s", "5 MB/sec extra"])
def test_parse_rate_limit_rejects_invalid_rates(text):
    with pytest.raises(ValueError):
        parse_rate_limit(text)


@pytest.mark.parametrize(
    "text, expected",
    [
        ("90", 90.0),
        ("1:30", 90.0),
        ("00:30", 30.0),
        ("01:02:03", 3723.0),
        ("1:02:03.5", 3723.5),
    ],
)
def test_parse_time_seconds(text, expected):
    assert parse_time_seconds(text) == expected


@pytest.mark.parametrize("text", ["", "abc", "1:60", "1:2:3:4", "-5", "1:2:60"])
def test_parse_time_seconds_rejects_invalid_times(text):
    with pytest.raises(ValueError):
        parse_time_seconds(text)


@pytest.mark.parametrize(
    "text, expected",
    [
        ("00:30-12:00", (30.0, 720.0)),
        ("30 to 90", (30.0, 90.0)),
        ("1:00:00–1:00:05", (3600.0, 3605.0)),
        ("10 — 20", (10.0, 20.0)),
    ],
)
def test_parse_clip_range(text, expected):
    assert parse_clip_range(text) == expected


@pytest.mark.parametrize("text", ["", "  ", None])
def test_parse_clip_range_blank_is_none(text):
    assert parse_clip_range(text) is None


@pytest.mark.parametrize(
    "text", ["12:00", "abc-def", "10-10", "20-10", "00:60-10:00", "1-2-3"]
)
def test_parse_clip_range_rejects_invalid_ranges(text):
    with pytest.raises(ValueError):
        parse_clip_range(text)


@pytest.mark.parametrize(
    "items, expected",
    [
        ("1-5, 8, 12", "1-5,8,12"),
        ("1", "1"),
        ("1 - 3 , 5", "1-3,5"),
        ("2,4,6", "2,4,6"),
    ],
)
def test_validate_playlist_items_accepts_numbers_and_ranges(items, expected):
    assert validate_playlist_items(items) == expected


@pytest.mark.parametrize(
    "items",
    [
        "",
        "  ",
        "abc",
        "1-5,",
        "1,,2",
        "1:5",
        "1 - -3",
        "1-",
        "1..3",
        "0",
        "0-3",
        "5-1",
        "1-0",
    ],
)
def test_validate_playlist_items_rejects_invalid_lists(items):
    with pytest.raises(ValueError):
        validate_playlist_items(items)


def test_validate_filename_template_defaults_for_blank():
    assert validate_filename_template("   ") == web_downloader.DEFAULT_FILENAME_TEMPLATE
    assert validate_filename_template(None) == web_downloader.DEFAULT_FILENAME_TEMPLATE


def test_validate_filename_template_accepts_relative_templates():
    assert (
        validate_filename_template("%(uploader)s/%(title)s.%(ext)s")
        == "%(uploader)s/%(title)s.%(ext)s"
    )


@pytest.mark.parametrize(
    "template",
    [
        r"C:\videos\%(title)s.%(ext)s",
        "/tmp/%(title)s.%(ext)s",
        r"\root\%(title)s.%(ext)s",
        "../%(title)s.%(ext)s",
        "a/../../b.%(ext)s",
        r"a\..\b.%(ext)s",
        "C:foo.%(ext)s",
        r"C:..\escape.%(ext)s",
    ],
)
def test_validate_filename_template_rejects_paths_outside_output(template):
    with pytest.raises(ValueError):
        validate_filename_template(template)


@pytest.mark.parametrize(
    "value, expected", [(4, 4), ("4", 4), (1, 1), (16, 16), (4.0, 4)]
)
def test_normalize_parallel_fragments_accepts_whole_numbers(value, expected):
    assert normalize_parallel_fragments(value) == expected


@pytest.mark.parametrize("value", [True, False, None, 0, 17, -1, "abc", 4.5, "4.5", 99])
def test_normalize_parallel_fragments_rejects_invalid_values(value):
    with pytest.raises(ValueError):
        normalize_parallel_fragments(value)


@pytest.mark.parametrize(
    "url",
    [
        "https://example.com/video",
        " http://example.com/watch?v=1 ",
        "https://youtu.be/abc",
    ],
)
def test_validate_url_accepts_http_links(url):
    assert validate_url(url) == url.strip()


@pytest.mark.parametrize(
    "url",
    [
        "",
        "example.com/video",
        "ftp://example.com/video",
        "https://",
        "file:///tmp/a.mp4",
    ],
)
def test_validate_url_rejects_other_inputs(url):
    with pytest.raises(ValueError):
        validate_url(url)


# ---------------------------------------------------------------------------
# Request validation and FFmpeg policy
# ---------------------------------------------------------------------------


def test_requires_ffmpeg_flags(tmp_path):
    audio_base = make_request(
        tmp_path,
        format_key="audio",
        audio_codec="original",
        embed_thumbnail=False,
        embed_metadata=False,
        subtitles=False,
        sponsorblock=False,
        clip_range="",
    )
    assert requires_ffmpeg(audio_base) is False

    video_cases = [
        make_request(tmp_path),
        make_request(tmp_path, format_key="1080"),
        make_request(tmp_path, format_key="720"),
        make_request(tmp_path, container="mp4"),
        make_request(tmp_path, container="mkv"),
        make_request(tmp_path, container="webm"),
    ]
    for request in video_cases:
        assert requires_ffmpeg(request) is True

    audio_cases = [
        {"audio_codec": "mp3"},
        {"embed_metadata": True},
        {"sponsorblock": True},
        {"clip_range": "00:30-12:00"},
    ]
    for overrides in audio_cases:
        assert requires_ffmpeg({**audio_base, **overrides}) is True

    # Subtitles on audio and thumbnails on original audio are not embedded.
    assert (
        requires_ffmpeg(
            {
                **audio_base,
                "subtitles": True,
                "subtitle_embed": True,
                "embed_thumbnail": True,
            }
        )
        is False
    )
    assert (
        requires_ffmpeg(
            {
                **make_request(tmp_path, embed_thumbnail=True),
                "format_key": "audio",
                "audio_codec": "original",
                "embed_metadata": False,
            }
        )
        is False
    )


def test_validate_job_request_cleans_defaults(tmp_path, patched_engine):
    payload = make_payload(
        tmp_path,
        url="  https://example.com/video  ",
        filename_template="",
        format_key="audio",
        audio_codec="mp3",
        title="ignored here",
        thumbnail="ignored here",
    )

    request = validate_job_request(payload)

    assert request["url"] == "https://example.com/video"
    assert request["format_key"] == "audio"
    assert request["container"] == "auto"
    assert request["filename_template"] == web_downloader.DEFAULT_FILENAME_TEMPLATE
    assert request["playlist_items"] == ""
    assert request["parallel_fragments"] == 4
    assert "title" not in request
    assert "thumbnail" not in request


def test_validate_job_request_accepts_boolean_switches(tmp_path, patched_engine):
    payload = make_payload(
        tmp_path,
        subtitles=True,
        subtitle_embed=False,
        embed_thumbnail=True,
        sponsorblock=True,
    )

    request = validate_job_request(payload)

    assert request["subtitles"] is True
    assert request["subtitle_embed"] is False
    assert request["embed_thumbnail"] is True
    assert request["sponsorblock"] is True


@pytest.mark.parametrize(
    "key, value",
    [
        ("subtitles", 1),
        ("subtitle_auto", "yes"),
        ("subtitle_embed", "false"),
        ("embed_thumbnail", 0),
        ("embed_metadata", "true"),
        ("sponsorblock", 1),
        ("skip_downloaded", None),
    ],
)
def test_validate_job_request_rejects_non_boolean_switches(
    tmp_path, patched_engine, key, value
):
    with pytest.raises(ValueError, match="Invalid value"):
        validate_job_request(make_payload(tmp_path, **{key: value}))


def test_validate_job_request_defaults_missing_switches_to_false(
    tmp_path, patched_engine
):
    payload = make_payload(tmp_path)
    for key in (
        "subtitles",
        "subtitle_auto",
        "subtitle_embed",
        "embed_thumbnail",
        "embed_metadata",
        "sponsorblock",
        "skip_downloaded",
    ):
        payload.pop(key)

    request = validate_job_request(payload)

    for key in (
        "subtitles",
        "subtitle_auto",
        "subtitle_embed",
        "embed_thumbnail",
        "embed_metadata",
        "sponsorblock",
        "skip_downloaded",
    ):
        assert request[key] is False


def test_validate_job_request_requires_existing_output_directory(
    tmp_path, patched_engine
):
    with pytest.raises(ValueError, match="Choose an output folder"):
        validate_job_request(make_payload(tmp_path, output_directory=""))
    with pytest.raises(ValueError, match="does not exist"):
        validate_job_request(
            make_payload(tmp_path, output_directory=str(tmp_path / "missing"))
        )


@pytest.mark.parametrize(
    "overrides",
    [
        {"format_key": "4k"},
        {"container": "avi"},
        {"audio_codec": "flac"},
        {"playlist_scope": "first"},
        {"cookies_browser": "safari"},
        {"playlist_scope": "items", "playlist_items": ""},
        {"playlist_scope": "items", "playlist_items": "one"},
        {"speed_limit": "fast"},
        {"clip_range": "10-5"},
        {
            "playlist_scope": "single",
            "url": "https://www.youtube.com/playlist?list=PL123",
        },
        {"filename_template": "../escape.%(ext)s"},
        {"parallel_fragments": True},
        {"parallel_fragments": 0},
    ],
)
def test_validate_job_request_rejects_invalid_fields(
    tmp_path, patched_engine, overrides
):
    with pytest.raises(ValueError):
        validate_job_request(make_payload(tmp_path, **overrides))


def test_validate_job_request_keeps_playlist_items_only_for_items_scope(
    tmp_path, patched_engine
):
    payload = make_payload(tmp_path, playlist_scope="items", playlist_items=" 1-3, 8 ")

    request = validate_job_request(payload)

    assert request["playlist_scope"] == "items"
    assert request["playlist_items"] == "1-3,8"


@pytest.mark.parametrize("container", ["auto", "mp4", "mkv", "webm", " MP4 "])
def test_validate_container_accepts_supported_values(container):
    expected = container.strip().lower()
    assert web_downloader.validate_container(container) == expected


def test_validate_container_rejects_unknown_values():
    with pytest.raises(ValueError, match="valid video container"):
        web_downloader.validate_container("avi")


def test_validate_job_request_includes_container(tmp_path, patched_engine):
    request = validate_job_request(make_payload(tmp_path, container="mp4"))

    assert request["container"] == "mp4"


def test_validate_job_request_blocks_ffmpeg_work_when_ffmpeg_missing(
    tmp_path, patched_engine, monkeypatch
):
    monkeypatch.setattr(web_downloader, "is_ffmpeg_available", lambda: False)

    with pytest.raises(ValueError, match="FFmpeg not found"):
        validate_job_request(make_payload(tmp_path))

    with pytest.raises(ValueError, match="FFmpeg not found"):
        validate_job_request(make_payload(tmp_path, embed_metadata=True))

    request = validate_job_request(
        make_payload(
            tmp_path,
            format_key="audio",
            audio_codec="original",
            embed_thumbnail=False,
            embed_metadata=False,
        )
    )
    assert request["format_key"] == "audio"

    monkeypatch.setattr(web_downloader.sys, "_MEIPASS", str(tmp_path), raising=False)
    with pytest.raises(ValueError, match="FFmpeg is missing from this build"):
        validate_job_request(make_payload(tmp_path))


def test_validate_job_request_rejects_non_dict(patched_engine):
    with pytest.raises(ValueError):
        validate_job_request(["not", "a", "dict"])


def test_validate_cookies_browser_accepts_supported_values():
    for browser in (
        "none",
        "brave",
        "edge",
        "chrome",
        "firefox",
        "chromium",
        "opera",
        "vivaldi",
    ):
        assert web_downloader.validate_cookies_browser(browser) == browser

    with pytest.raises(ValueError, match="valid browser"):
        web_downloader.validate_cookies_browser("safari")


@pytest.mark.parametrize(
    "header", ["# Netscape HTTP Cookie File", "# HTTP Cookie File"]
)
def test_validate_cookies_file_accepts_netscape_headers(tmp_path, header):
    cookies_path = write_cookies_file(tmp_path, header)

    assert web_downloader.validate_cookies_file(str(cookies_path)) == str(cookies_path)


def test_validate_cookies_file_blank_missing_and_wrong_format(tmp_path):
    assert web_downloader.validate_cookies_file("") == ""
    assert web_downloader.validate_cookies_file(None) == ""

    missing_path = tmp_path / "missing.txt"
    with pytest.raises(ValueError, match="not found"):
        web_downloader.validate_cookies_file(str(missing_path))

    bad_path = tmp_path / "cookies.json"
    bad_path.write_text('[{"name": "session", "value": "secret"}]', encoding="utf-8")
    with pytest.raises(ValueError, match="Netscape"):
        web_downloader.validate_cookies_file(str(bad_path))


def test_validate_job_request_includes_cookies_file_and_brave_browser(
    tmp_path, patched_engine
):
    cookies_path = write_cookies_file(tmp_path)

    request = validate_job_request(
        make_payload(
            tmp_path,
            cookies_browser="brave",
            cookies_file=str(cookies_path),
        )
    )

    assert request["cookies_browser"] == "brave"
    assert request["cookies_file"] == str(cookies_path)


def test_validate_job_request_rejects_bad_cookies_files(tmp_path, patched_engine):
    missing_path = tmp_path / "missing.txt"
    with pytest.raises(ValueError, match="not found"):
        validate_job_request(make_payload(tmp_path, cookies_file=str(missing_path)))

    bad_path = tmp_path / "bad.txt"
    bad_path.write_text("not a cookies file", encoding="utf-8")
    with pytest.raises(ValueError, match="Netscape"):
        validate_job_request(make_payload(tmp_path, cookies_file=str(bad_path)))


# ---------------------------------------------------------------------------
# yt-dlp option building
# ---------------------------------------------------------------------------


def test_build_download_options_defaults(tmp_path):
    request = make_request(tmp_path, parallel_fragments=1)

    def callback(progress_data):
        """Stand-in progress hook for option building."""

    logger = object()

    options = build_download_options(
        request, callback, logger, ffmpeg_location=r"C:\ffmpeg", archive_path="unused"
    )

    assert options["outtmpl"] == os.path.join(str(tmp_path), "%(title)s.%(ext)s")
    assert options["progress_hooks"] == [callback]
    assert options["logger"] is logger
    assert options["quiet"] is True
    assert options["no_warnings"] is True
    assert options["ignoreerrors"] is True
    assert options["noplaylist"] is False
    assert options["extract_flat"] is False
    assert options["ffmpeg_location"] == r"C:\ffmpeg"
    for key in [
        "format",
        "postprocessors",
        "merge_output_format",
        "writethumbnail",
        "playlist_items",
        "writesubtitles",
        "writeautomaticsub",
        "subtitleslangs",
        "subtitlesformat",
        "download_archive",
        "cookiesfrombrowser",
        "ratelimit",
        "concurrent_fragment_downloads",
        "download_ranges",
        "force_keyframes_at_cuts",
    ]:
        assert key not in options, key


def test_build_download_options_best_quality_keeps_yt_dlp_default_format(tmp_path):
    request = make_request(tmp_path, format_key="best")

    options = build_download_options(
        request, None, object(), ffmpeg_location=None, archive_path="unused"
    )

    assert "format" not in options
    assert "postprocessors" not in options
    assert options["progress_hooks"] == []


def test_build_download_options_resolves_ffmpeg_location(tmp_path, monkeypatch):
    monkeypatch.setattr(web_downloader, "find_ffmpeg_location", lambda: r"C:\found")

    options = build_download_options(
        make_request(tmp_path), None, object(), archive_path="unused"
    )

    assert options["ffmpeg_location"] == r"C:\found"


def test_build_download_options_audio_transcoding(tmp_path):
    request = make_request(tmp_path, format_key="audio", audio_codec="mp3")

    options = build_download_options(
        request, None, object(), ffmpeg_location=None, archive_path="unused"
    )

    assert options["format"] == web_downloader.AUDIO_ONLY_FORMAT
    assert options["postprocessors"] == [
        {
            "key": "FFmpegExtractAudio",
            "preferredcodec": "mp3",
            "preferredquality": "192",
        }
    ]


def test_build_download_options_original_audio_skips_ffmpeg_extract(tmp_path):
    request = make_request(tmp_path, format_key="audio", audio_codec="original")

    options = build_download_options(
        request, None, object(), ffmpeg_location=None, archive_path="unused"
    )

    assert options["format"] == web_downloader.AUDIO_ONLY_FORMAT
    assert "postprocessors" not in options


@pytest.mark.parametrize("format_key", ["1080", "720"])
def test_build_download_options_resolution_caps(tmp_path, format_key):
    request = make_request(tmp_path, format_key=format_key)

    options = build_download_options(
        request, None, object(), ffmpeg_location=None, archive_path="unused"
    )

    assert options["format"] == web_downloader.FORMAT_SELECTORS["auto"][format_key]


def test_build_download_options_subtitles_manual_and_embedded(tmp_path):
    request = make_request(
        tmp_path, subtitles=True, subtitle_auto=False, subtitle_embed=True
    )

    options = build_download_options(
        request, None, object(), ffmpeg_location=None, archive_path="unused"
    )

    assert options["writesubtitles"] is True
    assert "writeautomaticsub" not in options
    assert options["subtitleslangs"] == ["en.*"]
    assert options["subtitlesformat"] == "srt/vtt/best"
    assert {"key": "FFmpegEmbedSubtitle", "already_have_subtitle": True} in options[
        "postprocessors"
    ]


def test_build_download_options_subtitles_auto_without_embed(tmp_path):
    request = make_request(
        tmp_path, subtitles=True, subtitle_auto=True, subtitle_embed=False
    )

    options = build_download_options(
        request, None, object(), ffmpeg_location=None, archive_path="unused"
    )

    assert options["writesubtitles"] is True
    assert options["writeautomaticsub"] is True
    assert "postprocessors" not in options


def test_build_download_options_audio_subtitles_are_not_embedded(tmp_path):
    request = make_request(
        tmp_path,
        format_key="audio",
        audio_codec="original",
        subtitles=True,
        subtitle_embed=True,
    )

    options = build_download_options(
        request, None, object(), ffmpeg_location=None, archive_path="unused"
    )

    assert options["writesubtitles"] is True
    assert "postprocessors" not in options


def test_build_download_options_thumbnail_and_metadata_postprocessors(tmp_path):
    request = make_request(tmp_path, embed_thumbnail=True, embed_metadata=True)

    options = build_download_options(
        request, None, object(), ffmpeg_location=None, archive_path="unused"
    )

    assert options["writethumbnail"] is True
    assert options["postprocessors"] == [
        {"key": "FFmpegVideoRemuxer", "preferedformat": "webm>mkv"},
        {
            "key": "FFmpegMetadata",
            "add_metadata": True,
            "add_chapters": True,
            "add_infojson": False,
        },
        {"key": "EmbedThumbnail"},
    ]


def test_build_download_options_auto_webm_thumbnail_mapping_rules(tmp_path):
    without_thumbnail = build_download_options(
        make_request(tmp_path, embed_thumbnail=False),
        None,
        object(),
        ffmpeg_location=None,
        archive_path="unused",
    )
    assert "postprocessors" not in without_thumbnail

    audio_with_thumbnail = build_download_options(
        make_request(
            tmp_path,
            format_key="audio",
            audio_codec="mp3",
            embed_thumbnail=True,
        ),
        None,
        object(),
        ffmpeg_location=None,
        archive_path="unused",
    )
    assert "FFmpegVideoRemuxer" not in [
        postprocessor["key"] for postprocessor in audio_with_thumbnail["postprocessors"]
    ]

    explicit_webm = build_download_options(
        make_request(tmp_path, container="webm", embed_thumbnail=True),
        None,
        object(),
        ffmpeg_location=None,
        archive_path="unused",
    )
    assert explicit_webm["postprocessors"] == [
        {"key": "FFmpegVideoRemuxer", "preferedformat": "webm"}
    ]


def test_build_download_options_escapes_percent_in_output_directory(tmp_path):
    output_directory = tmp_path / "100% real"
    output_directory.mkdir()
    request = make_request(tmp_path, output_directory=str(output_directory))

    options = build_download_options(
        request, None, object(), ffmpeg_location=None, archive_path="unused"
    )

    assert options["outtmpl"] == os.path.join(
        str(tmp_path / "100%% real"), "%(title)s.%(ext)s"
    )


def test_build_download_options_uses_deno_js_runtime(tmp_path, monkeypatch):
    monkeypatch.setattr(
        web_downloader, "find_deno_runtime", lambda: r"C:\bundle\deno\deno.exe"
    )
    request = make_request(tmp_path)

    options = build_download_options(
        request, None, object(), ffmpeg_location=None, archive_path="unused"
    )

    assert options["js_runtimes"] == {"deno": {"path": r"C:\bundle\deno\deno.exe"}}


def test_build_download_options_sponsorblock_postprocessors(tmp_path):
    request = make_request(tmp_path, sponsorblock=True)

    options = build_download_options(
        request, None, object(), ffmpeg_location=None, archive_path="unused"
    )

    assert options["postprocessors"] == [
        {
            "key": "SponsorBlock",
            "categories": {"sponsor", "intro", "selfpromo"},
            "when": "after_filter",
        },
        {
            "key": "ModifyChapters",
            "remove_sponsor_segments": {"sponsor", "intro", "selfpromo"},
            "force_keyframes": False,
        },
    ]


def test_build_download_options_container_mp4_prefers_mp4_streams(tmp_path):
    request = make_request(tmp_path, format_key="best", container="mp4")

    options = build_download_options(
        request, None, object(), ffmpeg_location=None, archive_path="unused"
    )

    assert options["format"] == web_downloader.FORMAT_SELECTORS["mp4"]["best"]
    assert options["merge_output_format"] == "mp4"
    assert {
        "key": "FFmpegVideoRemuxer",
        "preferedformat": "mp4",
    } in options["postprocessors"]


@pytest.mark.parametrize("format_key", ["1080", "720"])
def test_build_download_options_container_mp4_resolution_selectors(
    tmp_path, format_key
):
    request = make_request(tmp_path, format_key=format_key, container="mp4")

    options = build_download_options(
        request, None, object(), ffmpeg_location=None, archive_path="unused"
    )

    assert options["format"] == web_downloader.FORMAT_SELECTORS["mp4"][format_key]
    assert options["merge_output_format"] == "mp4"


def test_build_download_options_container_mkv_uses_best_streams(tmp_path):
    request = make_request(tmp_path, format_key="1080", container="mkv")

    options = build_download_options(
        request, None, object(), ffmpeg_location=None, archive_path="unused"
    )

    assert options["format"] == web_downloader.FORMAT_SELECTORS["auto"]["1080"]
    assert options["merge_output_format"] == "mkv"
    assert options["postprocessors"] == [
        {"key": "FFmpegVideoRemuxer", "preferedformat": "mkv"}
    ]

    best_options = build_download_options(
        make_request(tmp_path, container="mkv"),
        None,
        object(),
        ffmpeg_location=None,
        archive_path="unused",
    )
    assert "format" not in best_options
    assert best_options["merge_output_format"] == "mkv"


def test_build_download_options_container_webm_restricts_streams_and_skips_thumbnail(
    tmp_path,
):
    request = make_request(
        tmp_path,
        format_key="best",
        container="webm",
        embed_thumbnail=True,
    )

    options = build_download_options(
        request, None, object(), ffmpeg_location=None, archive_path="unused"
    )

    assert options["format"] == web_downloader.FORMAT_SELECTORS["webm"]["best"]
    assert options["merge_output_format"] == "webm"
    assert options["postprocessors"] == [
        {"key": "FFmpegVideoRemuxer", "preferedformat": "webm"}
    ]
    assert "writethumbnail" not in options


def test_build_download_options_audio_ignores_container(tmp_path):
    request = make_request(
        tmp_path, format_key="audio", audio_codec="mp3", container="mp4"
    )

    options = build_download_options(
        request, None, object(), ffmpeg_location=None, archive_path="unused"
    )

    assert options["format"] == web_downloader.AUDIO_ONLY_FORMAT
    assert "merge_output_format" not in options
    assert options["postprocessors"] == [
        {
            "key": "FFmpegExtractAudio",
            "preferredcodec": "mp3",
            "preferredquality": "192",
        }
    ]


def test_build_download_options_audio_thumbnail_only_when_supported(tmp_path):
    transcoded = build_download_options(
        make_request(
            tmp_path, format_key="audio", audio_codec="mp3", embed_thumbnail=True
        ),
        None,
        object(),
        ffmpeg_location=None,
        archive_path="unused",
    )
    assert transcoded["writethumbnail"] is True
    assert {"key": "EmbedThumbnail"} in transcoded["postprocessors"]

    original = build_download_options(
        make_request(
            tmp_path, format_key="audio", audio_codec="original", embed_thumbnail=True
        ),
        None,
        object(),
        ffmpeg_location=None,
        archive_path="unused",
    )
    assert "writethumbnail" not in original
    assert "postprocessors" not in original


def test_build_download_options_full_postprocessor_order(tmp_path):
    request = make_request(
        tmp_path,
        format_key="best",
        container="mp4",
        subtitles=True,
        subtitle_embed=True,
        sponsorblock=True,
        embed_metadata=True,
        embed_thumbnail=True,
        clip_range="00:30-12:00",
    )

    options = build_download_options(
        request, None, object(), ffmpeg_location=None, archive_path="unused"
    )

    assert [postprocessor["key"] for postprocessor in options["postprocessors"]] == [
        "SponsorBlock",
        "FFmpegVideoRemuxer",
        "FFmpegEmbedSubtitle",
        "ModifyChapters",
        "FFmpegMetadata",
        "EmbedThumbnail",
    ]
    modify_chapters = next(
        postprocessor
        for postprocessor in options["postprocessors"]
        if postprocessor["key"] == "ModifyChapters"
    )
    assert modify_chapters["force_keyframes"] is True
    assert options["force_keyframes_at_cuts"] is True
    assert options["merge_output_format"] == "mp4"


def test_build_download_options_skip_downloaded_uses_archive(tmp_path):
    request = make_request(tmp_path, skip_downloaded=True)
    archive_path = tmp_path / "nested" / "archive.txt"

    options = build_download_options(
        request, None, object(), ffmpeg_location=None, archive_path=str(archive_path)
    )

    assert options["download_archive"] == str(archive_path)
    assert archive_path.parent.is_dir()


def test_build_download_options_cookies_and_rate_limit(tmp_path):
    request = make_request(tmp_path, cookies_browser="firefox", speed_limit="2 MB/s")

    options = build_download_options(
        request, None, object(), ffmpeg_location=None, archive_path="unused"
    )

    assert options["cookiesfrombrowser"] == ("firefox",)
    assert options["ratelimit"] == 2 * 1024**2


def test_build_download_options_parallel_fragments(tmp_path):
    def options_for(parallel_fragments):
        """Return options built for a parallel-fragment count."""
        request = make_request(tmp_path, parallel_fragments=parallel_fragments)
        return build_download_options(
            request, None, object(), ffmpeg_location=None, archive_path="unused"
        )

    assert "concurrent_fragment_downloads" not in options_for(1)
    assert options_for(4)["concurrent_fragment_downloads"] == 4
    assert options_for(16)["concurrent_fragment_downloads"] == 16


def test_build_download_options_clip_range_callback(tmp_path):
    request = make_request(tmp_path, clip_range="00:30-12:00")

    options = build_download_options(
        request, None, object(), ffmpeg_location=None, archive_path="unused"
    )

    assert options["force_keyframes_at_cuts"] is True
    sections = options["download_ranges"]({}, None)
    assert sections == [{"start_time": 30.0, "end_time": 720.0}]


def test_build_download_options_playlist_scopes(tmp_path):
    def options_for(**overrides):
        """Return options built for the given scope overrides."""
        return build_download_options(
            make_request(tmp_path, **overrides),
            None,
            object(),
            ffmpeg_location=None,
            archive_path="unused",
        )

    assert options_for(playlist_scope="single")["noplaylist"] is True
    assert "playlist_items" not in options_for(playlist_scope="all")
    picked = options_for(playlist_scope="items", playlist_items="1-3, 8")
    assert picked["noplaylist"] is False
    assert picked["playlist_items"] == "1-3, 8"


def test_build_download_options_uses_custom_filename_template(tmp_path):
    request = make_request(
        tmp_path, filename_template="%(uploader)s - %(title)s.%(ext)s"
    )

    options = build_download_options(
        request, None, object(), ffmpeg_location=None, archive_path="unused"
    )

    assert options["outtmpl"] == os.path.join(
        str(tmp_path), "%(uploader)s - %(title)s.%(ext)s"
    )


def test_build_download_options_skip_downloaded_uses_archive_helper(
    tmp_path, patched_engine
):
    request = make_request(tmp_path, skip_downloaded=True)

    options = build_download_options(request, None, object(), ffmpeg_location=None)

    assert options["download_archive"] == str(tmp_path / "archive.txt")


def test_build_download_options_cookies_file_takes_precedence_over_browser(tmp_path):
    cookies_path = write_cookies_file(tmp_path)
    request = make_request(
        tmp_path, cookies_browser="brave", cookies_file=str(cookies_path)
    )

    options = build_download_options(
        request, None, object(), ffmpeg_location=None, archive_path="unused"
    )

    assert options["cookiefile"] == str(cookies_path)
    assert "cookiesfrombrowser" not in options


def test_build_download_options_cookies_file_without_browser(tmp_path):
    cookies_path = write_cookies_file(tmp_path)
    request = make_request(tmp_path, cookies_file=str(cookies_path))

    options = build_download_options(
        request, None, object(), ffmpeg_location=None, archive_path="unused"
    )

    assert "cookiesfrombrowser" not in options
    assert options["cookiefile"] == str(cookies_path)


# ---------------------------------------------------------------------------
# Preview extraction
# ---------------------------------------------------------------------------


def test_preview_uses_single_video_extractor(monkeypatch):
    single_calls = []
    playlist_calls = []

    def fake_single(url, cookie_source=None):
        """Record and return fake single-video metadata."""
        single_calls.append(url)
        return {
            "title": "A video",
            "uploader": "Channel",
            "duration": 125,
            "thumbnail": "https://img.example/thumb.jpg",
            "extractor_key": "Youtube",
            "view_count": 1234,
            "filesize_approx": 2048,
        }

    def fake_playlist(url, cookie_source=None):
        """Record and return fake playlist metadata."""
        playlist_calls.append(url)
        return {}

    monkeypatch.setattr(web_downloader, "_extract_single_info", fake_single)
    monkeypatch.setattr(web_downloader, "_extract_flat_playlist_info", fake_playlist)

    preview = preview_url(" https://example.com/watch?v=abc ")

    assert single_calls == ["https://example.com/watch?v=abc"]
    assert playlist_calls == []
    assert preview["url"] == "https://example.com/watch?v=abc"
    assert preview["title"] == "A video"
    assert preview["uploader"] == "Channel"
    assert preview["duration"] == 125
    assert preview["duration_text"] == "2:05"
    assert preview["thumbnail"] == "https://img.example/thumb.jpg"
    assert preview["extractor"] == "Youtube"
    assert preview["view_count"] == 1234
    assert preview["is_playlist"] is False
    assert preview["playlist_count"] is None
    assert preview["approx_filesize"] == 2048
    assert preview["url_is_bare_playlist"] is False


def test_preview_falls_back_to_thumbnail_list(monkeypatch):
    monkeypatch.setattr(
        web_downloader,
        "_extract_single_info",
        lambda url, cookie_source=None: {
            "title": "Video",
            "thumbnails": [
                {"url": "https://img.example/low.jpg"},
                {"url": "https://img.example/high.jpg"},
                None,
            ],
            "requested_formats": [
                {"filesize": 1000},
                {"filesize_approx": 2000},
            ],
        },
    )

    preview = preview_url("https://example.com/video")

    assert preview["thumbnail"] == "https://img.example/high.jpg"
    assert preview["approx_filesize"] == 3000
    assert preview["uploader"] == ""
    assert preview["duration_text"] == ""


def test_preview_playlist_hint_counts_entries(monkeypatch):
    monkeypatch.setattr(
        web_downloader,
        "_extract_single_info",
        lambda url, cookie_source=None: {"title": "Video in playlist", "id": "abc"},
    )
    monkeypatch.setattr(
        web_downloader,
        "_extract_flat_playlist_info",
        lambda url, cookie_source=None: {
            "_type": "playlist",
            "title": "My playlist",
            "entries": [{"id": "1"}, {"id": "2"}, {"id": "3"}],
        },
    )

    preview = preview_url("https://www.youtube.com/watch?v=abc&list=PL123")

    assert preview["is_playlist"] is True
    assert preview["playlist_count"] == 3
    assert preview["playlist_title"] == "My playlist"
    assert preview["has_playlist_hint"] is True
    assert preview["url_is_bare_playlist"] is False


def test_preview_bare_playlist_uses_flat_lookup(monkeypatch):
    single_calls = []

    def fake_single(url, cookie_source=None):
        """Fail if a bare playlist is sent to the single-video extractor."""
        single_calls.append(url)
        raise AssertionError("single extractor should not be used")

    monkeypatch.setattr(web_downloader, "_extract_single_info", fake_single)
    monkeypatch.setattr(
        web_downloader,
        "_extract_flat_playlist_info",
        lambda url, cookie_source=None: {
            "_type": "playlist",
            "title": "Playlist title",
            "entries": [
                {"title": "First", "thumbnail": "https://img.example/first.jpg"},
                {"title": "Second"},
            ],
        },
    )

    preview = preview_url("https://www.youtube.com/playlist?list=PL123")

    assert single_calls == []
    assert preview["title"] == "Playlist title"
    assert preview["thumbnail"] == "https://img.example/first.jpg"
    assert preview["is_playlist"] is True
    assert preview["playlist_count"] == 2
    assert preview["playlist_title"] == "Playlist title"
    assert preview["url_is_bare_playlist"] is True


def test_preview_bare_playlist_without_entries_reports_no_count(monkeypatch):
    monkeypatch.setattr(
        web_downloader,
        "_extract_flat_playlist_info",
        lambda url, cookie_source=None: {"_type": "playlist", "title": "Empty"},
    )

    preview = preview_url("https://www.youtube.com/playlist?list=PL123")

    assert preview["is_playlist"] is True
    assert preview["playlist_count"] is None


def test_preview_survives_failed_playlist_hint_lookup(monkeypatch):
    monkeypatch.setattr(
        web_downloader,
        "_extract_single_info",
        lambda url, cookie_source=None: {"title": "Video in playlist", "id": "abc"},
    )

    def failing_playlist(url, cookie_source=None):
        """Simulate a playlist lookup failure for the hint lookup."""
        raise RuntimeError("playlist unavailable")

    monkeypatch.setattr(web_downloader, "_extract_flat_playlist_info", failing_playlist)

    preview = preview_url("https://www.youtube.com/watch?v=abc&list=PL123")

    assert preview["title"] == "Video in playlist"
    assert preview["is_playlist"] is False
    assert preview["playlist_count"] is None


def test_preview_treats_extracted_playlist_type_as_playlist(monkeypatch):
    monkeypatch.setattr(
        web_downloader,
        "_extract_single_info",
        lambda url, cookie_source=None: {
            "_type": "playlist",
            "title": "Full playlist",
            "entries": [{"title": "One"}, {"title": "Two"}],
        },
    )

    preview = preview_url("https://example.com/set")

    assert preview["is_playlist"] is True
    assert preview["playlist_count"] == 2


def test_preview_rejects_unreadable_links(monkeypatch):
    monkeypatch.setattr(
        web_downloader, "_extract_single_info", lambda url, cookie_source=None: None
    )

    with pytest.raises(ValueError, match="Could not read that link"):
        preview_url("https://example.com/video")

    monkeypatch.setattr(
        web_downloader,
        "_extract_flat_playlist_info",
        lambda url, cookie_source=None: None,
    )
    with pytest.raises(ValueError, match="Could not read that playlist"):
        preview_url("https://www.youtube.com/playlist?list=PL123")

    with pytest.raises(ValueError, match="http"):
        preview_url("not a url")


def test_preview_passes_cookie_options_to_extractor(tmp_path, monkeypatch):
    cookies_path = write_cookies_file(tmp_path)
    captured = {}

    def fake_single(url, cookie_source=None):
        """Capture the normalized cookie source passed to the extractor."""
        captured["cookie_source"] = cookie_source
        return {"title": "Authenticated video"}

    monkeypatch.setattr(web_downloader, "_extract_single_info", fake_single)

    preview = preview_url(
        "https://example.com/video",
        {"cookies_browser": "brave", "cookies_file": str(cookies_path)},
    )

    assert preview["title"] == "Authenticated video"
    assert captured["cookie_source"] == {
        "cookies_browser": "brave",
        "cookies_file": str(cookies_path),
    }


def test_preview_rejects_invalid_cookie_options(tmp_path, monkeypatch):
    called = []
    monkeypatch.setattr(
        web_downloader,
        "_extract_single_info",
        lambda url, cookie_source=None: called.append(url),
    )

    with pytest.raises(ValueError, match="valid browser"):
        preview_url("https://example.com/video", {"cookies_browser": "safari"})

    with pytest.raises(ValueError, match="not found"):
        preview_url(
            "https://example.com/video",
            {"cookies_file": str(tmp_path / "missing.txt")},
        )

    bad_path = tmp_path / "cookies.json"
    bad_path.write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError, match="Netscape"):
        preview_url("https://example.com/video", {"cookies_file": str(bad_path)})

    assert called == []


def test_preview_adds_cookiefile_option_to_ytdl(tmp_path, monkeypatch):
    cookies_path = write_cookies_file(tmp_path)
    holder = {}

    class CapturingYoutubeDL:
        def __init__(self, options):
            holder["options"] = options

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def extract_info(self, url, download=False):
            return {"title": "Cookie preview"}

    monkeypatch.setattr(web_downloader.yt_dlp, "YoutubeDL", CapturingYoutubeDL)

    preview = preview_url(
        "https://example.com/video",
        {"cookies_browser": "brave", "cookies_file": str(cookies_path)},
    )

    assert preview["title"] == "Cookie preview"
    assert holder["options"]["cookiefile"] == str(cookies_path)
    assert "cookiesfrombrowser" not in holder["options"]


def test_preview_maps_decryption_failure_to_actionable_error(monkeypatch):
    holder = {}

    class FailingCookieYoutubeDL:
        def __init__(self, options):
            holder["options"] = options
            options["logger"].error(
                "Failed to decrypt with DPAPI. See https://github.com/yt-dlp/yt-dlp/issues/10927"
            )

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def extract_info(self, url, download=False):
            raise yt_dlp.cookies.CookieLoadError("failed to load cookies")

    monkeypatch.setattr(web_downloader.yt_dlp, "YoutubeDL", FailingCookieYoutubeDL)

    with pytest.raises(ValueError, match="App-Bound Encryption") as error_info:
        preview_url("https://example.com/video", {"cookies_browser": "brave"})

    assert "cookies.txt" in str(error_info.value)
    assert "failed to load cookies" not in str(error_info.value)
    assert holder["options"]["cookiesfrombrowser"] == ("brave",)


def test_preview_normalizes_thumbnail_urls(monkeypatch):
    monkeypatch.setattr(
        web_downloader,
        "_extract_single_info",
        lambda url, cookie_source=None: {
            "title": "Protocol relative",
            "thumbnail": "//img.example/thumb.jpg",
        },
    )
    preview = preview_url("https://example.com/video")
    assert preview["thumbnail"] == "https://img.example/thumb.jpg"

    monkeypatch.setattr(
        web_downloader,
        "_extract_single_info",
        lambda url, cookie_source=None: {
            "title": "Unsafe scheme",
            "thumbnail": "javascript:alert(1)",
            "thumbnails": [{"url": "file:///C:/secret.jpg"}],
        },
    )
    preview = preview_url("https://example.com/video")
    assert preview["thumbnail"] == ""


def test_preview_surfaces_logged_extraction_error(monkeypatch):
    class ReturningNoneYoutubeDL:
        def __init__(self, options):
            self.options = options

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def extract_info(self, url, download=False):
            self.options["logger"].error("ERROR: Private video")
            return None

    monkeypatch.setattr(web_downloader.yt_dlp, "YoutubeDL", ReturningNoneYoutubeDL)

    with pytest.raises(ValueError, match="Private video"):
        preview_url("https://example.com/video")


def test_preview_surfaces_logged_error_when_extractor_raises(monkeypatch):
    class RaisingYoutubeDL:
        def __init__(self, options):
            self.options = options

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def extract_info(self, url, download=False):
            self.options["logger"].error("ERROR: Video unavailable")
            raise yt_dlp.utils.DownloadError("Video unavailable")

    monkeypatch.setattr(web_downloader.yt_dlp, "YoutubeDL", RaisingYoutubeDL)

    with pytest.raises(ValueError, match="Video unavailable"):
        preview_url("https://example.com/video")


def test_preview_uses_deno_js_runtime(tmp_path, monkeypatch):
    deno_path = str(tmp_path / "deno.exe")
    monkeypatch.setattr(web_downloader, "find_deno_runtime", lambda: deno_path)
    holder = {}

    class CapturingYoutubeDL:
        def __init__(self, options):
            holder["options"] = options

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def extract_info(self, url, download=False):
            return {"title": "JS runtime preview"}

    monkeypatch.setattr(web_downloader.yt_dlp, "YoutubeDL", CapturingYoutubeDL)

    preview = preview_url("https://example.com/video")

    assert preview["title"] == "JS runtime preview"
    assert holder["options"]["js_runtimes"] == {"deno": {"path": deno_path}}
    assert holder["options"]["skip_download"] is True
    assert holder["options"]["noplaylist"] is True


def test_preview_flat_playlist_sets_expected_extraction_options(monkeypatch):
    holder = {}

    class CapturingYoutubeDL:
        def __init__(self, options):
            holder["options"] = options

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def extract_info(self, url, download=False):
            return {"_type": "playlist", "title": "Playlist", "entries": []}

    monkeypatch.setattr(web_downloader.yt_dlp, "YoutubeDL", CapturingYoutubeDL)

    preview_url("https://www.youtube.com/playlist?list=PL123")

    options = holder["options"]
    assert options["skip_download"] is True
    assert options["extract_flat"] is True
    assert options["ignoreerrors"] is True
    assert options["noplaylist"] is False
    assert options["socket_timeout"] == web_downloader.PREVIEW_SOCKET_TIMEOUT_SECONDS


# ---------------------------------------------------------------------------
# Download queue
# ---------------------------------------------------------------------------


def test_queue_completes_job_and_emits_progress_and_notice(
    tmp_path, patched_engine, monkeypatch
):
    fake_youtube_dl, holder = make_fake_youtube_dl(
        progress_events=[
            {
                "status": "downloading",
                "downloaded_bytes": 50,
                "total_bytes": 200,
                "filename": r"C:\downloads\clip.webm",
                "speed": 1024,
                "eta": 3,
                "info_dict": {
                    "title": "From extractor",
                    "playlist_index": 2,
                    "playlist_count": 5,
                },
            },
            {"status": "finished"},
        ]
    )
    monkeypatch.setattr(web_downloader.yt_dlp, "YoutubeDL", fake_youtube_dl)
    collector = EventCollector()
    queue = DownloadQueue(on_event=collector)

    job_id = queue.add_job(
        make_payload(tmp_path, title="Preview title", thumbnail="https://img/1.jpg")
    )

    snapshot = wait_for_job_status(collector, job_id, STATUS_COMPLETED)
    notice = collector.wait_for(
        lambda event: (
            event.get("type") == "notice"
            and "Download complete" in event.get("message", "")
        )
    )

    finished_job = next(job for job in snapshot["jobs"] if job["id"] == job_id)
    assert snapshot["active_id"] is None
    assert finished_job["title"] == "Preview title"
    assert finished_job["status"] == STATUS_COMPLETED
    assert finished_job["percent"] == web_downloader.COMPLETE_PERCENT
    assert finished_job["errors"] == []
    assert finished_job["filename"] == "clip.webm"
    assert finished_job["playlist_index"] == 2
    assert finished_job["playlist_count"] == 5
    assert finished_job["detail"] == "Video · Best quality"
    assert notice == {
        "type": "notice",
        "level": "success",
        "message": "Download complete: Preview title",
    }

    progress_events = [
        event for event in collector.events if event.get("type") == "progress"
    ]
    assert [event["percent"] for event in progress_events] == [25.0, 100.0]
    assert progress_events[0]["phase"] == "downloading"
    assert progress_events[1]["phase"] == "processing"
    assert progress_events[0]["speed"] == 1024
    assert progress_events[0]["downloaded_bytes"] == 50
    assert holder["urls"] == ["https://example.com/video"]
    assert holder["options"]["outtmpl"] == os.path.join(
        str(tmp_path), "%(title)s.%(ext)s"
    )
    queue_snapshot = {key: value for key, value in snapshot.items() if key != "type"}
    assert queue.state() == queue_snapshot


def test_queue_uses_extractor_title_when_preview_did_not_supply_one(
    tmp_path, patched_engine, monkeypatch
):
    fake_youtube_dl, _holder = make_fake_youtube_dl(
        progress_events=[
            {
                "status": "downloading",
                "downloaded_bytes": 1,
                "total_bytes": 2,
                "info_dict": {"title": "Extractor title"},
            }
        ]
    )
    monkeypatch.setattr(web_downloader.yt_dlp, "YoutubeDL", fake_youtube_dl)
    collector = EventCollector()
    queue = DownloadQueue(on_event=collector)

    job_id = queue.add_job(make_payload(tmp_path))

    snapshot = wait_for_job_status(collector, job_id, STATUS_COMPLETED)
    job = next(candidate for candidate in snapshot["jobs"] if candidate["id"] == job_id)
    assert job["title"] == "Extractor title"
    assert collector.wait_for(
        lambda event: (
            event.get("type") == "notice"
            and event.get("message") == "Download complete: Extractor title"
        )
    )


@pytest.mark.parametrize(
    "return_code, logger_errors, expected_errors",
    [
        (0, ["ERROR: Video unavailable"], ["Video unavailable"]),
        (2, [], ["yt-dlp exited with code 2"]),
        (2, ["ERROR: Private video"], ["Private video"]),
        (1, ["ERROR: \x1b[0;31mFailed\x1b[0m"], ["Failed"]),
    ],
)
def test_queue_reports_partial_failures(
    tmp_path,
    patched_engine,
    monkeypatch,
    return_code,
    logger_errors,
    expected_errors,
):
    def download(options, urls, holder):
        """Log fake yt-dlp errors and return a non-zero code."""
        for message in logger_errors:
            options["logger"].error(message)
        return return_code

    fake_youtube_dl, _holder = make_fake_youtube_dl(download=download)
    monkeypatch.setattr(web_downloader.yt_dlp, "YoutubeDL", fake_youtube_dl)
    collector = EventCollector()
    queue = DownloadQueue(on_event=collector)

    job_id = queue.add_job(make_payload(tmp_path, title="Broken video"))

    snapshot = wait_for_job_status(collector, job_id, STATUS_ERROR)
    job = next(candidate for candidate in snapshot["jobs"] if candidate["id"] == job_id)
    notice = collector.wait_for(lambda event: event.get("type") == "notice")

    assert job["errors"] == expected_errors
    assert job["status"] == STATUS_ERROR
    assert job["percent"] == 0.0
    assert notice["level"] == "danger"
    assert notice["message"].startswith("Finished with 1 error(s): Broken video")
    assert expected_errors[0] in notice["message"]


def test_queue_reports_unexpected_exception(tmp_path, patched_engine, monkeypatch):
    def download(options, urls, holder):
        """Raise an unexpected engine exception."""
        raise RuntimeError("network exploded")

    fake_youtube_dl, _holder = make_fake_youtube_dl(download=download)
    monkeypatch.setattr(web_downloader.yt_dlp, "YoutubeDL", fake_youtube_dl)
    collector = EventCollector()
    queue = DownloadQueue(on_event=collector)

    job_id = queue.add_job(make_payload(tmp_path, title="Crash"))

    snapshot = wait_for_job_status(collector, job_id, STATUS_ERROR)
    job = next(candidate for candidate in snapshot["jobs"] if candidate["id"] == job_id)
    assert job["errors"] == ["network exploded"]
    assert collector.wait_for(
        lambda event: (
            event.get("type") == "notice"
            and event.get("level") == "danger"
            and "network exploded" in event.get("message", "")
        )
    )


def test_queue_recovers_when_build_options_fails(tmp_path, patched_engine, monkeypatch):
    original_build_options = web_downloader.build_download_options

    def failing_build_options(*args, **kwargs):
        """Simulate an unexpected failure while constructing yt-dlp options."""
        raise OSError("disk full")

    monkeypatch.setattr(web_downloader, "build_download_options", failing_build_options)
    monkeypatch.setattr(web_downloader.yt_dlp, "YoutubeDL", make_fake_youtube_dl()[0])
    collector = EventCollector()
    queue = DownloadQueue(on_event=collector)

    failed_id = queue.add_job(make_payload(tmp_path, title="Fails before options"))

    snapshot = wait_for_job_status(collector, failed_id, STATUS_ERROR)
    failed_job = next(job for job in snapshot["jobs"] if job["id"] == failed_id)
    assert failed_job["errors"] == ["disk full"]
    assert snapshot["active_id"] is None
    notice = collector.wait_for(lambda event: event.get("type") == "notice")
    assert notice["level"] == "danger"
    assert "disk full" in notice["message"]

    monkeypatch.setattr(
        web_downloader, "build_download_options", original_build_options
    )
    good_id = queue.add_job(make_payload(tmp_path, title="Runs after failure"))

    good_snapshot = wait_for_job_status(collector, good_id, STATUS_COMPLETED)
    assert good_snapshot["active_id"] is None
    assert queue.remove_job(failed_id) is True
    assert [job["id"] for job in queue.state()["jobs"]] == [good_id]


def test_queue_maps_cookie_decryption_failure_to_guidance(
    tmp_path, patched_engine, monkeypatch
):
    def download(options, urls, holder):
        """Simulate yt-dlp failing to decrypt App-Bound encrypted cookies."""
        options["logger"].error(
            "Failed to decrypt with DPAPI. See https://github.com/yt-dlp/yt-dlp/issues/10927"
        )
        raise yt_dlp.cookies.CookieLoadError("failed to load cookies")

    fake_youtube_dl, _holder = make_fake_youtube_dl(download=download)
    monkeypatch.setattr(web_downloader.yt_dlp, "YoutubeDL", fake_youtube_dl)
    collector = EventCollector()
    queue = DownloadQueue(on_event=collector)

    job_id = queue.add_job(
        make_payload(tmp_path, cookies_browser="brave", title="Brave download")
    )

    snapshot = wait_for_job_status(collector, job_id, STATUS_ERROR)
    job = next(candidate for candidate in snapshot["jobs"] if candidate["id"] == job_id)
    assert len(job["errors"]) == 1
    assert "App-Bound Encryption" in job["errors"][0]
    assert "cookies.txt" in job["errors"][0]
    notice = collector.wait_for(lambda event: event.get("type") == "notice")
    assert notice["level"] == "danger"
    assert "App-Bound Encryption" in notice["message"]


def test_queue_maps_locked_cookie_database_to_guidance(
    tmp_path, patched_engine, monkeypatch
):
    locked_message = (
        "Could not copy Chrome cookie database. "
        "See https://github.com/yt-dlp/yt-dlp/issues/7271 for more info"
    )

    def download(options, urls, holder):
        """Simulate an open Edge browser locking its cookie database."""
        options["logger"].error(locked_message)
        raise yt_dlp.utils.DownloadError(locked_message)

    fake_youtube_dl, _holder = make_fake_youtube_dl(download=download)
    monkeypatch.setattr(web_downloader.yt_dlp, "YoutubeDL", fake_youtube_dl)
    collector = EventCollector()
    queue = DownloadQueue(on_event=collector)

    job_id = queue.add_job(
        make_payload(tmp_path, cookies_browser="edge", title="Edge download")
    )

    snapshot = wait_for_job_status(collector, job_id, STATUS_ERROR)
    job = next(candidate for candidate in snapshot["jobs"] if candidate["id"] == job_id)
    assert len(job["errors"]) == 1
    assert "database is locked" in job["errors"][0]
    assert "Close Microsoft Edge" in job["errors"][0]


def test_queue_download_cancelled_exception_is_cancelled(
    tmp_path, patched_engine, monkeypatch
):
    def download(options, urls, holder):
        """Raise yt-dlp's cancellation exception directly."""
        raise yt_dlp.utils.DownloadCancelled("cancelled")

    fake_youtube_dl, _holder = make_fake_youtube_dl(download=download)
    monkeypatch.setattr(web_downloader.yt_dlp, "YoutubeDL", fake_youtube_dl)
    collector = EventCollector()
    queue = DownloadQueue(on_event=collector)

    job_id = queue.add_job(make_payload(tmp_path, title="Cancel me"))

    snapshot = wait_for_job_status(collector, job_id, STATUS_CANCELLED)
    assert snapshot["active_id"] is None
    assert collector.wait_for(
        lambda event: (
            event.get("type") == "notice"
            and event.get("message") == "Cancelled: Cancel me"
        )
    )


def test_queue_cancel_all_stops_active_job_and_drops_waiting_jobs(
    tmp_path, patched_engine, monkeypatch
):
    started = threading.Event()
    release = threading.Event()
    seen_urls = []

    def download(options, urls, holder):
        """Block until released, then report progress that checks cancellation."""
        seen_urls.append(list(urls))
        started.set()
        release.wait(timeout=5.0)
        options["progress_hooks"][0](
            {"status": "downloading", "downloaded_bytes": 1, "total_bytes": 2}
        )
        return 0

    fake_youtube_dl, _holder = make_fake_youtube_dl(download=download)
    monkeypatch.setattr(web_downloader.yt_dlp, "YoutubeDL", fake_youtube_dl)
    collector = EventCollector()
    queue = DownloadQueue(on_event=collector)

    first_id = queue.add_job(
        make_payload(tmp_path, url="https://example.com/first", title="First")
    )
    assert started.wait(timeout=5.0)
    second_id = queue.add_job(
        make_payload(tmp_path, url="https://example.com/second", title="Second")
    )
    active_snapshot = queue.state()
    assert active_snapshot["active_id"] == first_id
    assert {job["id"]: job["status"] for job in active_snapshot["jobs"]} == {
        first_id: STATUS_ACTIVE,
        second_id: STATUS_QUEUED,
    }

    assert queue.cancel_all() is True
    cancelled_snapshot = queue.state()
    assert cancelled_snapshot["active_id"] == first_id
    assert len(cancelled_snapshot["jobs"]) == 1
    assert cancelled_snapshot["jobs"][0]["status"] == "cancelling"

    release.set()
    snapshot = wait_for_job_status(collector, first_id, STATUS_CANCELLED)
    assert snapshot["active_id"] is None
    assert [job["id"] for job in snapshot["jobs"]] == [first_id]
    assert seen_urls == [["https://example.com/first"]]
    assert collector.wait_for(
        lambda event: (
            event.get("type") == "notice" and event.get("message") == "Cancelled: First"
        )
    )


def test_queue_remove_job_rules(tmp_path, patched_engine, monkeypatch):
    started = threading.Event()
    release = threading.Event()

    def download(options, urls, holder):
        """Block the active job until the test releases it."""
        started.set()
        release.wait(timeout=5.0)
        return 0

    fake_youtube_dl, _holder = make_fake_youtube_dl(download=download)
    monkeypatch.setattr(web_downloader.yt_dlp, "YoutubeDL", fake_youtube_dl)
    collector = EventCollector()
    queue = DownloadQueue(on_event=collector)

    active_id = queue.add_job(make_payload(tmp_path, title="Active"))
    assert started.wait(timeout=5.0)
    queued_id = queue.add_job(make_payload(tmp_path, title="Queued"))

    assert queue.remove_job(active_id) is False
    assert queue.remove_job("missing") is False
    assert queue.remove_job(queued_id) is True
    assert [job["id"] for job in queue.state()["jobs"]] == [active_id]

    release.set()
    wait_for_job_status(collector, active_id, STATUS_COMPLETED)
    assert queue.remove_job(active_id) is True
    assert queue.state() == {"jobs": [], "active_id": None}


def test_queue_add_job_rejects_invalid_payload(patched_engine):
    collector = EventCollector()
    queue = DownloadQueue(on_event=collector)

    with pytest.raises(ValueError):
        queue.add_job({"url": "not a url"})

    assert queue.state() == {"jobs": [], "active_id": None}
    assert collector.events == []


def test_queue_reports_errors_without_event_callback():
    queue = DownloadQueue(on_event=None)
    queue._emit({"type": "notice"})
    queue._emit_notice("info", "ignored")
    assert queue.state() == {"jobs": [], "active_id": None}


def test_queue_runs_multiple_jobs_in_order(tmp_path, patched_engine, monkeypatch):
    started = threading.Event()
    release = threading.Event()
    seen_urls = []

    def download(options, urls, holder):
        """Record each URL and block the first job until released."""
        seen_urls.append(urls[0])
        if len(seen_urls) == 1:
            started.set()
            release.wait(timeout=5.0)
        return 0

    fake_youtube_dl, _holder = make_fake_youtube_dl(download=download)
    monkeypatch.setattr(web_downloader.yt_dlp, "YoutubeDL", fake_youtube_dl)
    collector = EventCollector()
    queue = DownloadQueue(on_event=collector)

    first_id = queue.add_job(
        make_payload(tmp_path, url="https://example.com/first", title="First")
    )
    assert started.wait(timeout=5.0)
    second_id = queue.add_job(
        make_payload(tmp_path, url="https://example.com/second", title="Second")
    )
    release.set()

    wait_for_job_status(collector, first_id, STATUS_COMPLETED)
    snapshot = wait_for_job_status(collector, second_id, STATUS_COMPLETED)
    assert seen_urls == ["https://example.com/first", "https://example.com/second"]
    assert snapshot["active_id"] is None
    assert [job["status"] for job in snapshot["jobs"]] == [
        STATUS_COMPLETED,
        STATUS_COMPLETED,
    ]


def test_cancel_all_without_work_is_repeatable(patched_engine):
    collector = EventCollector()
    queue = DownloadQueue(on_event=collector)

    assert queue.cancel_all() is True
    assert queue.cancel_all() is True
    assert queue.state() == {"jobs": [], "active_id": None}


def test_queue_survives_failing_event_callback(tmp_path, patched_engine, monkeypatch):
    fake_youtube_dl, _holder = make_fake_youtube_dl()
    monkeypatch.setattr(web_downloader.yt_dlp, "YoutubeDL", fake_youtube_dl)
    received = []

    def failing_callback(event):
        """Record events but fail on queue snapshots like a closing window."""
        if event["type"] == "queue":
            raise RuntimeError("webview closed")
        received.append(event)

    queue = DownloadQueue(on_event=failing_callback)
    job_id = queue.add_job(make_payload(tmp_path, title="Still runs"))

    deadline = time.monotonic() + 5.0
    while queue.state()["jobs"][0]["status"] != STATUS_COMPLETED:
        assert time.monotonic() < deadline
        time.sleep(0.01)

    assert queue.state()["jobs"][0]["id"] == job_id
    assert received == [
        {
            "type": "notice",
            "level": "success",
            "message": "Download complete: Still runs",
        }
    ]
