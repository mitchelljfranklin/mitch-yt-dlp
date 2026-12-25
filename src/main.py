"""
Mitch-yt-dlp - a modern Windows GUI for yt-dlp.

Entry point. Launches the pywebview desktop window from the repository's
``src`` directory (or the PyInstaller bundle when frozen).
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from webview_app import run


def main():
    """Launch the pywebview application window."""
    run()


if __name__ == "__main__":
    main()
