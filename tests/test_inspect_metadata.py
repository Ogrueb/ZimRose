import io
import json
import shutil

import pytest
from PIL import Image, ImageDraw

from zimrose.brace.metadata import brace_metadata
from zimrose.cli import main
from zimrose.inspect import metadata as M
from zimrose.testing import SynthSpec, build_synthetic_zim
from zimrose.zimio import ZimRoseError

RULES = """\
required: [Title, Name, Description, Language, Date, Creator, Publisher, Source]
Name:         {pattern: '^[a-z0-9]+_[a-z]{2}$'}
Description:  {max: 80, forbid: [offline]}
Publisher:    {equals: openZIM}
Flavour:      {empty: true}
Source:       {pattern: '^https://'}
any_key:      {forbid: [devbox]}
Tags:         {match_content: true}
illustration: {reject_placeholder: true}
filename:     '{Title}_en_{date}.zim'
"""


def _png(im) -> bytes:
    b = io.BytesIO()
    im.save(b, "PNG")
    return b.getvalue()


@pytest.fixture
def rules(tmp_path):
    p = tmp_path / "rules.yaml"
    p.write_text(RULES)
    return p


@pytest.fixture(scope="module")
def named_zim(tmp_path_factory):
    """The synthetic ZIM under a file name that fits the template."""
    src = build_synthetic_zim(tmp_path_factory.mktemp("zim") / "s.zim")
    out = src.with_name("Synthetic_Wiki_en_2026-12.zim")
    shutil.copy(src, out)
    return out


def _findings(zim, rules_path):
    return [(f.key, f.check) for f in M.check_all(zim, [str(rules_path)])]


def test_openzim_default_passes(synth_zim, capsys):
    assert main(["inspect", "metadata", str(synth_zim)]) == 0
    assert "PASS" in capsys.readouterr().out


def test_template_rules_pass(named_zim, rules, capsys):
    assert main(["inspect", "metadata", str(named_zim), "--rules", str(rules),
                 "--rules", "openzim"]) == 0
    assert "PASS" in capsys.readouterr().out


def test_template_rules_find_each_breach(tmp_path, rules, capsys):
    spec = SynthSpec(name="Synthetic En", extra_metadata={
        "Description": "An offline copy of a wiki about roses",
        "Publisher": "someone",
        "Flavour": "maxi",
        "Source": "http://wiki.example.org/",
        "LongDescription": "Built on devbox",
        "Tags": "_pictures:no;_videos:yes",
    })
    zim = build_synthetic_zim(tmp_path / "wrong_name.zim", spec)
    got = set(_findings(zim, rules))
    assert got == {
        ("Name", "pattern"), ("Description", "forbid"), ("Publisher", "equals"),
        ("Flavour", "empty"), ("Source", "pattern"), ("LongDescription", "forbid"),
        ("Tags", "match_content"), ("filename", "filename"),
    }
    # pictures say no but there are three; videos say yes but there are none
    tags = [f.message for f in M.check_all(zim, [str(rules)]) if f.key == "Tags"]
    assert len(tags) == 2 and any("_pictures:no" in t for t in tags)
    assert main(["inspect", "metadata", str(zim), "--rules", str(rules), "--json"]) == 1
    d = json.loads(capsys.readouterr().out)
    assert not d["ok"] and len(d["findings"]) == 9


def test_required_and_openzim_limits(tmp_path):
    spec = SynthSpec(title="A title that runs well past thirty characters", extra_metadata={
        "Description": "x" * 81, "Date": "2026-12", "Language": "en",
        "LongDescription": "x" * 81,
    })
    zim = build_synthetic_zim(tmp_path / "t.zim", spec)
    f = {(x.key, x.check): x.level for x in M.check_all(zim, ["openzim"])}
    assert f == {("Title", "max"): "warn", ("Description", "max"): "error",
                 ("Date", "pattern"): "error", ("Language", "pattern"): "error",
                 ("LongDescription", "differs_from"): "error"}
    r = tmp_path / "r.yaml"
    r.write_text("required: [Source, License, illustration]\n")
    assert set(_findings(zim, r)) == {("License", "required")}


def test_text_length_ignores_combining_marks():
    assert M.text_length("e\u0301te\u0301") == 3
    assert M.text_length("x\u0301") == 1
    assert M.text_length("abc") == 3


def test_filename_template():
    meta = {"Title": "Synthetic Wiki", "Date": "2026-12-04"}
    rx, missing = M.filename_regex("{Title}_en_{date}.zim", meta)
    assert not missing
    for ok in ("Synthetic_Wiki_en_2026-12.zim", "Synthetic Wiki_en_2026-12-04.zim",
               "SyntheticWiki_en_2026-12.zim", "Synthetic-Wiki_en_2026-12-04.zim"):
        assert rx.match(ok), ok
    for bad in ("synthetic_wiki_en_2026-12.zim", "Synthetic_Wiki_all_en_2026-12.zim",
                "Synthetic_Wiki_en_2026-11.zim", "Synthetic_Wiki_en_2026.zim"):
        assert not rx.match(bad), bad
    assert M.filename_regex("{Nope}_{date}.zim", meta)[1] == ["Nope"]


def test_placeholder_illustrations():
    assert M.placeholder_reason(_png(Image.new("RGBA", (48, 48), (0, 0, 0, 0)))) == \
        "fully transparent"
    assert M.placeholder_reason(_png(Image.new("RGB", (48, 48), (12, 80, 200)))) == \
        "a single colour"
    ring = Image.new("RGBA", (48, 48), (0, 0, 0, 0))
    d = ImageDraw.Draw(ring)
    d.ellipse((2, 2, 46, 46), fill=(230, 120, 40, 255))
    d.ellipse((14, 14, 34, 34), fill=(255, 255, 255, 255))
    assert M.placeholder_reason(_png(ring)) is None


def test_placeholder_fingerprint_match(monkeypatch):
    """A logo whose fingerprint is listed is caught, also when padded or rescaled."""
    logo = Image.new("RGBA", (135, 135), (0, 0, 0, 0))
    d = ImageDraw.Draw(logo)
    for i in range(8):
        d.pieslice((5, 5, 130, 130), i * 45, i * 45 + 30, fill=(200, 40 + i * 20, 90, 255))
    d.text((40, 60), "Logo", fill=(0, 0, 0, 255))
    monkeypatch.setattr(M, "PLACEHOLDER_HASHES", {"test logo": M._dhash(logo)})
    small = Image.new("RGBA", (48, 48), (0, 0, 0, 0))
    small.paste(logo.resize((40, 40)), (4, 4))
    assert M.placeholder_reason(_png(small)) == "test logo"
    assert M.placeholder_reason(_png(logo.resize((48, 48)))) == "test logo"


def test_illustration_rules_on_zim(synth_zim, tmp_path):
    r = tmp_path / "r.yaml"
    r.write_text("illustration: {reject_placeholder: true, valid: true}\n")
    assert _findings(synth_zim, r) == []
    blank = tmp_path / "blank.zim"
    brace_metadata(synth_zim, blank,
                   illustration=_png(Image.new("RGBA", (48, 48), (255, 255, 255, 0))))
    f = M.check_all(blank, [str(r)])
    assert [(x.key, x.check) for x in f] == [("illustration", "reject_placeholder")]
    assert "transparent" in f[0].message


def test_match_content_options(synth_zim, tmp_path):
    # the synthetic ZIM has pictures and no videos, and its tags say so
    r = tmp_path / "r.yaml"
    r.write_text("Tags: {match_content: true}\n")
    assert _findings(synth_zim, r) == []
    r.write_text("Tags: {match_content: {min_pictures: 10}}\n")
    assert _findings(synth_zim, r) == [("Tags", "match_content")]
    r.write_text("Tags: {match_content: {ignore: ['_assets_/']}}\n")
    assert _findings(synth_zim, r) == [("Tags", "match_content")]


@pytest.mark.parametrize("text, msg", [
    ("Title: {maximum: 3}\n", "unknown checks"),
    ("Title: 3\n", "mapping of checks"),
    ("Name: {match_content: true}\n", "Tags only"),
    ("required: Title\n", "list of key names"),
    ("Title: {pattern: '('}\n", "regular expression"),
    ("illustration: {blank: true}\n", "unknown illustration checks"),
    ("- a\n- b\n", "must be a mapping"),
])
def test_bad_rules_are_refused(tmp_path, text, msg):
    r = tmp_path / "r.yaml"
    r.write_text(text)
    with pytest.raises(ZimRoseError, match=msg):
        M.load_rules(str(r))


def test_missing_rules_file(synth_zim, capsys):
    assert main(["inspect", "metadata", str(synth_zim), "--rules", "nope.yaml"]) == 2
    assert "no such rules file" in capsys.readouterr().err
