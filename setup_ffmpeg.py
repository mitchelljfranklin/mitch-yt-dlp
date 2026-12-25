"""
Download FFmpeg Windows binaries for bundling with Mitch-yt-dlp.

FFmpeg is required for merging streams, audio conversion, video remuxing,
embedding thumbnails/metadata/subtitles, SponsorBlock cuts, and clip trimming.
This script fetches the latest essentials build from gyan.dev, verifies its
published SHA-256 checksum, and extracts ffmpeg.exe and ffprobe.exe into
``bin/`` through a staging directory.

Usage:
    python setup_ffmpeg.py

Exits with a non-zero status when the binaries cannot be fetched or verified,
so CI fails loudly instead of producing an EXE without trusted FFmpeg support.
"""

import hashlib
import os
import re
import shutil
import sys
import tempfile
import urllib.error
import urllib.request
import zipfile

FFMPEG_DOWNLOAD_URL = "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip"
FFMPEG_CHECKSUM_URL = f"{FFMPEG_DOWNLOAD_URL}.sha256"
DOWNLOAD_TIMEOUT_SECONDS = 120
REQUIRED_BINARIES = ("ffmpeg.exe", "ffprobe.exe")
TEMPORARY_ARCHIVE_NAME = "ffmpeg-download.zip"
CHECKSUM_PATTERN = re.compile(r"^([0-9a-fA-F]{64})(?:\s|$)")
HASH_CHUNK_SIZE = 1024 * 1024

SCRIPT_DIRECTORY = os.path.dirname(os.path.abspath(__file__))
OUTPUT_DIRECTORY = os.path.join(SCRIPT_DIRECTORY, "bin")


class FFmpegSetupError(RuntimeError):
    """Raised when the FFmpeg archive cannot be downloaded or extracted."""


def binaries_are_present(output_directory=None):
    """Return ``True`` when both required binaries exist and are non-empty."""
    resolved_directory = output_directory or OUTPUT_DIRECTORY
    for binary_name in REQUIRED_BINARIES:
        binary_path = os.path.join(resolved_directory, binary_name)
        try:
            if os.path.getsize(binary_path) <= 0:
                return False
        except OSError:
            return False
    return True


def remove_if_present(path):
    """Delete *path* when possible, ignoring missing or locked files."""
    try:
        os.remove(path)
    except OSError:
        pass


def download_text(url):
    """Download a small UTF-8 text resource from *url* with a timeout."""
    request = urllib.request.Request(url, headers={"User-Agent": "Mitch-yt-dlp"})
    try:
        with urllib.request.urlopen(
            request, timeout=DOWNLOAD_TIMEOUT_SECONDS
        ) as response:
            return response.read(4096).decode("utf-8", "replace")
    except (urllib.error.URLError, OSError, TimeoutError) as download_error:
        raise FFmpegSetupError(
            f"Failed to download FFmpeg checksum: {download_error}"
        ) from download_error


def download_archive(destination_path):
    """
    Download the FFmpeg release archive to *destination_path*.

    Uses an explicit timeout so an unresponsive mirror cannot hang CI.
    """
    request = urllib.request.Request(
        FFMPEG_DOWNLOAD_URL, headers={"User-Agent": "Mitch-yt-dlp"}
    )
    try:
        with urllib.request.urlopen(
            request, timeout=DOWNLOAD_TIMEOUT_SECONDS
        ) as response:
            with open(destination_path, "wb") as archive_file:
                shutil.copyfileobj(response, archive_file)
    except (urllib.error.URLError, OSError, TimeoutError) as download_error:
        raise FFmpegSetupError(
            f"Failed to download FFmpeg: {download_error}"
        ) from download_error


def download_checksum():
    """Return the lowercase SHA-256 checksum published for the FFmpeg archive."""
    checksum_text = download_text(FFMPEG_CHECKSUM_URL).strip()
    match = CHECKSUM_PATTERN.match(checksum_text)
    if match is None:
        raise FFmpegSetupError(
            "FFmpeg checksum response was not a valid SHA-256 digest."
        )
    return match.group(1).lower()


def verify_archive_checksum(archive_path, expected_checksum):
    """Raise :class:`FFmpegSetupError` when *archive_path* does not match."""
    hasher = hashlib.sha256()
    try:
        with open(archive_path, "rb") as archive_file:
            for block in iter(lambda: archive_file.read(HASH_CHUNK_SIZE), b""):
                hasher.update(block)
    except OSError as read_error:
        raise FFmpegSetupError(
            f"Failed to read FFmpeg archive for verification: {read_error}"
        ) from read_error

    actual_checksum = hasher.hexdigest()
    if actual_checksum.lower() != str(expected_checksum or "").strip().lower():
        raise FFmpegSetupError(
            "FFmpeg archive checksum mismatch: "
            f"expected {expected_checksum}, got {actual_checksum}"
        )


def extract_binaries(archive_path, output_directory):
    """
    Extract ``ffmpeg.exe`` and ``ffprobe.exe`` from the downloaded archive.

    Binaries are extracted into a staging directory and moved into place only
    after both are present and non-empty, so a failed extraction never leaves
    partial files in ``bin/``.  Raises :class:`FFmpegSetupError` when either
    binary is missing or empty.
    """
    os.makedirs(output_directory, exist_ok=True)
    staging_directory = tempfile.mkdtemp(prefix="ffmpeg-extract-", dir=output_directory)
    extracted_names = []

    try:
        try:
            with zipfile.ZipFile(archive_path, "r") as archive:
                for entry_name in archive.namelist():
                    file_name = os.path.basename(entry_name)
                    if file_name not in REQUIRED_BINARIES:
                        continue

                    destination_path = os.path.join(staging_directory, file_name)
                    with (
                        archive.open(entry_name) as source,
                        open(destination_path, "wb") as destination,
                    ):
                        shutil.copyfileobj(source, destination)
                    if file_name not in extracted_names:
                        extracted_names.append(file_name)
        except (zipfile.BadZipFile, OSError) as extraction_error:
            raise FFmpegSetupError(
                f"Failed to extract FFmpeg: {extraction_error}"
            ) from extraction_error

        missing_names = [
            binary_name
            for binary_name in REQUIRED_BINARIES
            if binary_name not in extracted_names
        ]
        if missing_names or not binaries_are_present(staging_directory):
            missing_summary = ", ".join(missing_names) or "empty files"
            raise FFmpegSetupError(
                f"Archive did not contain usable FFmpeg binaries: {missing_summary}"
            )

        for binary_name in REQUIRED_BINARIES:
            os.replace(
                os.path.join(staging_directory, binary_name),
                os.path.join(output_directory, binary_name),
            )
    finally:
        shutil.rmtree(staging_directory, ignore_errors=True)

    return extracted_names


def setup_ffmpeg():
    """
    Download, verify, and extract the FFmpeg binaries into ``bin/``.

    Returns ``True`` on success and ``False`` when the download, checksum
    verification, or extraction failed.  Safe to run repeatedly: existing
    binaries are kept.
    """
    os.makedirs(OUTPUT_DIRECTORY, exist_ok=True)

    temporary_zip_path = os.path.join(OUTPUT_DIRECTORY, TEMPORARY_ARCHIVE_NAME)
    remove_if_present(temporary_zip_path)

    if binaries_are_present():
        print("FFmpeg binaries already present in bin/")
        return True

    print(f"Downloading FFmpeg from {FFMPEG_DOWNLOAD_URL} ...")
    try:
        download_archive(temporary_zip_path)
        expected_checksum = download_checksum()
        print("Verifying FFmpeg archive checksum ...")
        verify_archive_checksum(temporary_zip_path, expected_checksum)
        print("Extracting ffmpeg.exe and ffprobe.exe ...")
        for extracted_name in extract_binaries(temporary_zip_path, OUTPUT_DIRECTORY):
            print(f"  Extracted {extracted_name}")
    except FFmpegSetupError as setup_error:
        print(setup_error)
        print(
            "Please download ffmpeg.exe and ffprobe.exe manually "
            "and place them in the bin/ directory."
        )
        return False
    finally:
        remove_if_present(temporary_zip_path)

    print("FFmpeg setup complete.")
    print(f"Binaries placed in {OUTPUT_DIRECTORY}")
    return True


def main():
    """Run the setup and exit non-zero when it fails."""
    if not setup_ffmpeg():
        sys.exit(1)


if __name__ == "__main__":
    main()
