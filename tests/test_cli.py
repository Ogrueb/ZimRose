import subprocess
import sys

import pytest

from zimrose import __version__
from zimrose.cli import PROXY, VERBS, main


def test_version_flag(capsys):
    with pytest.raises(SystemExit) as e:
        main(["--version"])
    assert e.value.code == 0
    out = capsys.readouterr().out
    assert out.startswith(f"zimrose {__version__} (libzim ")


def test_module_entry_point():
    r = subprocess.run([sys.executable, "-m", "zimrose", "--version"],
                       capture_output=True, text=True)
    assert r.returncode == 0
    assert __version__ in r.stdout


def test_five_verbs_and_proxy():
    assert list(VERBS) == ["hydrate", "graft", "prune", "brace", "inspect"]
    assert PROXY.name == "proxy"


@pytest.mark.parametrize("verb", list(VERBS))
def test_verb_help_lists_commands(verb, capsys):
    with pytest.raises(SystemExit) as e:
        main([verb, "--help"])
    assert e.value.code == 0
    out = capsys.readouterr().out
    for planned in VERBS[verb][1]:
        assert planned.name in out


def test_experimental_command_exits_2(capsys):
    assert main(["graft", "next-shim"]) == 2
    assert "experimental" in capsys.readouterr().err


def test_proxy_needs_a_step(capsys):
    assert main(["proxy"]) == 2
    assert "serve or certs" in capsys.readouterr().err


def test_no_args_prints_help(capsys):
    assert main([]) == 1
    assert "hydrate" in capsys.readouterr().out
