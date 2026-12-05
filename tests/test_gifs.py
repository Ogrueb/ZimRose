import io
import json

from PIL import Image

from conftest import UA
from zimrose.cli import main
from zimrose.inspect.gifs import count_frames, meta_frames


def _gif(frames):
    ims = [Image.new("RGB", (10, 10), (i * 40, 0, 255 - i * 40)) for i in range(frames)]
    b = io.BytesIO()
    ims[0].save(b, "GIF", save_all=frames > 1, append_images=ims[1:], duration=100, loop=0)
    return b.getvalue()


def test_count_frames():
    assert count_frames(_gif(1)) == 1
    assert count_frames(_gif(5)) == 5


def test_meta_frames():
    assert meta_frames([{"name": "frameCount", "value": 3}]) == 3
    assert meta_frames({"frameCount": "7"}) == 7
    assert meta_frames(None) is None


def test_frames_cli(tmp_path, capsys):
    f = tmp_path / "a.gif"
    f.write_bytes(_gif(3))
    assert main(["inspect", "gifs", "frames", str(f)]) == 0
    assert "3 frames, 10x10" in capsys.readouterr().out


def test_predict_and_confirm(synth_zim, mockwiki, tmp_path, capsys):
    pred = tmp_path / "pred.json"
    # the synthetic GIF is 240x240 x 4 frames = 230,400: above a limit of 200,000
    assert main(["inspect", "gifs", "predict", "--api", mockwiki.api, "--user-agent", UA,
                 "--delay", "0", "--limit", "200000", "--out", str(pred)]) == 0
    d = json.loads(pred.read_text())
    assert d["gifs"] == 2 and d["predicted_flat"] == 1
    assert "Bud_union.gif: 240x240 x 4 = 230,400" in capsys.readouterr().out
    assert all(UA in ua for _, ua in mockwiki.requests)

    # the synthetic ZIM holds the animated thumbnail: the prediction says flat, the ZIM differs
    assert main(["inspect", "gifs", "confirm", str(synth_zim), "--predict", str(pred)]) == 1
    out = capsys.readouterr().out
    assert "1 differ from the prediction" in out
    assert main(["inspect", "gifs", "confirm", str(synth_zim)]) == 0


def test_probe(mockwiki, capsys):
    assert main(["inspect", "gifs", "probe", "--api", mockwiki.api, "--user-agent", UA,
                 "--delay", "0", "Bud_union.gif:120", "Nope.gif"]) == 0
    out = capsys.readouterr().out
    assert "served thumbnail has 1 frames [FLAT" in out
    assert "Nope.gif: no such file" in out


def test_needs_user_agent(capsys):
    assert main(["inspect", "gifs", "predict", "--api", "https://wiki.example.org/w/api.php",
                 "--user-agent", "nocontact", "--out", "x.json"]) == 2
    assert "contact" in capsys.readouterr().err
    assert main(["inspect", "gifs"]) == 2
