"""
Verify the frozen Mitch-yt-dlp EXE contains every required runtime asset.

Run after PyInstaller from the repository root:

    python verify_build.py [path\\to\\Mitch-yt-dlp.exe]

Exits non-zero when UI assets, FFmpeg, Deno, yt-dlp EJS scripts, or yt-dlp's
default-extra Python libraries are missing from the built executable.
"""

import sys
import tempfile
from pathlib import Path

from PyInstaller.archive.readers import CArchiveReader, ZlibArchiveReader

DEFAULT_EXE_PATH = Path("dist") / "Mitch-yt-dlp.exe"
REQUIRED_TOP_LEVEL_FILES = (
    "web/index.html",
    "web/styles.css",
    "web/app.js",
    "web/logo.png",
    "bin/ffmpeg.exe",
    "bin/ffprobe.exe",
    "deno/deno.exe",
)
REQUIRED_PYZ_MODULE_ROOTS = (
    "mutagen",
    "requests",
    "urllib3",
    "websockets",
    "brotli",
    "certifi",
    "Cryptodome",
    "yt_dlp_ejs",
)
EJS_SCRIPT_PREFIX = "yt_dlp_ejs/"
YOUTUBE_VENDOR_PREFIX = "yt_dlp/extractor/youtube/jsc/_builtin/vendor/"
JAVASCRIPT_SUFFIX = ".js"
PYZ_SUFFIX = ".pyz"


class BuildVerificationError(RuntimeError):
    """Raised when the frozen executable is missing a required asset."""


def _normalize_archive_name(name):
    """Return an archive member name with forward slashes."""
    return name.replace("\\", "/")


def _collect_pyz_modules(reader, archive_names):
    """Return module names found inside the executable's PYZ archive(s)."""
    modules = set()
    for archive_name in archive_names:
        data = reader.extract(archive_name)
        temporary_path = None
        try:
            with tempfile.NamedTemporaryFile(suffix=PYZ_SUFFIX, delete=False) as handle:
                handle.write(data)
                temporary_path = handle.name
            pyz_reader = ZlibArchiveReader(temporary_path)
            modules.update(pyz_reader.toc.keys())
        finally:
            if temporary_path:
                Path(temporary_path).unlink(missing_ok=True)
    return modules


def verify_frozen_build(exe_path=DEFAULT_EXE_PATH):
    """Raise :class:`BuildVerificationError` when *exe_path* is incomplete."""
    executable = Path(exe_path)
    if not executable.is_file():
        raise BuildVerificationError(f"Built executable not found: {executable}")

    reader = CArchiveReader(str(executable))
    top_level_entries = {
        _normalize_archive_name(name).lower(): name for name in reader.toc
    }
    missing_top_level = [
        required
        for required in REQUIRED_TOP_LEVEL_FILES
        if required.lower() not in top_level_entries
    ]
    if missing_top_level:
        raise BuildVerificationError(
            "Frozen EXE is missing required files: " + ", ".join(missing_top_level)
        )

    ejs_scripts = [
        name
        for name in top_level_entries
        if name.startswith(EJS_SCRIPT_PREFIX.lower())
        and name.endswith(JAVASCRIPT_SUFFIX)
    ]
    if not ejs_scripts:
        raise BuildVerificationError(
            "Frozen EXE is missing yt-dlp-ejs solver scripts; "
            "install yt-dlp[default] and rebuild."
        )

    vendor_scripts = [
        name
        for name in top_level_entries
        if name.startswith(YOUTUBE_VENDOR_PREFIX.lower())
        and name.endswith(JAVASCRIPT_SUFFIX)
    ]
    if not vendor_scripts:
        raise BuildVerificationError(
            "Frozen EXE is missing yt-dlp YouTube EJS vendor scripts."
        )

    pyz_names = [
        original_name
        for normalized_name, original_name in top_level_entries.items()
        if normalized_name.endswith(PYZ_SUFFIX)
    ]
    if not pyz_names:
        raise BuildVerificationError("Frozen EXE has no PYZ module archive.")

    modules = _collect_pyz_modules(reader, pyz_names)
    missing_modules = []
    for module_root in REQUIRED_PYZ_MODULE_ROOTS:
        if not any(
            module == module_root or module.startswith(f"{module_root}.")
            for module in modules
        ):
            missing_modules.append(module_root)
    if missing_modules:
        raise BuildVerificationError(
            "Frozen EXE is missing Python packages: " + ", ".join(missing_modules)
        )

    return {
        "top_level_files": len(REQUIRED_TOP_LEVEL_FILES),
        "ejs_scripts": len(ejs_scripts),
        "vendor_scripts": len(vendor_scripts),
        "pyz_modules": len(modules),
    }


def main():
    """Verify the executable at the command-line path or default location."""
    executable_path = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_EXE_PATH
    try:
        summary = verify_frozen_build(executable_path)
    except BuildVerificationError as error:
        print(f"Build verification failed: {error}")
        sys.exit(1)

    print(
        "Build verification passed: "
        f"{summary['top_level_files']} required files, "
        f"{summary['ejs_scripts']} EJS scripts, "
        f"{summary['vendor_scripts']} YouTube vendor scripts, "
        f"{summary['pyz_modules']} Python modules."
    )


if __name__ == "__main__":
    main()
