"""
Preview extraction, option building, download queue, and shared yt-dlp helpers.

This module has no GUI dependency: the bridge in ``webview_app.py`` passes
queue events to the page and exposes these functions to JavaScript.  Shared
FFmpeg discovery, logging, and playlist helpers also live here so the app
needs only one engine module.
"""

import functools
import os
import re
import shutil
import sys
import threading
import time
import uuid
from dataclasses import dataclass, field
from urllib.parse import parse_qs, urlparse

import yt_dlp

from web_settings import (
    ALLOWED_VALUES,
    DEFAULT_FILENAME_TEMPLATE,
    MAX_PARALLEL_FRAGMENTS,
    MIN_PARALLEL_FRAGMENTS,
    archive_file_path,
)

# Engine identity and bundled tools
YT_DLP_VERSION = yt_dlp.version.__version__
FFMPEG_BUNDLE_DIRECTORY = "bin"
AUDIO_ONLY_FORMAT = "bestaudio/best"
COMPLETE_PERCENT = 100

ANSI_ESCAPE_PATTERN = re.compile(r"\x1b\[[0-9;]*m")
ERROR_MESSAGE_PREFIX = "ERROR:"

# Query parameters that mark a URL as referring to a playlist, and the ones
# that carry the single video to prefer when both are present.
PLAYLIST_QUERY_PARAMETERS = ("list", "playlist", "playlist_id")
VIDEO_QUERY_PARAMETERS = ("v",)
# Hosts that put the video id in the path, so a ``list`` parameter alone does
# not mean the link is a playlist.
VIDEO_PATH_HOSTS = ("youtu.be", "www.youtu.be")

# Queue job lifecycle states
STATUS_QUEUED = "queued"
STATUS_ACTIVE = "active"
STATUS_CANCELLING = "cancelling"
STATUS_COMPLETED = "completed"
STATUS_ERROR = "error"
STATUS_CANCELLED = "cancelled"

# Progress hook phases sent to the page
PHASE_DOWNLOADING = "downloading"
PHASE_PROCESSING = "processing"

# Bridge event names
EVENT_QUEUE = "queue"
EVENT_PROGRESS = "progress"
EVENT_NOTICE = "notice"

NOTICE_SUCCESS = "success"
NOTICE_WARNING = "warning"
NOTICE_DANGER = "danger"
NOTICE_INFO = "info"

FORMAT_KEYS = ("best", "1080", "720", "audio")
CONTAINERS = ALLOWED_VALUES["container"]
AUDIO_CODECS = ("mp3", "m4a", "opus", "original")
PLAYLIST_SCOPES = ("all", "single", "items")
COOKIE_BROWSERS = ALLOWED_VALUES["cookies_browser"]
COOKIE_BROWSER_LABELS = {
    "edge": "Microsoft Edge",
    "chrome": "Google Chrome",
    "brave": "Brave",
    "firefox": "Mozilla Firefox",
    "chromium": "Chromium",
    "opera": "Opera",
    "vivaldi": "Vivaldi",
}
COOKIE_FILE_HEADERS = ("# Netscape HTTP Cookie File", "# HTTP Cookie File")
GENERIC_COOKIE_LOAD_ERROR = "failed to load cookies"

FORMAT_LABELS = {
    "best": "Best quality",
    "1080": "1080p",
    "720": "720p",
    "audio": "Audio only",
}
CODEC_LABELS = {
    "mp3": "MP3 192 kbps",
    "m4a": "M4A 256 kbps",
    "opus": "Opus 160 kbps",
    "original": "Original audio",
}
FORMAT_SELECTORS = {
    "auto": {
        "1080": "bestvideo[height<=1080]+bestaudio/best[height<=1080]/best",
        "720": "bestvideo[height<=720]+bestaudio/best[height<=720]/best",
    },
    "mp4": {
        "best": (
            "bestvideo[ext=mp4]+bestaudio[ext=m4a]/"
            "bestvideo[ext=mp4]+bestaudio/best[ext=mp4]/"
            "bestvideo+bestaudio/best"
        ),
        "1080": (
            "bestvideo[height<=1080][ext=mp4]+bestaudio[ext=m4a]/"
            "bestvideo[height<=1080][ext=mp4]+bestaudio/best[height<=1080][ext=mp4]/"
            "bestvideo[height<=1080]+bestaudio/best[height<=1080]/best"
        ),
        "720": (
            "bestvideo[height<=720][ext=mp4]+bestaudio[ext=m4a]/"
            "bestvideo[height<=720][ext=mp4]+bestaudio/best[height<=720][ext=mp4]/"
            "bestvideo[height<=720]+bestaudio/best[height<=720]/best"
        ),
    },
    "webm": {
        "best": "bestvideo[ext=webm]+bestaudio[ext=webm]/best[ext=webm]",
        "1080": (
            "bestvideo[height<=1080][ext=webm]+bestaudio[ext=webm]/"
            "best[height<=1080][ext=webm]"
        ),
        "720": (
            "bestvideo[height<=720][ext=webm]+bestaudio[ext=webm]/"
            "best[height<=720][ext=webm]"
        ),
    },
}
QUALITY_BY_CODEC = {"mp3": "192", "m4a": "256", "opus": "160"}

DEFAULT_SUBTITLE_LANGS = ("en.*",)
DEFAULT_SUBTITLE_FORMAT = "srt/vtt/best"
SPONSORBLOCK_CATEGORIES = frozenset({"sponsor", "intro", "selfpromo"})

PLAYLIST_ITEMS_PATTERN = re.compile(
    r"^\d+(?:\s*-\s*\d+)?(?:\s*,\s*\d+(?:\s*-\s*\d+)?)*$"
)
TIME_PATTERN = re.compile(r"^\d+(?::[0-5]?\d){0,2}(?:\.\d+)?$")
RATE_PATTERN = re.compile(r"^(\d+(?:\.\d+)?)([KMGTPEZY]?)$")
RATE_SUFFIX_PATTERN = re.compile(r"(?i)\s*/\s*s(?:ec(?:ond)?)?\s*$")
BYTE_SUFFIX_PATTERN = re.compile(r"(?i)\s*(?:bytes?|b)\s*$")
WHITESPACE_PATTERN = re.compile(r"\s+")
CLIP_SEPARATOR_PATTERN = re.compile(r"\s*(?:-|–|—|\bto\b)\s*", re.IGNORECASE)

RATE_UNITS = "KMGTPEZY"
PROGRESS_EMIT_INTERVAL_SECONDS = 0.15
PREVIEW_SOCKET_TIMEOUT_SECONDS = 15
ERROR_MESSAGE_LIMIT = 500


# ---------------------------------------------------------------------------
# Shared yt-dlp helpers: bundled paths, FFmpeg, URLs, and logging
# ---------------------------------------------------------------------------


def resolve_bundled_path(relative_path):
    """
    Return the absolute path to a bundled resource.

    When running as a PyInstaller one-file EXE, ``sys._MEIPASS`` points to the
    temporary extraction directory.  In development mode the path is resolved
    relative to the current working directory.
    """
    if getattr(sys, "_MEIPASS", False):
        return os.path.join(sys._MEIPASS, relative_path)
    return os.path.abspath(relative_path)


def find_ffmpeg_location():
    """
    Return the directory holding the bundled FFmpeg binaries, or ``None``.

    Both ``ffmpeg.exe`` and ``ffprobe.exe`` must be present, otherwise yt-dlp
    is left to discover a system-wide FFmpeg installation.
    """
    ffmpeg_directory = resolve_bundled_path(FFMPEG_BUNDLE_DIRECTORY)
    ffmpeg_executable = os.path.join(ffmpeg_directory, "ffmpeg.exe")
    ffprobe_executable = os.path.join(ffmpeg_directory, "ffprobe.exe")
    if os.path.exists(ffmpeg_executable) and os.path.exists(ffprobe_executable):
        return ffmpeg_directory
    return None


def is_ffmpeg_available():
    """Return ``True`` when FFmpeg is bundled or available on ``PATH``."""
    return find_ffmpeg_location() is not None or shutil.which("ffmpeg") is not None


def clean_error_message(message):
    """Strip ANSI colour codes and the ``ERROR:`` prefix from a yt-dlp message."""
    cleaned_message = ANSI_ESCAPE_PATTERN.sub("", message).strip()
    if cleaned_message.startswith(ERROR_MESSAGE_PREFIX):
        cleaned_message = cleaned_message[len(ERROR_MESSAGE_PREFIX) :].strip()
    return cleaned_message


def is_bare_playlist_url(url):
    """
    Return ``True`` when *url* points at a playlist without a chosen video.

    yt-dlp's ``noplaylist`` option only picks the single video when the URL
    carries both a video and a playlist (``watch?v=…&list=…``).  A playlist
    link with no video in it cannot honour "this video only", so the UI
    rejects that combination instead of silently downloading every entry.
    The check is deliberately conservative: anything it does not recognise is
    left to yt-dlp.
    """
    parsed_url = urlparse(url)
    query_parameters = parse_qs(parsed_url.query)

    if not any(name in query_parameters for name in PLAYLIST_QUERY_PARAMETERS):
        return False
    if any(name in query_parameters for name in VIDEO_QUERY_PARAMETERS):
        return False
    if (
        parsed_url.netloc.lower() in VIDEO_PATH_HOSTS
        and parsed_url.path.strip("/") != ""
    ):
        return False

    return True


class DownloadLogger:
    """
    Minimal yt-dlp logger that records cleaned error messages for the UI.

    yt-dlp writes errors through ``logger.error`` whenever a logger is
    configured, so this keeps diagnostics available even though the packaged
    app has no console (and ``ignoreerrors`` keeps playlists going).
    """

    def __init__(self):
        """Create a logger with an empty list of error messages."""
        self.error_messages = []

    def debug(self, message):
        """Ignore debug output."""

    def info(self, message):
        """Ignore informational output."""

    def warning(self, message):
        """Ignore warnings; only errors are surfaced after a download."""

    def error(self, message):
        """Record a cleaned error message for the completion summary."""
        self.error_messages.append(clean_error_message(str(message)))


# ---------------------------------------------------------------------------
# Parsing and validation helpers
# ---------------------------------------------------------------------------


def format_duration(seconds):
    """Format a duration in seconds as ``M:SS`` or ``H:MM:SS``."""
    if not isinstance(seconds, (int, float)) or seconds <= 0:
        return ""
    total_seconds = int(seconds)
    hours, remainder = divmod(total_seconds, 3600)
    minutes, remaining_seconds = divmod(remainder, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{remaining_seconds:02d}"
    return f"{minutes}:{remaining_seconds:02d}"


def parse_rate_limit(value):
    """
    Parse a friendly speed limit such as ``5 MB/s`` into bytes per second.

    Returns ``None`` for an empty value.  Raises ``ValueError`` when the text
    is not a positive byte rate yt-dlp can use.
    """
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None

    without_rate_suffix = RATE_SUFFIX_PATTERN.sub("", text)
    without_byte_suffix = BYTE_SUFFIX_PATTERN.sub("", without_rate_suffix)
    compact = WHITESPACE_PATTERN.sub("", without_byte_suffix).upper()
    match = RATE_PATTERN.fullmatch(compact)
    if match is None:
        raise ValueError("Speed limit should look like 5 MB/s or 500 KB/s.")

    number = float(match.group(1))
    unit = match.group(2)
    multiplier = 1024 ** (RATE_UNITS.index(unit) + 1) if unit else 1
    bytes_per_second = int(number * multiplier)
    if bytes_per_second <= 0:
        raise ValueError("Speed limit must be greater than zero.")
    return bytes_per_second


def parse_time_seconds(text):
    """Parse ``HH:MM:SS``, ``MM:SS``, or plain seconds into a float."""
    stripped = str(text).strip()
    if not TIME_PATTERN.fullmatch(stripped):
        raise ValueError("Use times like 00:30, 12:00, or 1:02:03.")

    parts = [float(part) for part in stripped.split(":")]
    if len(parts) == 1:
        return parts[0]
    if len(parts) == 2:
        return parts[0] * 60 + parts[1]
    return parts[0] * 3600 + parts[1] * 60 + parts[2]


def parse_clip_range(value):
    """
    Parse a clip range such as ``00:30-12:00`` into start and end seconds.

    Returns ``None`` when the field is empty; raises ``ValueError`` for a
    malformed range or an end that is not after the start.
    """
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None

    parts = CLIP_SEPARATOR_PATTERN.split(text)
    if len(parts) != 2 or not parts[0] or not parts[1]:
        raise ValueError("Clip range should look like 00:30-12:00.")
    start_seconds = parse_time_seconds(parts[0])
    end_seconds = parse_time_seconds(parts[1])
    if end_seconds <= start_seconds:
        raise ValueError("Clip range must end after it starts.")
    return start_seconds, end_seconds


def make_range_callback(start_seconds, end_seconds):
    """Return the callback yt-dlp's ``download_ranges`` option expects."""

    def range_callback(info_dict, youtube_downloader):
        """Return the single requested clip section for every video."""
        return [{"start_time": start_seconds, "end_time": end_seconds}]

    return range_callback


def validate_url(url):
    """Return a stripped http(s) URL or raise ``ValueError``."""
    text = str(url or "").strip()
    parsed_url = urlparse(text)
    if parsed_url.scheme not in ("http", "https") or not parsed_url.netloc:
        raise ValueError("Enter a full http(s) link.")
    return text


def validate_cookies_browser(value):
    """Validate the selected browser key and return it (``"none"`` by default)."""
    browser = str(value or "none").strip().lower()
    if browser not in COOKIE_BROWSERS:
        raise ValueError("Choose a valid browser for cookies.")
    return browser


def validate_cookies_file(path):
    """Return a readable Netscape-format cookies file path, or ``""``."""
    text = str(path or "").strip()
    if not text:
        return ""
    if not os.path.isfile(text):
        raise ValueError("Cookies file not found. Choose a valid cookies.txt file.")
    try:
        with open(text, "r", encoding="utf-8-sig", errors="replace") as cookie_file:
            first_line = cookie_file.readline().strip()
    except OSError as error:
        raise ValueError("Could not read the selected cookies file.") from error
    if first_line not in COOKIE_FILE_HEADERS:
        raise ValueError(
            "Cookies file must be Netscape/Mozilla format. Export a cookies.txt "
            "file from your browser and choose it again."
        )
    return text


def validate_cookie_options(options):
    """Return validated ``(browser, cookies_file)`` from page cookie options."""
    if not isinstance(options, dict):
        return "none", ""
    return (
        validate_cookies_browser(options.get("cookies_browser")),
        validate_cookies_file(options.get("cookies_file")),
    )


def apply_cookie_options(options, cookies_browser, cookies_file):
    """Add yt-dlp's browser or cookies-file cookie source to *options*.

    A cookies file takes precedence when both are supplied, so a browser whose
    encrypted cookie store cannot be read never blocks a working export.
    """
    if cookies_file:
        options["cookiefile"] = cookies_file
    elif cookies_browser and cookies_browser != "none":
        options["cookiesfrombrowser"] = (cookies_browser,)


def friendly_cookie_error(message, cookie_source):
    """
    Rewrite yt-dlp cookie-loading errors into actionable, user-facing text.

    Chromium browsers on Windows protect cookies with App-Bound Encryption,
    and a running browser locks its cookie database; both otherwise surface as
    the unhelpful "failed to load cookies".
    """
    cleaned_message = clean_error_message(str(message or ""))
    lowered = cleaned_message.lower()
    source = cookie_source if isinstance(cookie_source, dict) else {}
    browser = source.get("cookies_browser") or "none"
    cookies_file = source.get("cookies_file") or ""
    browser_label = COOKIE_BROWSER_LABELS.get(browser, "browser")

    if "could not copy chrome cookie database" in lowered:
        return (
            f"Could not read {browser_label} cookies because its database is locked. "
            f"Close {browser_label} completely (including background processes) and "
            "try again, or choose a cookies.txt file under Cookies file."
        )
    if "failed to decrypt with dpapi" in lowered or "app-bound encryption" in lowered:
        return (
            f"Windows App-Bound Encryption blocks reading {browser_label} cookies. "
            "Export a cookies.txt file (Netscape format) from your browser and choose "
            "it under Cookies file, or use Firefox."
        )
    if "could not find" in lowered and "cookies database" in lowered:
        return (
            f"Could not find {browser_label} cookies. Make sure {browser_label} is "
            "installed and signed in, or choose a cookies file."
        )
    if GENERIC_COOKIE_LOAD_ERROR in lowered:
        if cookies_file:
            return (
                "Could not load the selected cookies file. Export it again in "
                "Netscape/Mozilla cookies.txt format."
            )
        if browser != "none":
            return (
                f"Could not load cookies from {browser_label}. Close {browser_label} "
                "completely and try again, or export a cookies.txt file and choose it "
                "under Cookies file."
            )
        return (
            "Could not load cookies. Check the selected browser or cookies.txt file "
            "and try again."
        )
    return cleaned_message


def collect_error_messages(error, logger_messages, cookie_source):
    """Merge an exception and yt-dlp's logged errors, with cookie guidance."""
    messages = [
        clean_error_message(str(message))
        for message in logger_messages
        if str(message or "").strip()
    ]
    if error is not None:
        error_text = error_message(error)
        if GENERIC_COOKIE_LOAD_ERROR not in error_text.lower() or not messages:
            messages.insert(0, error_text)
    friendly_messages = []
    for message in messages:
        friendly = friendly_cookie_error(message, cookie_source)
        if friendly and friendly not in friendly_messages:
            friendly_messages.append(friendly)
    return friendly_messages


def url_has_playlist_parameter(url):
    """Return ``True`` when *url* carries a playlist-style query parameter."""
    query_parameters = parse_qs(urlparse(url).query)
    return any(name in query_parameters for name in PLAYLIST_QUERY_PARAMETERS)


def validate_playlist_items(items):
    """Return stripped playlist item specs or raise ``ValueError``."""
    text = str(items or "").strip()
    if not text:
        raise ValueError("Enter playlist items like 1-5, 8.")
    if PLAYLIST_ITEMS_PATTERN.fullmatch(text) is None:
        raise ValueError("Use numbers and ranges like 1-5, 8, 12.")
    return text


def normalize_parallel_fragments(value):
    """Validate the parallel-fragment count and return an integer."""
    if isinstance(value, bool) or (isinstance(value, float) and not value.is_integer()):
        raise ValueError("Parallel fragments must be a whole number.")
    try:
        fragments = int(value)
    except (TypeError, ValueError) as error:
        raise ValueError("Parallel fragments must be a whole number.") from error
    if not MIN_PARALLEL_FRAGMENTS <= fragments <= MAX_PARALLEL_FRAGMENTS:
        raise ValueError(
            f"Parallel fragments must be between {MIN_PARALLEL_FRAGMENTS} "
            f"and {MAX_PARALLEL_FRAGMENTS}."
        )
    return fragments


def validate_filename_template(template):
    """Return a safe output filename template or raise ``ValueError``."""
    text = str(template or "").strip()
    if not text:
        return DEFAULT_FILENAME_TEMPLATE
    if os.path.isabs(text) or text.startswith(("/", "\\")):
        raise ValueError("Filename template cannot be an absolute path.")
    if any(part == ".." for part in re.split(r"[\\/]", text)):
        raise ValueError("Filename template cannot leave the output folder.")
    return text


def validate_container(value):
    """Validate and return the requested video container key."""
    container = str(value or "auto").strip().lower()
    if container not in CONTAINERS:
        raise ValueError("Choose a valid video container.")
    return container


def video_format_selector(format_key, container):
    """
    Return yt-dlp's format selector for a video preset and container.

    ``None`` lets yt-dlp use its own best-quality selector.  MKV can hold any
    streams, so it keeps the unrestricted Auto selectors and relies on the
    remux step to pick the container.
    """
    if container in ("auto", "mkv"):
        return FORMAT_SELECTORS["auto"].get(format_key)
    return FORMAT_SELECTORS[container].get(format_key)


def requires_ffmpeg(request):
    """Return ``True`` when the chosen request needs FFmpeg post-processing."""
    if request["format_key"] == "audio" and request["audio_codec"] != "original":
        return True
    if request["format_key"] != "audio" and request.get("container", "auto") != "auto":
        return True
    if request["embed_thumbnail"] or request["embed_metadata"]:
        return True
    if request["sponsorblock"] or request["clip_range"]:
        return True
    if (
        request["subtitles"]
        and request["subtitle_embed"]
        and request["format_key"] != "audio"
    ):
        return True
    return False


def validate_job_request(payload):
    """
    Validate a request dictionary from the page and return a clean copy.

    Raises ``ValueError`` with a user-facing message when a field is invalid.
    """
    if not isinstance(payload, dict):
        raise ValueError("Invalid download request.")

    url = validate_url(payload.get("url"))

    output_directory = str(payload.get("output_directory") or "").strip()
    if not output_directory:
        raise ValueError("Choose an output folder first.")
    if not os.path.isdir(output_directory):
        raise ValueError("The output folder does not exist.")

    format_key = str(payload.get("format_key") or "best")
    if format_key not in FORMAT_KEYS:
        raise ValueError("Choose a valid download format.")

    container = validate_container(payload.get("container"))

    audio_codec = str(payload.get("audio_codec") or "mp3")
    if audio_codec not in AUDIO_CODECS:
        raise ValueError("Choose a valid audio format.")

    playlist_scope = str(payload.get("playlist_scope") or "all")
    if playlist_scope not in PLAYLIST_SCOPES:
        raise ValueError("Choose a valid playlist scope.")
    if playlist_scope == "single" and is_bare_playlist_url(url):
        raise ValueError(
            "That link is a whole playlist. Open the video you want and copy its link."
        )

    playlist_items = ""
    if playlist_scope == "items":
        playlist_items = validate_playlist_items(payload.get("playlist_items"))

    speed_limit = str(payload.get("speed_limit") or "").strip()
    if speed_limit:
        parse_rate_limit(speed_limit)

    clip_range = str(payload.get("clip_range") or "").strip()
    if clip_range:
        parse_clip_range(clip_range)

    cookies_browser = validate_cookies_browser(payload.get("cookies_browser"))
    cookies_file = validate_cookies_file(payload.get("cookies_file"))

    request = {
        "url": url,
        "output_directory": output_directory,
        "format_key": format_key,
        "container": container,
        "audio_codec": audio_codec,
        "playlist_scope": playlist_scope,
        "playlist_items": playlist_items,
        "subtitles": bool(payload.get("subtitles")),
        "subtitle_auto": bool(payload.get("subtitle_auto")),
        "subtitle_embed": bool(payload.get("subtitle_embed")),
        "embed_thumbnail": bool(payload.get("embed_thumbnail")),
        "embed_metadata": bool(payload.get("embed_metadata")),
        "sponsorblock": bool(payload.get("sponsorblock")),
        "skip_downloaded": bool(payload.get("skip_downloaded")),
        "cookies_browser": cookies_browser,
        "cookies_file": cookies_file,
        "speed_limit": speed_limit,
        "parallel_fragments": normalize_parallel_fragments(
            payload.get("parallel_fragments", 4)
        ),
        "clip_range": clip_range,
        "filename_template": validate_filename_template(
            payload.get("filename_template")
        ),
    }

    if requires_ffmpeg(request) and not is_ffmpeg_available():
        raise ValueError("FFmpeg not found. Run setup_ffmpeg.py or install FFmpeg.")

    return request


# ---------------------------------------------------------------------------
# yt-dlp option building
# ---------------------------------------------------------------------------


def build_download_options(
    request,
    progress_callback,
    logger,
    ffmpeg_location=None,
    archive_path=None,
):
    """
    Build the yt-dlp options dictionary for one validated download request.

    *progress_callback* is passed as yt-dlp's progress hook.  *ffmpeg_location*
    and *archive_path* are injectable for tests; otherwise bundled FFmpeg and
    the per-user archive path are resolved automatically.
    """
    options = {
        "outtmpl": os.path.join(
            request["output_directory"], request["filename_template"]
        ),
        "progress_hooks": [progress_callback] if progress_callback else [],
        "logger": logger,
        "quiet": True,
        "no_warnings": True,
        "ignoreerrors": True,
        "noplaylist": request["playlist_scope"] == "single",
        "extract_flat": False,
    }

    if request["playlist_scope"] == "items":
        options["playlist_items"] = request["playlist_items"]

    format_key = request["format_key"]
    container = request.get("container", "auto")
    audio_codec = request["audio_codec"]
    clip_range = parse_clip_range(request["clip_range"])
    postprocessors = []

    if format_key == "audio":
        options["format"] = AUDIO_ONLY_FORMAT
        if audio_codec != "original":
            postprocessors.append(
                {
                    "key": "FFmpegExtractAudio",
                    "preferredcodec": audio_codec,
                    "preferredquality": QUALITY_BY_CODEC[audio_codec],
                }
            )
    else:
        format_selector = video_format_selector(format_key, container)
        if format_selector:
            options["format"] = format_selector
        if container != "auto":
            options["merge_output_format"] = container
            postprocessors.append(
                {
                    "key": "FFmpegVideoRemuxer",
                    "preferedformat": container,
                }
            )

    if request["subtitles"]:
        options["writesubtitles"] = True
        if request["subtitle_auto"]:
            options["writeautomaticsub"] = True
        options["subtitleslangs"] = list(DEFAULT_SUBTITLE_LANGS)
        options["subtitlesformat"] = DEFAULT_SUBTITLE_FORMAT
        if request["subtitle_embed"] and format_key != "audio":
            postprocessors.append(
                {
                    "key": "FFmpegEmbedSubtitle",
                    "already_have_subtitle": True,
                }
            )

    if request["sponsorblock"]:
        postprocessors.insert(
            0,
            {
                "key": "SponsorBlock",
                "categories": set(SPONSORBLOCK_CATEGORIES),
                "when": "after_filter",
            },
        )
        postprocessors.append(
            {
                "key": "ModifyChapters",
                "remove_sponsor_segments": set(SPONSORBLOCK_CATEGORIES),
                "force_keyframes": clip_range is not None,
            }
        )

    if request["embed_metadata"]:
        postprocessors.append(
            {
                "key": "FFmpegMetadata",
                "add_metadata": True,
                "add_chapters": True,
                "add_infojson": False,
            }
        )

    if request["embed_thumbnail"]:
        # WebM cannot carry an embedded thumbnail, and "original audio" may
        # land in a container that cannot hold cover art either.
        thumbnail_supported = (
            audio_codec != "original" if format_key == "audio" else container != "webm"
        )
        if thumbnail_supported:
            options["writethumbnail"] = True
            postprocessors.append({"key": "EmbedThumbnail"})

    if postprocessors:
        options["postprocessors"] = postprocessors

    if request["skip_downloaded"]:
        download_archive = archive_path or archive_file_path()
        archive_directory = os.path.dirname(download_archive)
        if archive_directory:
            os.makedirs(archive_directory, exist_ok=True)
        options["download_archive"] = download_archive

    apply_cookie_options(
        options,
        request.get("cookies_browser", "none"),
        request.get("cookies_file", ""),
    )

    rate_limit = parse_rate_limit(request["speed_limit"])
    if rate_limit is not None:
        options["ratelimit"] = rate_limit

    if request["parallel_fragments"] > 1:
        options["concurrent_fragment_downloads"] = request["parallel_fragments"]

    if clip_range is not None:
        start_seconds, end_seconds = clip_range
        options["download_ranges"] = make_range_callback(start_seconds, end_seconds)
        options["force_keyframes_at_cuts"] = True

    resolved_ffmpeg_location = (
        ffmpeg_location if ffmpeg_location is not None else find_ffmpeg_location()
    )
    if resolved_ffmpeg_location is not None:
        options["ffmpeg_location"] = resolved_ffmpeg_location

    return options


# ---------------------------------------------------------------------------
# Preview extraction
# ---------------------------------------------------------------------------


def _thumbnail_url(info):
    """Pick the best thumbnail URL from a yt-dlp info dictionary."""
    thumbnail = info.get("thumbnail")
    if isinstance(thumbnail, str) and thumbnail:
        return thumbnail
    thumbnails = info.get("thumbnails") or []
    for candidate in reversed(thumbnails):
        candidate_url = candidate.get("url") if isinstance(candidate, dict) else None
        if isinstance(candidate_url, str) and candidate_url:
            return candidate_url
    return ""


def _playlist_entries(info):
    """Return the non-empty entries of a playlist info dictionary."""
    entries = info.get("entries") or []
    return [entry for entry in entries if entry]


def _playlist_display_info(info):
    """Borrow a thumbnail and uploader from the first entry when missing."""
    entries = _playlist_entries(info)
    if not entries:
        return info
    first_entry = entries[0]
    display_info = dict(info)
    if not _thumbnail_url(display_info):
        thumbnail = _thumbnail_url(first_entry)
        if thumbnail:
            display_info["thumbnail"] = thumbnail
    if not (
        display_info.get("uploader")
        or display_info.get("channel")
        or display_info.get("creator")
    ):
        uploader = first_entry.get("uploader") or first_entry.get("channel")
        if uploader:
            display_info["uploader"] = uploader
    return display_info


def _preview_logger():
    """Return a quiet logger that keeps extraction errors out of the console."""
    return DownloadLogger()


def _run_preview_extraction(url, options, cookie_source):
    """Run preview extraction, turning cookie failures into clear ValueErrors."""
    logger = options["logger"]
    try:
        with yt_dlp.YoutubeDL(options) as youtube_downloader:
            return youtube_downloader.extract_info(url, download=False)
    except Exception as error:
        combined = f"{error} {' '.join(logger.error_messages)}".lower()
        if "cookie" in combined or "dpapi" in combined:
            messages = collect_error_messages(
                error, logger.error_messages, cookie_source
            )
            raise ValueError(" ".join(messages)) from error
        raise


def _apply_preview_cookies(options, cookie_source):
    """Add validated browser/file cookie sources to preview options."""
    if not isinstance(cookie_source, dict):
        return
    apply_cookie_options(
        options,
        cookie_source.get("cookies_browser", "none"),
        cookie_source.get("cookies_file", ""),
    )


def _extract_single_info(url, cookie_source=None):
    """Extract metadata for one video, ignoring any playlist on the URL."""
    options = {
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        "noplaylist": True,
        "socket_timeout": PREVIEW_SOCKET_TIMEOUT_SECONDS,
        "logger": _preview_logger(),
    }
    _apply_preview_cookies(options, cookie_source)
    return _run_preview_extraction(url, options, cookie_source or {})


def _extract_flat_playlist_info(url, cookie_source=None):
    """Extract flat playlist metadata without resolving every entry."""
    options = {
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        "ignoreerrors": True,
        "extract_flat": True,
        "noplaylist": False,
        "socket_timeout": PREVIEW_SOCKET_TIMEOUT_SECONDS,
        "logger": _preview_logger(),
    }
    _apply_preview_cookies(options, cookie_source)
    return _run_preview_extraction(url, options, cookie_source or {})


def _entry_filesize(entry):
    """Return a positive byte size from a yt-dlp format entry, else ``None``."""
    size = entry.get("filesize") or entry.get("filesize_approx")
    if isinstance(size, (int, float)) and size > 0:
        return int(size)
    return None


def _approx_filesize(info):
    """Return an approximate file size in bytes when yt-dlp provides one."""
    requested_sizes = [
        _entry_filesize(entry) for entry in info.get("requested_formats") or []
    ]
    if requested_sizes and all(size is not None for size in requested_sizes):
        return sum(requested_sizes)
    return _entry_filesize(info)


def _build_preview_result(
    url,
    info,
    playlist_count=None,
    playlist_title=None,
    is_playlist=False,
):
    """Build the JSON-friendly preview dictionary returned to the page."""
    duration = info.get("duration")
    if not isinstance(duration, (int, float)) or duration <= 0:
        duration = None
    uploader = (
        info.get("uploader")
        or info.get("channel")
        or info.get("creator")
        or info.get("extractor_key")
        or ""
    )
    extractor = info.get("extractor_key") or info.get("extractor") or ""
    title = info.get("title") or info.get("id") or url
    return {
        "url": url,
        "title": str(title),
        "uploader": str(uploader),
        "duration": duration,
        "duration_text": format_duration(duration),
        "thumbnail": _thumbnail_url(info),
        "extractor": str(extractor),
        "view_count": info.get("view_count"),
        "is_playlist": bool(is_playlist or playlist_count),
        "playlist_count": playlist_count,
        "playlist_title": playlist_title,
        "url_is_bare_playlist": is_bare_playlist_url(url),
        "has_playlist_hint": url_has_playlist_parameter(url),
        "approx_filesize": _approx_filesize(info),
    }


def preview_url(url, cookie_options=None):
    """
    Return preview metadata for *url* without downloading anything.

    *cookie_options* may carry ``cookies_browser`` and ``cookies_file`` from
    the page so auth-gated previews use the same cookie source as downloads.
    Raises ``ValueError`` for invalid URLs, cookie sources, or unreadable
    links.  A watch URL that also names a playlist is previewed as its video,
    with a flat lookup used only to count the playlist entries.
    """
    validated_url = validate_url(url)
    cookies_browser, cookies_file = validate_cookie_options(cookie_options)
    cookie_source = {
        "cookies_browser": cookies_browser,
        "cookies_file": cookies_file,
    }
    bare_playlist = is_bare_playlist_url(validated_url)
    playlist_hint = url_has_playlist_parameter(validated_url)

    if bare_playlist:
        playlist_info = _extract_flat_playlist_info(validated_url, cookie_source)
        if not playlist_info:
            raise ValueError(
                "Could not read that playlist. Check the link and try again."
            )
        entries = _playlist_entries(playlist_info)
        return _build_preview_result(
            validated_url,
            _playlist_display_info(playlist_info),
            playlist_count=len(entries) or None,
            playlist_title=playlist_info.get("title"),
            is_playlist=True,
        )

    info = _extract_single_info(validated_url, cookie_source)
    if not info:
        raise ValueError("Could not read that link. Check the URL and try again.")

    if info.get("_type") in ("playlist", "multi_video"):
        entries = _playlist_entries(info)
        return _build_preview_result(
            validated_url,
            _playlist_display_info(info),
            playlist_count=len(entries) or None,
            playlist_title=info.get("title"),
            is_playlist=True,
        )

    playlist_count = None
    playlist_title = None
    if playlist_hint:
        try:
            playlist_info = _extract_flat_playlist_info(validated_url, cookie_source)
            if playlist_info and playlist_info.get("_type") in (
                "playlist",
                "multi_video",
            ):
                playlist_count = len(_playlist_entries(playlist_info)) or None
                playlist_title = playlist_info.get("title")
        except Exception:
            # The video preview is still useful if the playlist lookup fails.
            playlist_count = None
            playlist_title = None

    return _build_preview_result(
        validated_url,
        info,
        playlist_count=playlist_count,
        playlist_title=playlist_title,
    )


# ---------------------------------------------------------------------------
# Queue jobs
# ---------------------------------------------------------------------------


def describe_request(request):
    """Return a short human-readable summary of a request's output format."""
    format_key = request["format_key"]
    if format_key == "audio":
        return f"Audio · {CODEC_LABELS[request['audio_codec']]}"
    if format_key == "best":
        return "Video · Best quality"
    return f"Video · {FORMAT_LABELS[format_key]}"


def _clean_short_text(value, limit=300):
    """Return a stripped string capped to *limit* characters."""
    text = str(value or "").strip()
    if len(text) > limit:
        return text[: limit - 1].rstrip() + "…"
    return text


@dataclass
class DownloadJob:
    """One queued download and its latest reported progress."""

    job_id: str
    request: dict
    title: str = ""
    thumbnail: str = ""
    status: str = STATUS_QUEUED
    percent: float = 0.0
    downloaded_bytes: int = 0
    total_bytes: int = 0
    speed: float | None = None
    eta: int | None = None
    filename: str = ""
    playlist_index: int | None = None
    playlist_count: int | None = None
    phase: str = ""
    errors: list[str] = field(default_factory=list)
    cancel_event: threading.Event = field(default_factory=threading.Event)
    last_progress_emit: float = 0.0

    def to_view(self):
        """Return a JSON-friendly snapshot of the job for the page."""
        return {
            "id": self.job_id,
            "url": self.request["url"],
            "title": self.title or self.request["url"],
            "thumbnail": self.thumbnail,
            "status": self.status,
            "detail": describe_request(self.request),
            "percent": round(self.percent, 1),
            "downloaded_bytes": self.downloaded_bytes,
            "total_bytes": self.total_bytes,
            "speed": self.speed,
            "eta": self.eta,
            "filename": self.filename,
            "playlist_index": self.playlist_index,
            "playlist_count": self.playlist_count,
            "phase": self.phase,
            "errors": list(self.errors),
        }


class DownloadQueue:
    """
    Sequential download queue running yt-dlp on one background worker thread.

    Events are sent through *on_event*: ``queue`` snapshots whenever jobs are
    added, removed, or change lifecycle state; throttled ``progress`` events
    while downloading; and short ``notice`` events for toasts.
    """

    def __init__(self, on_event=None):
        """Create an empty queue that reports events through *on_event*."""
        self._on_event = on_event
        self._lock = threading.RLock()
        self._jobs = []
        self._active_job = None
        self._worker_thread = None

    # -- Public API ---------------------------------------------------------

    def add_job(self, payload):
        """Validate *payload*, append a job, and start the worker if idle."""
        request = validate_job_request(payload)
        title = _clean_short_text(payload.get("title"))
        thumbnail = _clean_short_text(payload.get("thumbnail"), 1000)
        job = DownloadJob(
            job_id=uuid.uuid4().hex[:10],
            request=request,
            title=title,
            thumbnail=thumbnail,
        )

        thread_to_start = None
        with self._lock:
            self._jobs.append(job)
            if self._worker_thread is None or not self._worker_thread.is_alive():
                self._worker_thread = threading.Thread(
                    target=self._worker_loop,
                    name="webview-download-queue",
                    daemon=True,
                )
                thread_to_start = self._worker_thread

        self._emit_queue()
        if thread_to_start is not None:
            thread_to_start.start()
        return job.job_id

    def remove_job(self, job_id):
        """Remove a queued or finished job; return ``False`` for the active job."""
        with self._lock:
            job = self._find_job_locked(job_id)
            if job is None:
                return False
            if job is self._active_job or job.status in (
                STATUS_ACTIVE,
                STATUS_CANCELLING,
            ):
                return False
            self._jobs = [candidate for candidate in self._jobs if candidate is not job]

        self._emit_queue()
        return True

    def cancel_all(self):
        """Request cancellation of the active job and drop all queued jobs."""
        with self._lock:
            if self._active_job is not None:
                self._active_job.cancel_event.set()
                if self._active_job.status == STATUS_ACTIVE:
                    self._active_job.status = STATUS_CANCELLING
            self._jobs = [job for job in self._jobs if job.status != STATUS_QUEUED]

        self._emit_queue()
        return True

    def state(self):
        """Return the current queue snapshot for the page."""
        with self._lock:
            active_id = self._active_job.job_id if self._active_job else None
            return {
                "jobs": [job.to_view() for job in self._jobs],
                "active_id": active_id,
            }

    # -- Internals ----------------------------------------------------------

    def _find_job_locked(self, job_id):
        """Return the job with *job_id*; caller must hold the lock."""
        for job in self._jobs:
            if job.job_id == job_id:
                return job
        return None

    def _emit(self, event):
        """Deliver *event* to the page callback, ignoring closed-window errors."""
        if self._on_event is None:
            return
        try:
            self._on_event(event)
        except Exception:
            # A closing webview can reject evaluate_js; the queue must survive.
            pass

    def _emit_queue(self):
        """Send a full queue snapshot to the page."""
        snapshot = self.state()
        self._emit({"type": EVENT_QUEUE, **snapshot})

    def _emit_notice(self, level, message):
        """Send a short toast-style notice to the page."""
        self._emit({"type": EVENT_NOTICE, "level": level, "message": message})

    def _worker_loop(self):
        """Run queued jobs one after another until the queue is empty."""
        while True:
            with self._lock:
                job = next(
                    (
                        candidate
                        for candidate in self._jobs
                        if candidate.status == STATUS_QUEUED
                    ),
                    None,
                )
                if job is None:
                    self._worker_thread = None
                    return
                job.status = STATUS_ACTIVE
                self._active_job = job

            self._emit_queue()
            job_title = self._run_job(job)

            with self._lock:
                if self._active_job is job:
                    self._active_job = None
                finished_status = job.status
                error_count = len(job.errors)
                first_error = job.errors[0] if job.errors else ""

            self._emit_queue()
            self._emit_finished_notice(
                job_title, finished_status, error_count, first_error
            )

    def _emit_finished_notice(
        self, job_title, finished_status, error_count, first_error
    ):
        """Send the toast notice matching how a job ended."""
        display_title = job_title or "Download"
        if finished_status == STATUS_COMPLETED:
            self._emit_notice(NOTICE_SUCCESS, f"Download complete: {display_title}")
        elif finished_status == STATUS_CANCELLED:
            self._emit_notice(NOTICE_INFO, f"Cancelled: {display_title}")
        elif finished_status == STATUS_ERROR:
            message = f"Finished with {error_count} error(s): {display_title}"
            if first_error:
                message += f" — {first_error}"
            self._emit_notice(NOTICE_DANGER, _clean_short_text(message, 400))

    def _run_job(self, job):
        """Download one job and set its final status and errors."""
        logger = DownloadLogger()
        options = build_download_options(
            job.request,
            functools.partial(self._on_progress, job),
            logger,
        )

        try:
            with yt_dlp.YoutubeDL(options) as youtube_downloader:
                return_code = youtube_downloader.download([job.request["url"]])

            if job.cancel_event.is_set():
                job.status = STATUS_CANCELLED
            else:
                errors = [
                    friendly_cookie_error(message, job.request)
                    for message in logger.error_messages
                ]
                if return_code != 0 and not errors:
                    errors.append(f"yt-dlp exited with code {return_code}")
                job.errors = errors
                job.percent = COMPLETE_PERCENT if not errors else job.percent
                job.status = STATUS_ERROR if errors else STATUS_COMPLETED
        except yt_dlp.utils.DownloadCancelled:
            job.status = STATUS_CANCELLED
        except Exception as error:
            if job.cancel_event.is_set():
                job.status = STATUS_CANCELLED
            else:
                job.errors = collect_error_messages(
                    error, logger.error_messages, job.request
                ) or [error_message(error)]
                job.status = STATUS_ERROR

        return job.title or job.request["url"]

    def _on_progress(self, job, progress_data):
        """Translate yt-dlp progress callbacks into throttled bridge events."""
        if job.cancel_event.is_set():
            raise yt_dlp.utils.DownloadCancelled("Cancelled by user")

        progress_status = progress_data.get("status")
        info = progress_data.get("info_dict") or {}
        if not job.title and info.get("title"):
            job.title = str(info["title"])

        if progress_status == "downloading":
            total_bytes = progress_data.get("total_bytes") or progress_data.get(
                "total_bytes_estimate"
            )
            total_bytes = int(total_bytes) if total_bytes else 0
            downloaded_bytes = int(progress_data.get("downloaded_bytes") or 0)
            percent = (
                downloaded_bytes / total_bytes * COMPLETE_PERCENT if total_bytes else 0
            )
            filename = progress_data.get("filename") or ""
            speed = progress_data.get("speed")
            eta = progress_data.get("eta")

            now = time.monotonic()
            should_emit = (
                now - job.last_progress_emit >= PROGRESS_EMIT_INTERVAL_SECONDS
                or percent >= COMPLETE_PERCENT
            )
            with self._lock:
                job.percent = percent
                job.downloaded_bytes = downloaded_bytes
                job.total_bytes = total_bytes
                job.filename = os.path.basename(filename)
                job.speed = speed
                job.eta = eta
                job.playlist_index = info.get("playlist_index")
                job.playlist_count = info.get("playlist_count")
                job.phase = PHASE_DOWNLOADING

            if should_emit:
                job.last_progress_emit = now
                self._emit(
                    {
                        "type": EVENT_PROGRESS,
                        "job_id": job.job_id,
                        "phase": PHASE_DOWNLOADING,
                        "percent": round(percent, 1),
                        "speed": speed,
                        "eta": eta,
                        "downloaded_bytes": downloaded_bytes,
                        "total_bytes": total_bytes,
                        "filename": job.filename,
                        "playlist_index": job.playlist_index,
                        "playlist_count": job.playlist_count,
                        "title": job.title,
                    }
                )
        elif progress_status == "finished":
            with self._lock:
                job.percent = COMPLETE_PERCENT
                job.phase = PHASE_PROCESSING
            self._emit(
                {
                    "type": EVENT_PROGRESS,
                    "job_id": job.job_id,
                    "phase": PHASE_PROCESSING,
                    "percent": float(COMPLETE_PERCENT),
                    "filename": job.filename,
                    "playlist_index": job.playlist_index,
                    "playlist_count": job.playlist_count,
                    "title": job.title,
                }
            )


def error_message(error):
    """Return a cleaned, user-facing error message for an exception."""
    message = clean_error_message(str(error)) or type(error).__name__
    return _clean_short_text(message, ERROR_MESSAGE_LIMIT)
