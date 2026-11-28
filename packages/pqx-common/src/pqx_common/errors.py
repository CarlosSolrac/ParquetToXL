"""The base exception for expected refusals raised by the project."""

from __future__ import annotations

__all__ = ["PqxError"]


class PqxError(Exception):
    """Base class for expected project-level refusals."""
