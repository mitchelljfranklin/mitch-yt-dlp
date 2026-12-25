"""
pywebview bridge and window runner for Mitch-yt-dlp.

The page calls public ``WebApi`` methods through ``window.pywebview.api`` and
receives queue snapshots, progress, and toasts through ``evaluate_js``.
``web_downloader`` and ``web_settings`` hold the UI-independent logic, keeping
the bridge small and testable without pywebview installed.
"""

import json
import os
import sys
import threading
import time
from pathlib import Path

from version import APP_VERSION
from web_downloader import (
    YT_DLP_VERSION,
    DownloadQueue,
    error_message,
    find_ffmpeg_location,
    is_ffmpeg_available,
    preview_url,
    validate_cookies_file,
)
from web_settings import (
    DEFAULT_SETTINGS,
    MAX_PARALLEL_FRAGMENTS,
    MIN_PARALLEL_FRAGMENTS,
    archive_file_path,
    default_output_directory,
    load_settings,
    normalize_settings,
    settings_file_path,
)
from web_settings import (
    save_settings as persist_settings,
)

WINDOW_TITLE = "Mitch-yt-dlp"
WEB_DIRECTORY_NAME = "web"
INDEX_FILE_NAME = "index.html"
WINDOW_WIDTH = 1320
WINDOW_HEIGHT = 920
MINIMUM_WINDOW_SIZE = (1024, 720)
WINDOW_BACKGROUND_COLOR = "#060d17"
DEBUG_ENVIRONMENT_VARIABLE = "MITCH_WEBVIEW_DEBUG"

CF_UNICODETEXT = 13
CLIPBOARD_OPEN_ATTEMPTS = 10
CLIPBOARD_RETRY_DELAY_SECONDS = 0.02


def web_assets_directory():
    """Return the directory holding the HTML, CSS, JS, and logo assets."""
    if getattr(sys, "_MEIPASS", False):
        return os.path.join(sys._MEIPASS, WEB_DIRECTORY_NAME)
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), WEB_DIRECTORY_NAME)


def index_file_path():
    """Return the absolute path of the application's HTML page."""
    return os.path.join(web_assets_directory(), INDEX_FILE_NAME)


def _read_clipboard_text():
    """Return Unicode text from the Windows clipboard, or an empty string."""
    if os.name != "nt":
        return ""

    import ctypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    user32.OpenClipboard.argtypes = [ctypes.c_void_p]
    user32.OpenClipboard.restype = ctypes.c_int
    user32.CloseClipboard.argtypes = []
    user32.CloseClipboard.restype = ctypes.c_int
    user32.GetClipboardData.argtypes = [ctypes.c_uint]
    user32.GetClipboardData.restype = ctypes.c_void_p

    kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
    kernel32.GlobalUnlock.restype = ctypes.c_int

    opened = False
    for _ in range(CLIPBOARD_OPEN_ATTEMPTS):
        if user32.OpenClipboard(None):
            opened = True
            break
        time.sleep(CLIPBOARD_RETRY_DELAY_SECONDS)
    if not opened:
        return ""

    try:
        handle = user32.GetClipboardData(CF_UNICODETEXT)
        if not handle:
            return ""
        pointer = kernel32.GlobalLock(handle)
        if not pointer:
            return ""
        try:
            return ctypes.wstring_at(pointer)
        finally:
            kernel32.GlobalUnlock(handle)
    finally:
        user32.CloseClipboard()


class WebApi:
    """JavaScript API methods and state backing the application window."""

    def __init__(self):
        """Load application settings and create the download queue."""
        self._window = None
        self._settings_lock = threading.Lock()
        stored_settings = load_settings()
        if not os.path.isdir(stored_settings.get("output_directory") or ""):
            stored_settings["output_directory"] = default_output_directory()
        self._settings = normalize_settings(stored_settings)
        self.queue = DownloadQueue(on_event=self._send_event)

    def attach_window(self, window):
        """Remember the webview window and hook its closing event."""
        self._window = window
        self._window.events.closing += self._on_window_closing

    def _on_window_closing(self):
        """Cancel active work and save settings as the window closes."""
        self._window = None
        self.queue.cancel_all()
        with self._settings_lock:
            persist_settings(dict(self._settings))

    def _send_event(self, event):
        """Push a JSON event into the page, ignoring a closing window."""
        window = self._window
        if window is None:
            return
        try:
            payload = json.dumps(event, ensure_ascii=True, default=str)
            window.evaluate_js(f"window.mitch && window.mitch.handleEvent({payload})")
        except Exception:
            # The window can disappear between a worker event and this call.
            pass

    # -- Page lifecycle -----------------------------------------------------

    def bootstrap(self):
        """Return engine details, saved settings, and the current queue."""
        with self._settings_lock:
            settings = dict(self._settings)
            persist_settings(settings)

        ffmpeg_location = find_ffmpeg_location()
        try:
            archive_path = archive_file_path()
        except OSError:
            archive_path = ""
        return {
            "ok": True,
            "app_version": APP_VERSION,
            "yt_dlp_version": YT_DLP_VERSION,
            "ffmpeg_available": is_ffmpeg_available(),
            "ffmpeg_bundled": ffmpeg_location is not None,
            "ffmpeg_location": ffmpeg_location or "",
            "settings": settings,
            "defaults": dict(DEFAULT_SETTINGS),
            "limits": {
                "minParallelFragments": MIN_PARALLEL_FRAGMENTS,
                "maxParallelFragments": MAX_PARALLEL_FRAGMENTS,
            },
            "settings_path": settings_file_path(),
            "archive_path": archive_path,
            "queue": self.queue.state(),
        }

    # -- Preview and downloads ---------------------------------------------

    def preview(self, url, options=None):
        """Return preview metadata for *url* using optional cookie settings."""
        try:
            return {"ok": True, "preview": preview_url(url, options)}
        except Exception as error:
            return {"ok": False, "error": error_message(error)}

    def add_job(self, payload):
        """Validate a page request and append it to the download queue."""
        try:
            job_id = self.queue.add_job(payload)
        except Exception as error:
            return {"ok": False, "error": error_message(error)}
        return {"ok": True, "job_id": job_id}

    def remove_job(self, job_id):
        """Remove a queued or finished job from the queue."""
        if not isinstance(job_id, str) or not job_id:
            return {"ok": False, "error": "Invalid queue item."}
        if not self.queue.remove_job(job_id):
            return {
                "ok": False,
                "error": "Only queued or finished items can be removed.",
            }
        return {"ok": True}

    def cancel_all(self):
        """Cancel the active download and clear waiting jobs."""
        self.queue.cancel_all()
        return {"ok": True}

    # -- Settings, folders, clipboard --------------------------------------

    def save_settings(self, settings):
        """Persist the page's current preferences."""
        if not isinstance(settings, dict):
            return {"ok": False, "error": "Invalid settings."}
        with self._settings_lock:
            normalized = normalize_settings(settings)
            if not os.path.isdir(normalized["output_directory"]):
                current_output = self._settings["output_directory"]
                if os.path.isdir(current_output):
                    normalized["output_directory"] = current_output
                else:
                    normalized["output_directory"] = default_output_directory()
            if not persist_settings(normalized):
                return {"ok": False, "error": "Could not save settings to disk."}
            self._settings = normalized
        return {"ok": True}

    def reset_settings(self):
        """Restore default preferences while keeping a valid output folder."""
        with self._settings_lock:
            current_output = self._settings.get("output_directory", "")
            reset_values = dict(DEFAULT_SETTINGS)
            if current_output and os.path.isdir(current_output):
                reset_values["output_directory"] = current_output
            else:
                reset_values["output_directory"] = default_output_directory()
            normalized = normalize_settings(reset_values)
            if not persist_settings(normalized):
                return {"ok": False, "error": "Could not save settings to disk."}
            self._settings = normalized
            return {"ok": True, "settings": dict(normalized)}

    def choose_folder(self):
        """Show the folder picker and save the chosen output directory."""
        window = self._window
        if window is None:
            return {"ok": False, "error": "Window is not ready yet."}

        with self._settings_lock:
            current_output = self._settings.get("output_directory", "")
        try:
            import webview

            selection = window.create_file_dialog(
                webview.FileDialog.FOLDER,
                directory=current_output if os.path.isdir(current_output) else "",
            )
        except Exception as error:
            return {"ok": False, "error": error_message(error)}

        if not selection:
            return {"ok": False, "cancelled": True}
        selected = selection[0] if isinstance(selection, (list, tuple)) else selection
        try:
            selected_path = os.fspath(selected) if selected else ""
        except TypeError:
            selected_path = ""
        if not selected_path or not os.path.isdir(selected_path):
            return {"ok": False, "error": "That folder could not be used."}

        with self._settings_lock:
            updated = dict(self._settings)
            updated["output_directory"] = selected_path
            normalized = normalize_settings(updated)
            if not persist_settings(normalized):
                return {"ok": False, "error": "Could not save settings to disk."}
            self._settings = normalized
        return {"ok": True, "path": selected_path}

    def choose_cookies_file(self):
        """Show a file picker for a Netscape-format cookies.txt export."""
        window = self._window
        if window is None:
            return {"ok": False, "error": "Window is not ready yet."}

        with self._settings_lock:
            current_file = self._settings.get("cookies_file", "")
        start_directory = os.path.expanduser("~")
        if current_file:
            current_directory = os.path.dirname(current_file)
            if current_directory and os.path.isdir(current_directory):
                start_directory = current_directory
        try:
            import webview

            selection = window.create_file_dialog(
                webview.FileDialog.OPEN,
                directory=start_directory,
                allow_multiple=False,
                file_types=("Cookies text files (*.txt)", "All files (*.*)"),
            )
        except Exception as error:
            return {"ok": False, "error": error_message(error)}

        if not selection:
            return {"ok": False, "cancelled": True}
        selected = selection[0] if isinstance(selection, (list, tuple)) else selection
        try:
            selected_path = os.fspath(selected) if selected else ""
        except TypeError:
            selected_path = ""
        if not selected_path or not os.path.isfile(selected_path):
            return {"ok": False, "error": "That cookies file could not be used."}
        try:
            selected_path = validate_cookies_file(selected_path)
        except ValueError as error:
            return {"ok": False, "error": str(error)}

        with self._settings_lock:
            updated = dict(self._settings)
            updated["cookies_file"] = selected_path
            updated["cookies_browser"] = "none"
            normalized = normalize_settings(updated)
            if not persist_settings(normalized):
                return {"ok": False, "error": "Could not save settings to disk."}
            self._settings = normalized
        return {"ok": True, "path": selected_path}

    def open_folder(self):
        """Open the output folder in Windows File Explorer."""
        with self._settings_lock:
            directory = self._settings.get("output_directory", "")
        if not directory or not os.path.isdir(directory):
            return {"ok": False, "error": "The output folder does not exist yet."}
        if not hasattr(os, "startfile"):
            return {
                "ok": False,
                "error": "Opening folders is only supported on Windows.",
            }
        try:
            os.startfile(directory)
        except OSError as error:
            return {"ok": False, "error": error_message(error)}
        return {"ok": True}

    def read_clipboard(self):
        """Return text from the Windows clipboard for the Paste button."""
        try:
            text = _read_clipboard_text()
        except Exception as error:
            return {"ok": False, "error": error_message(error)}
        return {"ok": True, "text": text}


def run():
    """Create the pywebview window and enter its GUI loop."""
    import webview

    index_path = index_file_path()
    if not os.path.isfile(index_path):
        raise FileNotFoundError(f"Web UI not found: {index_path}")

    api = WebApi()
    window = webview.create_window(
        WINDOW_TITLE,
        url=Path(index_path).resolve().as_uri(),
        js_api=api,
        width=WINDOW_WIDTH,
        height=WINDOW_HEIGHT,
        min_size=MINIMUM_WINDOW_SIZE,
        background_color=WINDOW_BACKGROUND_COLOR,
    )
    api.attach_window(window)
    debug_enabled = os.environ.get(DEBUG_ENVIRONMENT_VARIABLE) == "1"
    webview.start(debug=debug_enabled)
