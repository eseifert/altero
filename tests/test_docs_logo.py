"""The documentation shows the mark the browser interface uses as its tab icon."""

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


@pytest.mark.parametrize("variant", ["light", "dark"])
def test_the_documentation_logo_is_the_interface_favicon(variant: str) -> None:
    name = f"favicon-{variant}.svg"
    docs = ROOT / "docs/assets/logo" / name
    assert docs.read_bytes() == (ROOT / "web/src/assets" / name).read_bytes()
