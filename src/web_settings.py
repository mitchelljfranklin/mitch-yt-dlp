"""
Settings persistence for Mitch-yt-dlp.

Settings live in ``%APPDATA%\\Mitch-yt-dlp\\webview-settings.json`` so the
chosen output folder and every option survive restarts.  Loading is
deliberately forgiving: a missing, unreadable, or malformed file falls back to
defaults, and only values of the expected type and shape survive.
"""

import json
import os
import tempfile

APPLICATION_DIRECTORY_NAME = "Mitch-yt-dlp"
SETTINGS_FILE_NAME = "webview-settings.json"
ARCHIVE_FILE_NAME = "archive.txt"

DEFAULT_FILENAME_TEMPLATE = "%(title)s [%(id)s].%(ext)s"
MAX_PARALLEL_FRAGMENTS = 16
MIN_PARALLEL_FRAGMENTS = 1

DEFAULT_SETTINGS = {
    "output_directory": "",
    "format_key": "best",
    "container": "auto",
    "audio_codec": "mp3",
    "playlist_scope": "all",
    "playlist_items": "",
    "subtitles": False,
    "subtitle_auto": True,
    "subtitle_embed": True,
    "embed_thumbnail": True,
    "embed_metadata": True,
    "sponsorblock": False,
    "skip_downloaded": False,
    "cookies_browser": "none",
    "cookies_file": "",
    "speed_limit": "",
    "parallel_fragments": 4,
    "clip_range": "",
    "filename_template": DEFAULT_FILENAME_TEMPLATE,
}

ALLOWED_VALUES = {
    "format_key": ("best", "1080", "720", "audio"),
    "container": ("auto", "mp4", "mkv", "webm"),
    "audio_codec": ("mp3", "m4a", "opus", "original"),
    "playlist_scope": ("all", "single", "items"),
    "cookies_browser": (
        "none",
        "edge",
        "chrome",
        "brave",
        "firefox",
        "chromium",
        "opera",
        "vivaldi",
    ),
}


def application_directory():
    """Return the per-user directory holding Mitch-yt-dlp application data."""
    application_data = os.environ.get("APPDATA")
    if not application_data:
        application_data = os.path.join(os.path.expanduser("~"), ".config")
    return os.path.join(application_data, APPLICATION_DIRECTORY_NAME)


def settings_file_path():
    """Return the per-user settings file path."""
    return os.path.join(application_directory(), SETTINGS_FILE_NAME)


def archive_file_path():
    """Return the download-archive path, creating its directory if needed."""
    directory = application_directory()
    os.makedirs(directory, exist_ok=True)
    return os.path.join(directory, ARCHIVE_FILE_NAME)


def default_output_directory():
    """Return Downloads when it exists, otherwise the user's home folder."""
    downloads_directory = os.path.join(os.path.expanduser("~"), "Downloads")
    if os.path.isdir(downloads_directory):
        return downloads_directory
    return os.path.expanduser("~")


def normalize_settings(stored_settings):
    """
    Merge *stored_settings* over the defaults, keeping only valid entries.

    Unknown keys and values of the wrong type or outside an allowed set are
    ignored, so hand-edited or older files cannot put the UI into a bad state.
    """
    settings = dict(DEFAULT_SETTINGS)
    if not isinstance(stored_settings, dict):
        return settings

    for key, default_value in DEFAULT_SETTINGS.items():
        stored_value = stored_settings.get(key)
        if type(stored_value) is not type(default_value):
            continue
        if key in ALLOWED_VALUES and stored_value not in ALLOWED_VALUES[key]:
            continue
        if key == "parallel_fragments" and not (
            MIN_PARALLEL_FRAGMENTS <= stored_value <= MAX_PARALLEL_FRAGMENTS
        ):
            continue
        settings[key] = stored_value

    if settings["cookies_file"]:
        settings["cookies_browser"] = "none"
    return settings


def load_settings(path=None):
    """Load settings from *path*, falling back to defaults on any problem."""
    try:
        with open(path or settings_file_path(), "r", encoding="utf-8") as settings_file:
            stored_settings = json.load(settings_file)
    except OSError, ValueError:
        return dict(DEFAULT_SETTINGS)

    return normalize_settings(stored_settings)


def save_settings(settings, path=None):
    """
    Write *settings* to *path* atomically.

    Returns ``True`` on success.  Each write uses a unique temporary file in
    the destination directory and removes it on failure, so concurrent saves
    or a read-only profile can never leave a half-written settings file.
    """
    destination_path = path or settings_file_path()
    destination_directory = os.path.dirname(os.path.abspath(destination_path))
    normalized_settings = normalize_settings(settings)
    temporary_path = None

    try:
        os.makedirs(destination_directory, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            "w",
            encoding="utf-8",
            dir=destination_directory,
            prefix=".webview-settings-",
            suffix=".tmp",
            delete=False,
        ) as settings_file:
            temporary_path = settings_file.name
            json.dump(normalized_settings, settings_file, indent=2)
            settings_file.flush()
            os.fsync(settings_file.fileno())
        os.replace(temporary_path, destination_path)
    except OSError:
        if temporary_path:
            try:
                os.remove(temporary_path)
            except OSError:
                pass
        return False

    return True
