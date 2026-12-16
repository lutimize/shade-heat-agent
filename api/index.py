"""Vercel entry point: the same request handler as `python -m shade.server`."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from shade.server import Handler  # noqa: E402


class handler(Handler):  # Vercel's Python runtime looks for a top-level `handler`
    pass
