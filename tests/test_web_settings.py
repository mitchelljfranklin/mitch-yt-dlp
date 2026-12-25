import json
import os

import pytest

import web_settings
from web_settings import (
    DEFAULT_SETTINGS,
    MAX_PARALLEL_FRAGMENTS,
    MIN_PARALLEL_FRAGMENTS,
    archive_file_path,
    default_output_directory,
    load_settings,
    normalize_settings,
    save_settings,
)


def test_missing_file_returns_defaults(tmp_path):
    assert load_settings(tmp_path / "absent.json") == DEFAULT_SETTINGS


def test_roundtrip_preserves_every_setting(tmp_path):
    settings_path = tmp_path / "nested" / "webview-settings.json"
    settings = {
        "output_directory": r"C:\Users\home\Downloads",
        "format_key": "audio",
        "container": "mkv",
        "audio_codec": "opus",
        "playlist_scope": "items",
        "playlist_items": "1-5, 8, 12",
        "subtitles": True,
        "subtitle_auto": False,
        "subtitle_embed": False,
        "embed_thumbnail": False,
        "embed_metadata": False,
        "sponsorblock": True,
        "skip_downloaded": True,
        "cookies_browser": "none",
        "cookies_file": r"C:\Users\home\cookies.txt",
        "speed_limit": "5 MB/s",
        "parallel_fragments": 8,
        "clip_range": "00:30-12:00",
        "filename_template": "%(title)s.%(ext)s",
    }

    assert save_settings(settings, settings_path) is True
    assert load_settings(settings_path) == settings


def test_invalid_json_returns_defaults(tmp_path):
    settings_path = tmp_path / "webview-settings.json"
    settings_path.write_text("{not json", encoding="utf-8")

    assert load_settings(settings_path) == DEFAULT_SETTINGS


@pytest.mark.parametrize("payload", ["[]", '"text"', "42", "null"])
def test_non_dict_payload_returns_defaults(tmp_path, payload):
    settings_path = tmp_path / "webview-settings.json"
    settings_path.write_text(payload, encoding="utf-8")

    assert load_settings(settings_path) == DEFAULT_SETTINGS


def test_unknown_keys_and_wrong_types_are_ignored():
    settings = normalize_settings(
        {
            "unknown_key": "ignored",
            "format_key": 1080,
            "container": 42,
            "subtitles": "yes",
            "parallel_fragments": True,
            "playlist_items": 42,
            "cookies_file": 42,
        }
    )

    assert "unknown_key" not in settings
    assert settings["format_key"] == DEFAULT_SETTINGS["format_key"]
    assert settings["container"] == DEFAULT_SETTINGS["container"]
    assert settings["subtitles"] is DEFAULT_SETTINGS["subtitles"]
    assert settings["parallel_fragments"] == DEFAULT_SETTINGS["parallel_fragments"]
    assert settings["playlist_items"] == ""
    assert settings["cookies_file"] == ""


@pytest.mark.parametrize(
    "key, value",
    [
        ("format_key", "4k"),
        ("container", "avi"),
        ("audio_codec", "flac"),
        ("playlist_scope", "first"),
        ("cookies_browser", "safari"),
    ],
)
def test_values_outside_allowed_sets_are_ignored(key, value):
    settings = normalize_settings({key: value})

    assert settings[key] == DEFAULT_SETTINGS[key]


@pytest.mark.parametrize(
    "browser", ["edge", "chrome", "brave", "firefox", "chromium", "opera", "vivaldi"]
)
def test_supported_cookie_browsers_survive(browser):
    assert (
        normalize_settings({"cookies_browser": browser})["cookies_browser"] == browser
    )


def test_cookies_file_takes_exclusivity_over_browser():
    settings = normalize_settings(
        {"cookies_browser": "brave", "cookies_file": r"C:\cookies.txt"}
    )

    assert settings["cookies_file"] == r"C:\cookies.txt"
    assert settings["cookies_browser"] == "none"

    browser_only = normalize_settings({"cookies_browser": "brave", "cookies_file": ""})
    assert browser_only["cookies_browser"] == "brave"


@pytest.mark.parametrize(
    "value",
    [MIN_PARALLEL_FRAGMENTS - 1, MAX_PARALLEL_FRAGMENTS + 1, 0, 99],
)
def test_parallel_fragments_outside_range_are_ignored(value):
    settings = normalize_settings({"parallel_fragments": value})

    assert settings["parallel_fragments"] == DEFAULT_SETTINGS["parallel_fragments"]


def test_parallel_fragments_inside_range_survive():
    settings = normalize_settings({"parallel_fragments": MIN_PARALLEL_FRAGMENTS})

    assert settings["parallel_fragments"] == MIN_PARALLEL_FRAGMENTS
    assert (
        normalize_settings({"parallel_fragments": MAX_PARALLEL_FRAGMENTS})[
            "parallel_fragments"
        ]
        == MAX_PARALLEL_FRAGMENTS
    )


def test_load_settings_from_directory_returns_defaults(tmp_path):
    assert load_settings(tmp_path) == DEFAULT_SETTINGS


def test_application_directory_falls_back_without_appdata(tmp_path, monkeypatch):
    monkeypatch.delenv("APPDATA", raising=False)
    monkeypatch.setattr(os.path, "expanduser", lambda path: str(tmp_path))

    assert web_settings.application_directory() == os.path.join(
        str(tmp_path), ".config", web_settings.APPLICATION_DIRECTORY_NAME
    )


def test_paths_use_appdata_directory(tmp_path, monkeypatch):
    monkeypatch.setenv("APPDATA", str(tmp_path))

    assert web_settings.application_directory() == os.path.join(
        str(tmp_path), web_settings.APPLICATION_DIRECTORY_NAME
    )
    assert web_settings.settings_file_path() == os.path.join(
        str(tmp_path), web_settings.APPLICATION_DIRECTORY_NAME, "webview-settings.json"
    )
    archive_path = archive_file_path()
    assert archive_path == os.path.join(
        str(tmp_path), web_settings.APPLICATION_DIRECTORY_NAME, "archive.txt"
    )
    assert os.path.isdir(os.path.dirname(archive_path))


def test_default_output_directory_is_a_directory(tmp_path, monkeypatch):
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    downloads = tmp_path / "Downloads"
    downloads.mkdir()

    assert default_output_directory() == str(downloads)

    downloads.rmdir()
    assert default_output_directory() == str(tmp_path)


def test_save_settings_reports_write_failure(tmp_path):
    destination = tmp_path / "settings-dir"
    destination.mkdir()

    assert save_settings(DEFAULT_SETTINGS, destination) is False
    assert sorted(entry.name for entry in tmp_path.iterdir()) == ["settings-dir"]


def test_save_settings_supports_relative_destination(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)

    assert save_settings(DEFAULT_SETTINGS, "settings.json") is True
    assert sorted(entry.name for entry in tmp_path.iterdir()) == ["settings.json"]
    assert load_settings(tmp_path / "settings.json") == DEFAULT_SETTINGS


def test_saved_file_is_normalized(tmp_path):
    settings_path = tmp_path / "webview-settings.json"
    save_settings(
        {
            "format_key": "invalid",
            "parallel_fragments": True,
            "playlist_items": "1, 2",
        },
        settings_path,
    )

    stored = json.loads(settings_path.read_text(encoding="utf-8"))

    assert stored["format_key"] == DEFAULT_SETTINGS["format_key"]
    assert stored["parallel_fragments"] == DEFAULT_SETTINGS["parallel_fragments"]
    assert stored["playlist_items"] == "1, 2"
