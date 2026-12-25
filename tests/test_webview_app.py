import json
import sys
import types
from pathlib import Path
from types import SimpleNamespace

import pytest

import webview_app
from web_settings import (
    DEFAULT_SETTINGS,
    MAX_PARALLEL_FRAGMENTS,
    MIN_PARALLEL_FRAGMENTS,
)
from webview_app import WebApi


class FakeEvent:
    """Minimal pywebview event supporting ``+=`` handler registration."""

    def __init__(self):
        self.handlers = []

    def __iadd__(self, handler):
        self.handlers.append(handler)
        return self

    def fire(self):
        """Invoke every registered handler."""
        for handler in list(self.handlers):
            handler()


class FakeWindow:
    """Stand-in for a pywebview window used by bridge tests."""

    def __init__(self, dialog_result=None, dialog_error=None, evaluate_error=None):
        self.events = SimpleNamespace(closing=FakeEvent())
        self.dialog_result = dialog_result
        self.dialog_error = dialog_error
        self.evaluate_error = evaluate_error
        self.dialog_calls = []
        self.evaluate_calls = []

    def create_file_dialog(self, dialog_type, directory=None, **kwargs):
        """Record dialog arguments and return or raise the configured result."""
        self.dialog_calls.append((dialog_type, directory, kwargs))
        if self.dialog_error is not None:
            raise self.dialog_error
        return self.dialog_result

    def evaluate_js(self, script):
        """Record injected JavaScript and optionally fail like a closed window."""
        self.evaluate_calls.append(script)
        if self.evaluate_error is not None:
            raise self.evaluate_error
        return None


class FakeQueue:
    """Queue double recording bridge calls without running a worker thread."""

    def __init__(self):
        self.calls = []
        self.add_error = None
        self.remove_result = True
        self.next_job_id = "job-1"
        self.state_result = {"jobs": [], "active_id": None}

    def state(self):
        """Return the configured snapshot."""
        return self.state_result

    def add_job(self, payload):
        """Record the payload and return or raise the configured result."""
        self.calls.append(("add_job", payload))
        if self.add_error is not None:
            raise self.add_error
        return self.next_job_id

    def remove_job(self, job_id):
        """Record the job id and return the configured result."""
        self.calls.append(("remove_job", job_id))
        return self.remove_result

    def cancel_all(self):
        """Record a cancel request."""
        self.calls.append(("cancel_all",))
        return True


@pytest.fixture
def isolated_api(monkeypatch, tmp_path):
    """Return a builder creating WebApi with stubbed persistence and paths."""
    storage = {"settings": {}, "saved": []}

    def load_settings(path=None):
        """Return the storage's current settings copy."""
        return dict(storage["settings"])

    def save_settings(settings, path=None):
        """Record saved settings snapshots."""
        snapshot = dict(settings)
        storage["saved"].append(snapshot)
        storage["settings"] = snapshot
        return True

    monkeypatch.setattr(webview_app, "load_settings", load_settings)
    monkeypatch.setattr(webview_app, "persist_settings", save_settings)
    monkeypatch.setattr(webview_app, "default_output_directory", lambda: str(tmp_path))
    monkeypatch.setattr(
        webview_app,
        "settings_file_path",
        lambda: str(tmp_path / "webview-settings.json"),
    )
    monkeypatch.setattr(
        webview_app, "archive_file_path", lambda: str(tmp_path / "archive.txt")
    )
    monkeypatch.setattr(
        webview_app, "find_ffmpeg_location", lambda: str(tmp_path / "bin")
    )
    monkeypatch.setattr(webview_app, "is_ffmpeg_available", lambda: True)

    def build(initial_settings=None):
        """Create a WebApi backed by the stubbed storage."""
        storage["settings"] = dict(initial_settings or {})
        return WebApi()

    build.storage = storage
    return build


def make_fake_webview(window):
    """Build a fake ``webview`` module exposing FileDialog and window helpers."""
    module = types.ModuleType("webview")
    module.FileDialog = SimpleNamespace(FOLDER="folder-dialog", OPEN="open-dialog")
    module.created = {}
    module.start_calls = []

    def create_window(*args, **kwargs):
        """Record create_window arguments and return the supplied window."""
        module.created["args"] = args
        module.created["kwargs"] = kwargs
        return window

    def start(*args, **kwargs):
        """Record webview.start arguments instead of starting a GUI."""
        module.start_calls.append((args, kwargs))

    module.create_window = create_window
    module.start = start
    return module


# ---------------------------------------------------------------------------
# Asset discovery
# ---------------------------------------------------------------------------


def test_web_assets_directory_contains_application_files():
    assets = Path(webview_app.web_assets_directory())
    index_path = Path(webview_app.index_file_path())

    assert index_path == assets / "index.html"
    assert index_path.is_file()
    html = index_path.read_text(encoding="utf-8")
    for reference in ("styles.css", "app.js", "logo.png"):
        assert reference in html
        assert (assets / reference).is_file()
        assert (assets / reference).stat().st_size > 0


def test_app_js_byid_targets_exist_in_html():
    import re

    assets = Path(webview_app.web_assets_directory())
    html = (assets / "index.html").read_text(encoding="utf-8")
    script = (assets / "app.js").read_text(encoding="utf-8")

    html_ids = set(re.findall(r'\bid="([^"]+)"', html))
    referenced_ids = set(re.findall(r'byId\("([^"]+)"\)', script))
    referenced_ids |= set(re.findall(r"byId\('([^']+)'\)", script))

    assert referenced_ids
    assert referenced_ids <= html_ids, sorted(referenced_ids - html_ids)


def test_app_js_callapi_methods_exist_on_web_api():
    import inspect
    import re

    assets = Path(webview_app.web_assets_directory())
    script = (assets / "app.js").read_text(encoding="utf-8")
    called_methods = set(re.findall(r'callApi\("([^"]+)"', script))
    public_methods = {
        name
        for name, member in inspect.getmembers(WebApi, inspect.isfunction)
        if not name.startswith("_")
    }

    assert called_methods
    assert called_methods <= public_methods, sorted(called_methods - public_methods)


def test_web_assets_directory_prefers_frozen_meipass(monkeypatch, tmp_path):
    web_directory = tmp_path / "web"
    web_directory.mkdir()
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path), raising=False)

    assert webview_app.web_assets_directory() == str(web_directory)
    assert webview_app.index_file_path() == str(web_directory / "index.html")


# ---------------------------------------------------------------------------
# Bootstrap and settings
# ---------------------------------------------------------------------------


def test_web_api_constructor_replaces_missing_output_directory(isolated_api, tmp_path):
    api = isolated_api(
        {
            "output_directory": str(tmp_path / "gone"),
            "format_key": "audio",
            "parallel_fragments": True,
            "unknown": "dropped",
        }
    )

    assert api._settings["output_directory"] == str(tmp_path)
    assert api._settings["format_key"] == "audio"
    assert api._settings["parallel_fragments"] == 4
    assert "unknown" not in api._settings


def test_bootstrap_returns_engine_settings_limits_and_queue(isolated_api, tmp_path):
    api = isolated_api({"format_key": "1080", "playlist_items": "1-3, 8"})

    result = api.bootstrap()

    assert result["ok"] is True
    assert result["app_version"] == webview_app.APP_VERSION
    assert result["yt_dlp_version"] == webview_app.YT_DLP_VERSION
    assert result["ffmpeg_available"] is True
    assert result["ffmpeg_bundled"] is True
    assert result["ffmpeg_location"] == str(tmp_path / "bin")
    assert result["settings"]["format_key"] == "1080"
    assert result["settings"]["output_directory"] == str(tmp_path)
    assert result["settings"]["playlist_items"] == "1-3, 8"
    assert result["defaults"] == DEFAULT_SETTINGS
    assert result["limits"] == {
        "minParallelFragments": MIN_PARALLEL_FRAGMENTS,
        "maxParallelFragments": MAX_PARALLEL_FRAGMENTS,
    }
    assert result["settings_path"] == str(tmp_path / "webview-settings.json")
    assert result["archive_path"] == str(tmp_path / "archive.txt")
    assert result["queue"] == {"jobs": [], "active_id": None}
    assert isolated_api.storage["saved"][-1] == result["settings"]


def test_bootstrap_reports_missing_ffmpeg(isolated_api, monkeypatch):
    monkeypatch.setattr(webview_app, "is_ffmpeg_available", lambda: False)
    monkeypatch.setattr(webview_app, "find_ffmpeg_location", lambda: None)
    api = isolated_api()

    result = api.bootstrap()

    assert result["ffmpeg_available"] is False
    assert result["ffmpeg_bundled"] is False
    assert result["ffmpeg_location"] == ""


def test_bootstrap_survives_archive_directory_failure(isolated_api, monkeypatch):
    def failing_archive_path():
        """Simulate an unwritable APPDATA profile."""
        raise OSError("profile is read-only")

    monkeypatch.setattr(webview_app, "archive_file_path", failing_archive_path)
    api = isolated_api()

    result = api.bootstrap()

    assert result["ok"] is True
    assert result["archive_path"] == ""


def test_save_settings_persists_valid_values(isolated_api, tmp_path):
    api = isolated_api()
    alternate_folder = tmp_path / "alternate"
    alternate_folder.mkdir()

    result = api.save_settings(
        {
            "output_directory": str(alternate_folder),
            "format_key": "audio",
            "container": "mp4",
            "audio_codec": "opus",
            "playlist_scope": "items",
            "playlist_items": "1, 3-5",
            "subtitles": True,
            "subtitle_auto": False,
            "subtitle_embed": False,
            "embed_thumbnail": False,
            "embed_metadata": False,
            "sponsorblock": True,
            "skip_downloaded": True,
            "cookies_browser": "firefox",
            "cookies_file": str(tmp_path / "cookies.txt"),
            "speed_limit": "2 MB/s",
            "parallel_fragments": 8,
            "clip_range": "00:30-12:00",
            "filename_template": "%(title)s.%(ext)s",
            "unknown": "dropped",
        }
    )

    assert result == {"ok": True}
    saved = isolated_api.storage["saved"][-1]
    assert saved["output_directory"] == str(alternate_folder)
    assert saved["format_key"] == "audio"
    assert saved["container"] == "mp4"
    assert saved["audio_codec"] == "opus"
    assert saved["playlist_items"] == "1, 3-5"
    assert saved["cookies_file"] == str(tmp_path / "cookies.txt")
    assert saved["parallel_fragments"] == 8
    assert "unknown" not in saved
    assert api._settings["output_directory"] == str(alternate_folder)
    assert api._settings["clip_range"] == "00:30-12:00"


def test_save_settings_keeps_existing_folder_for_blank_or_missing_paths(
    isolated_api, tmp_path
):
    api = isolated_api()
    alternate_folder = tmp_path / "alternate"
    alternate_folder.mkdir()
    api.save_settings({"output_directory": str(alternate_folder)})

    assert api.save_settings({"output_directory": "", "format_key": "720"}) == {
        "ok": True
    }
    assert isolated_api.storage["saved"][-1]["output_directory"] == str(
        alternate_folder
    )

    assert api.save_settings(
        {"output_directory": str(tmp_path / "missing"), "format_key": "720"}
    ) == {"ok": True}
    assert isolated_api.storage["saved"][-1]["output_directory"] == str(
        alternate_folder
    )

    invalidated_output = {"output_directory": str(tmp_path / "missing")}
    api._settings["output_directory"] = str(tmp_path / "missing")
    assert api.save_settings(invalidated_output) == {"ok": True}
    assert isolated_api.storage["saved"][-1]["output_directory"] == str(tmp_path)


def test_save_settings_rejects_invalid_payloads(isolated_api, monkeypatch):
    api = isolated_api()

    assert api.save_settings(["not", "a", "dict"]) == {
        "ok": False,
        "error": "Invalid settings.",
    }
    assert isolated_api.storage["saved"] == []

    monkeypatch.setattr(
        webview_app, "persist_settings", lambda settings, path=None: False
    )
    previous_settings = dict(api._settings)
    assert api.save_settings({"format_key": "720"}) == {
        "ok": False,
        "error": "Could not save settings to disk.",
    }
    assert api._settings == previous_settings


def test_reset_settings_restores_defaults_and_keeps_folder(isolated_api, tmp_path):
    alternate_folder = tmp_path / "alternate"
    alternate_folder.mkdir()
    api = isolated_api(
        {
            "output_directory": str(alternate_folder),
            "format_key": "audio",
            "subtitles": True,
            "playlist_items": "1, 2",
        }
    )

    result = api.reset_settings()

    assert result["ok"] is True
    assert result["settings"]["output_directory"] == str(alternate_folder)
    for key, default_value in DEFAULT_SETTINGS.items():
        if key != "output_directory":
            assert result["settings"][key] == default_value, key
    assert isolated_api.storage["saved"][-1] == result["settings"]

    api._settings["output_directory"] = str(tmp_path / "gone")
    result = api.reset_settings()
    assert result["settings"]["output_directory"] == str(tmp_path)


# ---------------------------------------------------------------------------
# Preview, queue bridge methods, events, closing
# ---------------------------------------------------------------------------


def test_preview_returns_preview_or_error(isolated_api, monkeypatch):
    api = isolated_api()
    captured = {}

    def fake_preview(url, options=None):
        """Record preview arguments and return fake metadata."""
        captured["url"] = url
        captured["options"] = options
        return {"url": url, "title": "Example"}

    monkeypatch.setattr(webview_app, "preview_url", fake_preview)

    cookie_options = {"cookies_browser": "brave", "cookies_file": ""}
    assert api.preview("https://example.com/video", cookie_options) == {
        "ok": True,
        "preview": {"url": "https://example.com/video", "title": "Example"},
    }
    assert captured == {
        "url": "https://example.com/video",
        "options": cookie_options,
    }

    def failing_preview(url, options=None):
        """Raise a user-facing validation failure."""
        raise ValueError("ERROR: \x1b[0;31mCould not read that link\x1b[0m")

    monkeypatch.setattr(webview_app, "preview_url", failing_preview)
    result = api.preview("bad")
    assert result == {"ok": False, "error": "Could not read that link"}


def test_add_job_returns_job_id_or_error(isolated_api):
    api = isolated_api()
    api.queue = FakeQueue()
    payload = {"url": "https://example.com/video"}

    assert api.add_job(payload) == {"ok": True, "job_id": "job-1"}
    assert api.queue.calls == [("add_job", payload)]

    api.queue.add_error = ValueError("Choose a valid download format.")
    assert api.add_job(payload) == {
        "ok": False,
        "error": "Choose a valid download format.",
    }


def test_remove_job_validates_id_and_queue_result(isolated_api):
    api = isolated_api()
    api.queue = FakeQueue()

    assert api.remove_job("") == {"ok": False, "error": "Invalid queue item."}
    assert api.remove_job(123) == {"ok": False, "error": "Invalid queue item."}
    assert api.remove_job("job-1") == {"ok": True}
    assert api.queue.calls == [("remove_job", "job-1")]

    api.queue.remove_result = False
    assert api.remove_job("job-2") == {
        "ok": False,
        "error": "Only queued or finished items can be removed.",
    }


def test_cancel_all_delegates_to_queue(isolated_api):
    api = isolated_api()
    api.queue = FakeQueue()

    assert api.cancel_all() == {"ok": True}
    assert api.queue.calls == [("cancel_all",)]


def test_attach_window_closing_event_cancels_and_saves(isolated_api, tmp_path):
    api = isolated_api({"format_key": "720", "output_directory": str(tmp_path)})
    window = FakeWindow()
    api.attach_window(window)

    assert len(window.events.closing.handlers) == 1
    window.events.closing.fire()

    assert api.queue.state() == {"jobs": [], "active_id": None}
    assert isolated_api.storage["saved"][-1]["format_key"] == "720"
    assert isolated_api.storage["saved"][-1]["output_directory"] == str(tmp_path)


def test_window_closing_detaches_window_before_cancelling_queue(isolated_api):
    api = isolated_api()
    observed = {}

    class InspectingQueue(FakeQueue):
        """Queue double that records whether the window is still attached."""

        def cancel_all(self):
            """Record the window state at cancellation time."""
            observed["window"] = api._window
            return super().cancel_all()

    api.queue = InspectingQueue()
    window = FakeWindow()
    api.attach_window(window)

    window.events.closing.fire()

    assert observed["window"] is None
    api._send_event({"type": "queue", "jobs": [], "active_id": None})
    assert window.evaluate_calls == []


def test_send_event_pushes_json_to_page_and_ignores_closed_window(isolated_api):
    api = isolated_api()
    api._send_event({"type": "notice", "message": "too early"})

    window = FakeWindow()
    api.attach_window(window)
    event = {"type": "progress", "job_id": "job-1", "percent": 50.5}
    api._send_event(event)

    assert len(window.evaluate_calls) == 1
    prefix = "window.mitch && window.mitch.handleEvent("
    script = window.evaluate_calls[0]
    assert script.startswith(prefix) and script.endswith(")")
    assert json.loads(script[len(prefix) : -1]) == event

    window.evaluate_error = RuntimeError("window closed")
    api._send_event({"type": "notice", "message": "ignored"})


# ---------------------------------------------------------------------------
# Folder dialog, open folder, clipboard
# ---------------------------------------------------------------------------


def test_choose_folder_requires_window(isolated_api):
    api = isolated_api()

    assert api.choose_folder() == {"ok": False, "error": "Window is not ready yet."}


def test_choose_folder_saves_selected_directory(isolated_api, monkeypatch, tmp_path):
    api = isolated_api({"output_directory": str(tmp_path), "format_key": "audio"})
    alternate_folder = tmp_path / "alternate"
    alternate_folder.mkdir()
    window = FakeWindow(dialog_result=[str(alternate_folder)])
    api.attach_window(window)
    fake_webview = make_fake_webview(window)
    monkeypatch.setitem(sys.modules, "webview", fake_webview)

    result = api.choose_folder()

    assert result == {"ok": True, "path": str(alternate_folder)}
    assert window.dialog_calls == [("folder-dialog", str(tmp_path), {})]
    assert api._settings["output_directory"] == str(alternate_folder)
    assert api._settings["format_key"] == "audio"
    assert isolated_api.storage["saved"][-1]["output_directory"] == str(
        alternate_folder
    )


def test_choose_folder_handles_cancel_invalid_and_dialog_errors(
    isolated_api, monkeypatch, tmp_path
):
    api = isolated_api()
    window = FakeWindow(dialog_result=None)
    api.attach_window(window)
    monkeypatch.setitem(sys.modules, "webview", make_fake_webview(window))

    assert api.choose_folder() == {"ok": False, "cancelled": True}

    window.dialog_result = (str(tmp_path / "missing"),)
    assert api.choose_folder() == {
        "ok": False,
        "error": "That folder could not be used.",
    }

    window.dialog_result = [""]
    assert api.choose_folder() == {
        "ok": False,
        "error": "That folder could not be used.",
    }

    window.dialog_error = RuntimeError("dialog failed")
    assert api.choose_folder() == {"ok": False, "error": "dialog failed"}
    assert api._settings["output_directory"] == str(tmp_path)


def test_choose_folder_reports_persistence_failure(isolated_api, monkeypatch, tmp_path):
    api = isolated_api({"output_directory": str(tmp_path)})
    alternate_folder = tmp_path / "alternate"
    alternate_folder.mkdir()
    window = FakeWindow(dialog_result=[str(alternate_folder)])
    api.attach_window(window)
    monkeypatch.setitem(sys.modules, "webview", make_fake_webview(window))
    monkeypatch.setattr(
        webview_app, "persist_settings", lambda settings, path=None: False
    )

    assert api.choose_folder() == {
        "ok": False,
        "error": "Could not save settings to disk.",
    }
    assert api._settings["output_directory"] == str(tmp_path)


def test_choose_cookies_file_saves_valid_export(isolated_api, monkeypatch, tmp_path):
    api = isolated_api({"cookies_browser": "brave"})
    cookies_path = tmp_path / "cookies.txt"
    cookies_path.write_text(
        "# Netscape HTTP Cookie File\n.example.com\tTRUE\t/\tFALSE\t0\tsession\tvalue\n",
        encoding="utf-8",
    )
    window = FakeWindow(dialog_result=[str(cookies_path)])
    api.attach_window(window)
    monkeypatch.setitem(sys.modules, "webview", make_fake_webview(window))

    result = api.choose_cookies_file()

    assert result == {"ok": True, "path": str(cookies_path)}
    dialog_type, _directory, dialog_options = window.dialog_calls[0]
    assert dialog_type == "open-dialog"
    assert dialog_options["allow_multiple"] is False
    assert dialog_options["file_types"][0] == "Cookies text files (*.txt)"
    assert api._settings["cookies_file"] == str(cookies_path)
    assert api._settings["cookies_browser"] == "none"
    assert isolated_api.storage["saved"][-1]["cookies_file"] == str(cookies_path)


def test_choose_cookies_file_handles_cancel_invalid_and_dialog_errors(
    isolated_api, monkeypatch, tmp_path
):
    api = isolated_api()
    window = FakeWindow(dialog_result=None)
    api.attach_window(window)
    monkeypatch.setitem(sys.modules, "webview", make_fake_webview(window))

    assert api.choose_cookies_file() == {"ok": False, "cancelled": True}

    window.dialog_result = (str(tmp_path / "missing.txt"),)
    assert api.choose_cookies_file() == {
        "ok": False,
        "error": "That cookies file could not be used.",
    }

    bad_format = tmp_path / "cookies.json"
    bad_format.write_text("[]", encoding="utf-8")
    window.dialog_result = [str(bad_format)]
    result = api.choose_cookies_file()
    assert result["ok"] is False
    assert "Netscape" in result["error"]

    window.dialog_error = RuntimeError("dialog failed")
    assert api.choose_cookies_file() == {"ok": False, "error": "dialog failed"}


def test_choose_cookies_file_requires_window(isolated_api):
    api = isolated_api()

    assert api.choose_cookies_file() == {
        "ok": False,
        "error": "Window is not ready yet.",
    }


def test_choose_cookies_file_reports_persistence_failure(
    isolated_api, monkeypatch, tmp_path
):
    api = isolated_api({"cookies_browser": "brave"})
    cookies_path = tmp_path / "cookies.txt"
    cookies_path.write_text(
        "# Netscape HTTP Cookie File\n.example.com\tTRUE\t/\tFALSE\t0\tsession\tvalue\n",
        encoding="utf-8",
    )
    window = FakeWindow(dialog_result=[str(cookies_path)])
    api.attach_window(window)
    monkeypatch.setitem(sys.modules, "webview", make_fake_webview(window))
    monkeypatch.setattr(
        webview_app, "persist_settings", lambda settings, path=None: False
    )

    assert api.choose_cookies_file() == {
        "ok": False,
        "error": "Could not save settings to disk.",
    }
    assert api._settings["cookies_file"] == ""
    assert api._settings["cookies_browser"] == "brave"


def test_reset_settings_reports_persistence_failure(isolated_api, monkeypatch):
    api = isolated_api({"format_key": "audio"})
    monkeypatch.setattr(
        webview_app, "persist_settings", lambda settings, path=None: False
    )

    assert api.reset_settings() == {
        "ok": False,
        "error": "Could not save settings to disk.",
    }
    assert api._settings["format_key"] == "audio"


def test_open_folder_uses_windows_shell_startfile(isolated_api, monkeypatch, tmp_path):
    api = isolated_api({"output_directory": str(tmp_path)})
    opened = []
    monkeypatch.setattr(
        webview_app.os, "startfile", lambda path: opened.append(path), raising=False
    )

    assert api.open_folder() == {"ok": True}
    assert opened == [str(tmp_path)]

    def failing_startfile(path):
        """Simulate Explorer refusing to open the folder."""
        raise OSError("access denied")

    monkeypatch.setattr(webview_app.os, "startfile", failing_startfile)
    assert api.open_folder() == {"ok": False, "error": "access denied"}


def test_open_folder_reports_missing_folder_and_non_windows(
    isolated_api, monkeypatch, tmp_path
):
    api = isolated_api()
    api._settings["output_directory"] = str(tmp_path / "missing")
    assert api.open_folder() == {
        "ok": False,
        "error": "The output folder does not exist yet.",
    }

    api._settings["output_directory"] = str(tmp_path)
    if hasattr(webview_app.os, "startfile"):
        monkeypatch.delattr(webview_app.os, "startfile")
    assert api.open_folder() == {
        "ok": False,
        "error": "Opening folders is only supported on Windows.",
    }


def test_read_clipboard_returns_text_or_error(isolated_api, monkeypatch):
    api = isolated_api()
    monkeypatch.setattr(
        webview_app, "_read_clipboard_text", lambda: "https://example.com/video"
    )

    assert api.read_clipboard() == {
        "ok": True,
        "text": "https://example.com/video",
    }

    def failing_clipboard():
        """Simulate an unreadable clipboard."""
        raise OSError("clipboard busy")

    monkeypatch.setattr(webview_app, "_read_clipboard_text", failing_clipboard)
    assert api.read_clipboard() == {"ok": False, "error": "clipboard busy"}


def test_read_clipboard_text_is_empty_on_non_windows(monkeypatch):
    monkeypatch.setattr(webview_app, "os", SimpleNamespace(name="posix"))

    assert webview_app._read_clipboard_text() == ""


# ---------------------------------------------------------------------------
# Runner
# ---------------------------------------------------------------------------


def test_run_creates_window_and_starts_webview(isolated_api, monkeypatch):
    window = FakeWindow()
    fake_webview = make_fake_webview(window)
    monkeypatch.setitem(sys.modules, "webview", fake_webview)
    monkeypatch.delenv(webview_app.DEBUG_ENVIRONMENT_VARIABLE, raising=False)

    webview_app.run()

    created_args = fake_webview.created["args"]
    created_kwargs = fake_webview.created["kwargs"]
    assert created_args == (webview_app.WINDOW_TITLE,)
    assert created_kwargs["url"].startswith("file:///")
    assert created_kwargs["url"].endswith("/src/web/index.html")
    assert created_kwargs["width"] == webview_app.WINDOW_WIDTH
    assert created_kwargs["height"] == webview_app.WINDOW_HEIGHT
    assert created_kwargs["min_size"] == webview_app.MINIMUM_WINDOW_SIZE
    assert created_kwargs["background_color"] == webview_app.WINDOW_BACKGROUND_COLOR
    assert isinstance(created_kwargs["js_api"], WebApi)
    assert len(window.events.closing.handlers) == 1
    assert fake_webview.start_calls == [((), {"debug": False})]


def test_run_enables_debug_from_environment(isolated_api, monkeypatch):
    window = FakeWindow()
    fake_webview = make_fake_webview(window)
    monkeypatch.setitem(sys.modules, "webview", fake_webview)
    monkeypatch.setenv(webview_app.DEBUG_ENVIRONMENT_VARIABLE, "1")

    webview_app.run()

    assert fake_webview.start_calls == [((), {"debug": True})]


def test_run_fails_when_index_is_missing(isolated_api, monkeypatch, tmp_path):
    fake_webview = make_fake_webview(FakeWindow())
    monkeypatch.setitem(sys.modules, "webview", fake_webview)
    monkeypatch.setattr(
        webview_app, "index_file_path", lambda: str(tmp_path / "missing.html")
    )

    with pytest.raises(FileNotFoundError):
        webview_app.run()

    assert fake_webview.created == {}


def make_fake_user32(open_result=1, clipboard_handle=42):
    """Build a fake user32 DLL of plain functions with clipboard calls."""
    calls = []

    def open_clipboard(handle):
        """Record an OpenClipboard attempt and return its result."""
        calls.append(("OpenClipboard", handle))
        return open_result

    def close_clipboard():
        """Record a CloseClipboard call."""
        calls.append(("CloseClipboard",))
        return 1

    def get_clipboard_data(clipboard_format):
        """Record a GetClipboardData call and return its fake handle."""
        calls.append(("GetClipboardData", clipboard_format))
        return clipboard_handle

    return SimpleNamespace(
        calls=calls,
        OpenClipboard=open_clipboard,
        CloseClipboard=close_clipboard,
        GetClipboardData=get_clipboard_data,
    )


def make_fake_kernel32(pointer=1000):
    """Build a fake kernel32 DLL of plain functions with memory calls."""
    calls = []

    def global_lock(handle):
        """Record a GlobalLock call and return its fake pointer."""
        calls.append(("GlobalLock", handle))
        return pointer

    def global_unlock(handle):
        """Record a GlobalUnlock call."""
        calls.append(("GlobalUnlock", handle))
        return 1

    return SimpleNamespace(
        calls=calls,
        GlobalLock=global_lock,
        GlobalUnlock=global_unlock,
    )


def install_fake_windll(monkeypatch, user32, kernel32):
    """Patch ctypes.WinDLL to return the supplied fake clipboard DLLs."""
    import ctypes

    calls = []

    def fake_windll(name, use_last_error=False):
        """Return the fake DLL matching *name* and record the request."""
        calls.append((name, use_last_error))
        return user32 if name == "user32" else kernel32

    monkeypatch.setattr(ctypes, "WinDLL", fake_windll, raising=False)
    monkeypatch.setattr(webview_app.time, "sleep", lambda seconds: None)
    return calls


def test_read_clipboard_text_reads_and_releases_windows_clipboard(monkeypatch):
    import ctypes

    user32 = make_fake_user32()
    kernel32 = make_fake_kernel32()
    calls = install_fake_windll(monkeypatch, user32, kernel32)
    monkeypatch.setattr(ctypes, "wstring_at", lambda pointer: f"text@{pointer}")

    assert webview_app._read_clipboard_text() == "text@1000"
    assert calls == [("user32", True), ("kernel32", True)]
    assert user32.calls == [
        ("OpenClipboard", None),
        ("GetClipboardData", webview_app.CF_UNICODETEXT),
        ("CloseClipboard",),
    ]
    assert kernel32.calls == [("GlobalLock", 42), ("GlobalUnlock", 42)]
    assert user32.OpenClipboard.argtypes == [ctypes.c_void_p]
    assert kernel32.GlobalLock.restype is ctypes.c_void_p


def test_read_clipboard_text_returns_empty_when_clipboard_stays_locked(monkeypatch):
    user32 = make_fake_user32(open_result=0)
    kernel32 = make_fake_kernel32()
    install_fake_windll(monkeypatch, user32, kernel32)

    assert webview_app._read_clipboard_text() == ""
    assert len(user32.calls) == webview_app.CLIPBOARD_OPEN_ATTEMPTS
    assert all(call == ("OpenClipboard", None) for call in user32.calls)
    assert kernel32.calls == []


def test_read_clipboard_text_handles_missing_handles(monkeypatch):
    user32 = make_fake_user32(clipboard_handle=None)
    kernel32 = make_fake_kernel32()
    install_fake_windll(monkeypatch, user32, kernel32)

    assert webview_app._read_clipboard_text() == ""
    assert user32.calls[-1] == ("CloseClipboard",)
    assert kernel32.calls == []

    user32.GetClipboardData = lambda clipboard_format: 42
    kernel32.GlobalLock = lambda handle: None
    assert webview_app._read_clipboard_text() == ""
    assert user32.calls[-1] == ("CloseClipboard",)
