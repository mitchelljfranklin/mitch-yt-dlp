"""
Entry point for the pywebview prototype.

Run from the repository root (so bundled FFmpeg under ``bin/`` is found)::

    python src/web_main.py

The shipped Tk application still starts through ``src/main.py``.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from webview_app import run


def main():
    """Launch the pywebview prototype window."""
    run()


if __name__ == "__main__":
    main()
