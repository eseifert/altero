"""Finding the CSL style a request asks for.

Styles come from ``citeprocx-styles``, a packaged copy of the Citation Style
Language repository, so an instance with no network still renders in any of the
several thousand published styles. It also knows the names that the CSL project
has given up, which clients keep asking for.

Its version is the date of the copy, so a style can be newer here than on
zotero.org.
"""

import citeprocx_styles

from altero.errors import InvalidInputError, NotFoundError

#: Style names are file names in the style repository. Anything else is a
#: malformed request rather than a style that happens to be missing; upstream
#: draws the same line.
_VALID_NAME = "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_."

#: The style the API renders in when the client names none, as upstream.
DEFAULT_STYLE = "chicago-note-bibliography"

#: The locale rendered in when the client names none.
DEFAULT_LOCALE = "en-US"

#: The names Chicago's styles had up to the 17th edition. The CSL project took
#: them to the 18th, which names three of eight authors where the 17th names all.
#: zotero.org still renders the 17th under the old names, one of which is the
#: API's default, and the 18th under the new ones.
_EDITIONS = {
    "chicago-note-bibliography": "chicago-shortened-notes-bibliography-17th-edition",
    "chicago-note-bibliography-with-ibid": (
        "chicago-shortened-notes-bibliography-subsequent-ibid-17th-edition"
    ),
    "chicago-fullnote-bibliography": "chicago-notes-bibliography-17th-edition",
    "chicago-fullnote-bibliography-with-ibid": (
        "chicago-notes-bibliography-subsequent-ibid-17th-edition"
    ),
}


def style_name(name: str) -> str:
    """Return the name of the style that ``name`` is rendered in.

    That is another one for a name that was given up, and for a journal that
    uses the style of its publisher.

    Raises:
        InvalidInputError: The name could not be a style name at all.
        NotFoundError: No style of that name is published.
    """
    if not name or any(character not in _VALID_NAME for character in name):
        # A URL is a valid style to the reference implementation, whose citation
        # server fetches it. Fetching arbitrary URLs from here would make the
        # server a proxy for whoever holds an API key, so it is refused.
        raise InvalidInputError("Invalid style")

    try:
        found = citeprocx_styles.find(_EDITIONS.get(name, name))
    except KeyError:
        raise NotFoundError("Style not found") from None
    return found.parent or found.name
