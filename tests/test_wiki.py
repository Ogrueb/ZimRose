import pytest

from conftest import UA
from zimrose import __version__
from zimrose.wiki import WikiClient, check_user_agent, file_name_candidates
from zimrose.zimio import ZimRoseError


@pytest.mark.parametrize("ua", ["", None, "MyArchive/1.0", "python-urllib"])
def test_user_agent_needs_contact(ua):
    with pytest.raises(ZimRoseError):
        check_user_agent(ua)


def test_user_agent_gets_tool_name():
    assert check_user_agent("A/1 (a@b.org)") == f"A/1 (a@b.org) zimrose/{__version__}"
    assert "zimrose/" in check_user_agent("A/1 (https://example.org/me)")


@pytest.mark.parametrize("path,first,also", [
    ("_assets_/h/Rose.jpg", "Rose.jpg", None),
    ("_assets_/h/Home%2C_Town.JPG", "Home,_Town.JPG", "Home%2C_Town.JPG"),
    ("_assets_/h/Map.svg.png", "Map.svg.png", "Map.svg"),
    ("_assets_/thumb/220px-Rose.jpg", "220px-Rose.jpg", "Rose.jpg"),
    ("_assets_/h/120px-Plan.svg.png", "120px-Plan.svg.png", "Plan.svg"),
])
def test_file_name_candidates(path, first, also):
    c = file_name_candidates(path)
    assert c[0] == first
    if also:
        assert also in c


def test_backoff_and_user_agent(mockwiki):
    mockwiki.fail_first = 2
    slept = []
    c = WikiClient(mockwiki.api, UA, delay=0, sleep=slept.append)
    info = c.imageinfo(["Rose.jpg", "Missing.png", "Rose_diagram.png"])
    assert set(info) == {"Rose.jpg", "Rose_diagram.png"}
    assert info["Rose.jpg"]["width"] == 1200
    assert len(mockwiki.requests) == 3
    assert all(ua.startswith("ZimRoseTests/1.0") for _, ua in mockwiki.requests)
    assert len([s for s in slept if s > 0]) >= 2


def test_gives_up(mockwiki):
    mockwiki.fail_first = 100
    c = WikiClient(mockwiki.api, UA, delay=0, retries=2, sleep=lambda s: None)
    with pytest.raises(ZimRoseError, match="giving up"):
        c.imageinfo(["Rose.jpg"])


def test_client_error_is_not_retried(mockwiki):
    c = WikiClient(mockwiki.api, UA, delay=0, sleep=lambda s: None)
    with pytest.raises(ZimRoseError, match="HTTP 404"):
        c.get(mockwiki.url + "/nothing")
    assert len(mockwiki.requests) == 1


def test_download_resumes(mockwiki, tmp_path):
    c = WikiClient(mockwiki.api, UA, delay=0, sleep=lambda s: None)
    url = mockwiki.url + "/images/Rose.jpg"
    dest = c.download(url, tmp_path / "r")
    n = len(mockwiki.requests)
    c.download(url, dest, expect_size=dest.stat().st_size)
    assert len(mockwiki.requests) == n
