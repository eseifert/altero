"""The documentation shows the logo and mark the browser interface uses."""

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


@pytest.mark.parametrize("drawing", ["logo", "favicon"])
@pytest.mark.parametrize("variant", ["light", "dark"])
def test_the_documentation_logo_is_the_interfaces(drawing: str, variant: str) -> None:
    name = f"{drawing}-{variant}.svg"
    docs = ROOT / "docs/assets/logo" / name
    assert docs.read_bytes() == (ROOT / "web/src/assets" / name).read_bytes()
