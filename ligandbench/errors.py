"""What can go wrong, by whose problem it is.

The command line turns each into its own exit code (cli.py), so a program
driving ligandbench -- ProteinViewer's server does -- can tell a file that
cannot be used from an installation that cannot run.
"""

from __future__ import annotations

__all__ = ["LigandbenchError", "BadInput", "ToolUnavailable", "Internal"]


class LigandbenchError(Exception):
    """Base for every error whose message is meant for the user."""


class BadInput(LigandbenchError, ValueError):
    """The file or the choices made about it cannot be used: a ragged CSV, a
    column that holds no molecules, a target with a single class.
    """


class ToolUnavailable(LigandbenchError):
    """RDKit is not importable here."""


class Internal(LigandbenchError):
    """An invariant of ligandbench's own failed on input that was fine: not the caller's
    problem, so not a bad request (exit 4, which the server reports as a tool failure).
    """
