"""File Station's sections of the server instructions (#169)."""

from __future__ import annotations

from mcp_synology.core.builtin_text import load_instruction

READ = load_instruction("filestation.md")
# Only when the WRITE tools are registered (#318).
WRITE = load_instruction("filestation-write.md")


def section(*, writes: bool) -> str:
    return f"{READ}\n\n{WRITE}" if writes else READ
