"""The documentation shows the logo and mark the browser interface uses."""

import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


@pytest.mark.parametrize("drawing", ["logo", "favicon"])
@pytest.mark.parametrize("variant", ["light", "dark"])
def test_the_documentation_logo_is_the_interfaces(drawing: str, variant: str) -> None:
    name = f"{drawing}-{variant}.svg"
    docs = ROOT / "docs/assets/logo" / name
    assert docs.read_bytes() == (ROOT / "web/src/assets" / name).read_bytes()


def test_hiding_the_site_name_keeps_the_version_switcher() -> None:
    """The theme appends the version switcher to the first header topic.

    Hiding that topic to let the logo name the site hid the switcher with it;
    only the site name inside it may go.
    """
    css = (ROOT / "docs/stylesheets/logo.css").read_text()
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    for selectors, body in re.findall(r"([^{}]+)\{([^{}]*)\}", css):
        if re.search(r"display:\s*none|visibility:\s*hidden", body):
            for selector in selectors.split(","):
                assert not re.search(
                    r"\.md-header__topic(:[\w-]+(\([^)]*\))?)*$", selector.strip()
                ), f"{selector.strip()} hides the header topic holding the version switcher"
