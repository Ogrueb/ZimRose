import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

import pytest

from zimrose.testing import SynthSpec, build_synthetic_zim


@pytest.fixture(scope="session")
def synth_zim(tmp_path_factory):
    """A clean synthetic ZIM, built once per test run."""
    return build_synthetic_zim(tmp_path_factory.mktemp("zim") / "synthetic.zim")


@pytest.fixture(scope="session")
def faulty_zim(tmp_path_factory):
    """A synthetic ZIM with every known fault switched on."""
    return build_synthetic_zim(
        tmp_path_factory.mktemp("zim") / "faulty.zim",
        SynthSpec(faults=("broken-link", "local-host")),
    )


@pytest.fixture
def mockwiki():
    from mockwiki import MockWiki

    w = MockWiki()
    yield w
    w.close()


UA = "ZimRoseTests/1.0 (tests@example.org)"
