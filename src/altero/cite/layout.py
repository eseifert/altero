"""The markup around a bibliography's entries.

A citation processor renders the entries and leaves how they are set apart to
the application. Upstream writes that into the HTML as inline styles, read from
the CSL style's own options, as the desktop client's
``makeFormattedBibliography`` does. This module writes the same.
"""

import html
import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Self
from xml.etree import ElementTree

#: Smallest line height the reference implementation will emit, whatever the
#: style asks for.
_MIN_LINE_SPACING = 1.35

#: What a style that asks for a hanging indent gets. CSL 1.0.1 states it as a
#: flag; two is the width the client turns that flag into.
_HANGING_INDENT = "padding-left: 2em; text-indent:-2em;"

#: A paragraph a style indents within an entry, such as an annotation.
_INDENTED = "margin: .5em 0 0 2em; padding: 0 0 .2em .5em; border-left: 5px solid #ccc;"

#: Space between an entry's label and its text.
_LABEL_PADDING_EM = 0.5

#: Longest text still set as a label in a column of its own, such as
#: ``[RoNo78a]``. Four of the published styles put the authors or the whole
#: entry there, which would push the column out of sight.
_LONGEST_LABEL = 12

#: What a style sets to the left of an entry, usually its number.
_LABEL = re.compile(r'<div class="csl-left-margin">(.*?)</div>', re.DOTALL)
_TAG = re.compile(r"<[^>]*>")


def _width(label: str) -> int:
    """Return how many characters of a rendered label are seen."""
    return len(html.unescape(_TAG.sub("", label)))


@dataclass(frozen=True, slots=True)
class Layout:
    """How a style wants its bibliography laid out."""

    line_spacing: float = _MIN_LINE_SPACING
    entry_spacing: int = 1
    hanging_indent: bool = False
    #: Whether the labels form a column (``second-field-align``). Its two
    #: values, ``flush`` and ``margin``, are the same in HTML.
    align_labels: bool = False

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
            align_labels=bool(element.get("second-field-align")),
        )

    def wrap(self, entries: Sequence[str]) -> str:
        """Return rendered entries as one bibliography."""
        widths = [_width(label) for entry in entries for label in _LABEL.findall(entry)]
        parts = {"csl-indent": _INDENTED}
        body_style = f"line-height: {self.line_spacing:g}; "
        entry_style = ""
        if widths:
            parts |= self._columns(max(widths))
            entry_style = "clear: left; "
        elif self.hanging_indent:
            body_style += _HANGING_INDENT

        lines = [f'<div class="csl-bib-body" style="{body_style}">']
        for position, entry in enumerate(entries, start=1):
            for name, style in parts.items():
                entry = entry.replace(
                    f'<div class="{name}">', f'<div class="{name}" style="{style}">'
                )
            spaced = self.entry_spacing and position < len(entries)
            style = entry_style + (f"margin-bottom: {self.entry_spacing}em;" if spaced else "")
            attribute = f' style="{style}"' if style else ""
            lines.append(f'  <div class="csl-entry"{attribute}>{entry}</div>')
        lines.append("</div>")
        return "\n".join(lines)

    def _columns(self, longest: int) -> dict[str, str]:
        """Return the styles of a label and of the text beside it."""
        label = f"float: left; padding-right: {_LABEL_PADDING_EM}em; "
        margin = "0"
        if self.align_labels and longest <= _LONGEST_LABEL:
            # Upstream takes two characters off, as one is usually a period.
            width = max(1, longest - 2)
            label += f"text-align: right; width: {width}em;"
            margin = f"{width + _LABEL_PADDING_EM}"
        text = f"margin: 0 .4em 0 {margin}em;"
        if self.hanging_indent:
            text += _HANGING_INDENT
        return {"csl-left-margin": label, "csl-right-inline": text}
