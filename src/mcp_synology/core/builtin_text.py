"""The built-in instruction files this package ships (`instructions/`)."""

from __future__ import annotations

from pathlib import Path


def load_instruction(name: str) -> str:
    """The text of one file in `instructions/`."""
    path = Path(__file__).parent.parent / "instructions" / name
    return path.read_text(encoding="utf-8").strip()
