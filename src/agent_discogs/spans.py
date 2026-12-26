"""What marks text for styling, without saying how it looks: `style` paints it
for a terminal, and any other caller reads the text alone.

Leaf module: it imports nothing from the package."""

from __future__ import annotations

from typing import Literal, NamedTuple

Style = Literal["ref", "label", "error", "warning", "dim"]
# Text attributes, the only styling Discogs data gets: never a color, which
# stays reserved for framing. In the order they are painted.
Attr = Literal["bold", "italic", "underline", "strike"]
ATTRS: tuple[Attr, ...] = ("bold", "italic", "underline", "strike")


class Span(NamedTuple):
    """Framing for a view to paint: never a Discogs value."""

    text: str
    style: Style


class Styled(NamedTuple):
    """Discogs text under the attributes its markup asked for, in `ATTRS`
    order: never a color."""

    text: str
    attrs: tuple[Attr, ...]
