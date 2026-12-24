"""The markup around a bibliography's entries.

A citation processor renders the entries and leaves how they are set apart to
the application. Upstream writes that into the HTML as inline styles, read from
the CSL style's own options, as the desktop client's
``makeFormattedBibliography`` does. This module writes the same.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Self
from xml.etree import ElementTree

#: Smallest line height the reference implementation will emit, whatever the
#: style asks for.
_MIN_LINE_SPACING = 1.35

#: Indent applied to a style that asks for a hanging indent. CSL 1.0.1 states it
#: as a flag; this is the width the client turns that flag into.
_HANGING_INDENT_EM = 2


@dataclass(frozen=True, slots=True)
class Layout:
    """How a style wants its bibliography laid out."""

    line_spacing: float = _MIN_LINE_SPACING
    entry_spacing: int = 1
    hanging_indent: bool = False

    @classmethod
    def read(cls, path: str) -> Self:
        """Read the options of the CSL style at ``path``."""
        element = ElementTree.parse(path).find("{*}bibliography")
        if element is None:
            return cls()

        def number(name: str) -> float:
            try:
                return float(element.get(name, 1))
            except ValueError:
                return 1

        return cls(
            line_spacing=max(number("line-spacing"), _MIN_LINE_SPACING),
            entry_spacing=int(number("entry-spacing")),
            hanging_indent=element.get("hanging-indent") == "true",
        )

    def wrap(self, entries: Sequence[str]) -> str:
        """Return rendered entries as one bibliography."""
        body_style = f"line-height: {self.line_spacing:g}; "
        if self.hanging_indent:
            body_style += (
                f"padding-left: {_HANGING_INDENT_EM}em; text-indent:-{_HANGING_INDENT_EM}em;"
            )

        lines = [f'<div class="csl-bib-body" style="{body_style}">']
        for position, entry in enumerate(entries, start=1):
            spacing = (
                f' style="margin-bottom: {self.entry_spacing}em;"'
                if self.entry_spacing and position < len(entries)
                else ""
            )
            lines.append(f'  <div class="csl-entry"{spacing}>{entry}</div>')
        lines.append("</div>")
        return "\n".join(lines)
