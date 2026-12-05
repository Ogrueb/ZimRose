import io

from libzim.reader import Archive
from PIL import Image

from zimrose.cli import main
from zimrose.inspect.changes import compare
from zimrose.zimio import Manifest


def _png(tmp_path, size, name="icon.png"):
    p = tmp_path / name
    Image.new("RGB", size, (200, 30, 60)).save(p, "PNG")
    return p


def test_set_drop_and_illustration(synth_zim, tmp_path):
    out = tmp_path / "b.zim"
    icon = _png(tmp_path, (48, 48))
    rc = main(["brace", "metadata", str(synth_zim), str(out), "--set", "Title=Rose Wiki",
               "--set", "Flavour=maxi", "--drop", "LongDescription",
               "--illustration", str(icon)])
    assert rc == 0
    m = Manifest.load(Manifest.default_path(out))
    assert set(m.metadata_edited) == {"Title", "Flavour", "LongDescription",
                                      "Illustration_48x48@1"}
    assert compare(synth_zim, out, m).ok
    b = Archive(out)
    assert bytes(b.get_metadata("Title")) == b"Rose Wiki"
    assert "LongDescription" not in b.metadata_keys
    assert bytes(b.get_illustration_item(48).content) == icon.read_bytes()


def test_conventions_checked(synth_zim, tmp_path, capsys):
    out = tmp_path / "b.zim"
    assert main(["brace", "metadata", str(synth_zim), str(out), "--set", "Date=4 Dec"]) == 2
    assert "YYYY-MM-DD" in capsys.readouterr().err
    assert main(["brace", "metadata", str(synth_zim), str(out), "--set", "Title=" + "x" * 31]) == 2
    assert main(["brace", "metadata", str(synth_zim), str(out), "--lenient",
                 "--set", "Title=" + "x" * 31]) == 0


def test_illustration_size(synth_zim, tmp_path, capsys):
    big = _png(tmp_path, (96, 64), "big.png")
    out = tmp_path / "b.zim"
    assert main(["brace", "metadata", str(synth_zim), str(out), "--illustration", str(big)]) == 2
    assert "--resize" in capsys.readouterr().err
    assert main(["brace", "metadata", str(synth_zim), str(out), "--illustration", str(big),
                 "--resize"]) == 0
    png = bytes(Archive(out).get_illustration_item(48).content)
    assert Image.open(io.BytesIO(png)).size == (48, 48)


def test_nothing_to_do(synth_zim, tmp_path):
    assert main(["brace", "metadata", str(synth_zim), str(tmp_path / "b.zim")]) == 2
