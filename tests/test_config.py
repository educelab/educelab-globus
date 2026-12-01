import io
import json as _json
import sys

import pytest

import educelab.globus.config as config_mod
from educelab.globus import cli
from educelab.globus.config import (
    ConfigError,
    _read_config,
    _save_config,
    _toml_key,
    endpoint_names,
    endpoint_uuids,
    get_endpoint,
    has_config,
)


@pytest.fixture(autouse=True)
def clear_lru_cache():
    _read_config.cache_clear()
    yield
    _read_config.cache_clear()


@pytest.fixture
def cfg_file(tmp_path, monkeypatch):
    """Redirect the config module's path to a temp file."""
    path = tmp_path / "config.toml"
    monkeypatch.setattr(config_mod, "_cfg_path", path)
    return path


# ---------------------------------------------------------------------------
# _toml_key
# ---------------------------------------------------------------------------


class TestTomlKey:
    def test_alphanumeric(self):
        assert _toml_key("myendpoint") == "myendpoint"

    def test_dash_and_underscore(self):
        assert _toml_key("my-endpoint_1") == "my-endpoint_1"

    def test_dot_gets_quoted(self):
        assert _toml_key("server.name") == '"server.name"'

    def test_space_gets_quoted(self):
        assert _toml_key("my endpoint") == '"my endpoint"'

    def test_brackets_get_quoted(self):
        assert _toml_key("ep[0]") == '"ep[0]"'


# ---------------------------------------------------------------------------
# _save_config / _read_config round-trip
# ---------------------------------------------------------------------------


class TestSaveLoad:
    def test_roundtrip_with_basedir(self, cfg_file):
        _save_config({"alpha": {"uuid": "uuid-a", "basedir": "/data/a"}})
        cfg = _read_config()
        assert cfg["alpha"]["uuid"] == "uuid-a"
        assert cfg["alpha"]["basedir"] == "/data/a"

    def test_roundtrip_without_basedir(self, cfg_file):
        _save_config({"beta": {"uuid": "uuid-b"}})
        cfg = _read_config()
        assert cfg["beta"]["uuid"] == "uuid-b"
        assert "basedir" not in cfg["beta"]

    def test_roundtrip_quoted_key(self, cfg_file):
        _save_config({"server.herc": {"uuid": "uuid-dot"}})
        cfg = _read_config()
        assert "server.herc" in cfg
        assert cfg["server.herc"]["uuid"] == "uuid-dot"

    def test_multiple_endpoints(self, cfg_file):
        data = {
            "ep-a": {"uuid": "aaa", "basedir": "/a"},
            "ep-b": {"uuid": "bbb"},
        }
        _save_config(data)
        cfg = _read_config()
        assert set(cfg.keys()) == {"ep-a", "ep-b"}

    def test_creates_parent_directory(self, tmp_path, monkeypatch):
        path = tmp_path / "subdir" / "config.toml"
        monkeypatch.setattr(config_mod, "_cfg_path", path)
        _save_config({"ep": {"uuid": "x"}})
        assert path.exists()

    def test_cache_cleared_after_save(self, cfg_file):
        _save_config({"first": {"uuid": "1"}})
        assert "first" in _read_config()
        _save_config({"second": {"uuid": "2"}})
        cfg = _read_config()
        assert "second" in cfg
        assert "first" not in cfg

    def test_missing_file_returns_empty(self, cfg_file):
        assert _read_config() == {}


# ---------------------------------------------------------------------------
# has_config
# ---------------------------------------------------------------------------


class TestHasConfig:
    def test_true_when_file_exists(self, cfg_file):
        cfg_file.write_text("")
        assert has_config() is True

    def test_false_when_missing(self, cfg_file):
        assert has_config() is False


# ---------------------------------------------------------------------------
# Accessor functions
# ---------------------------------------------------------------------------

SAMPLE = {
    "endpoint-a": {"uuid": "aaa", "basedir": "/mnt/a"},
    "endpoint-b": {"uuid": "bbb"},
}


@pytest.fixture
def sample_config(cfg_file):
    _save_config(SAMPLE)


class TestAccessors:
    def test_endpoint_names(self, sample_config):
        assert set(endpoint_names()) == {"endpoint-a", "endpoint-b"}

    def test_endpoint_uuids(self, sample_config):
        assert set(endpoint_uuids()) == {"aaa", "bbb"}

    def test_get_endpoint_found(self, sample_config):
        ep = get_endpoint("endpoint-a")
        assert ep["uuid"] == "aaa"
        assert ep["basedir"] == "/mnt/a"

    def test_get_endpoint_no_basedir(self, sample_config):
        ep = get_endpoint("endpoint-b")
        assert ep["uuid"] == "bbb"
        assert "basedir" not in ep

    def test_get_endpoint_missing(self, sample_config):
        assert get_endpoint("does-not-exist") is None

    def test_empty_config(self, cfg_file):
        assert endpoint_names() == []
        assert endpoint_uuids() == []


# ---------------------------------------------------------------------------
# el-globus listendpoints / config
# ---------------------------------------------------------------------------


class TestListEndpoints:
    def test_names(self, sample_config, capsys):
        cli.main(["listendpoints"])
        assert capsys.readouterr().out == "endpoint-a:\nendpoint-b:\n"

    def test_long(self, sample_config, capsys):
        cli.main(["listendpoints", "--long"])
        assert capsys.readouterr().out.splitlines() == [
            "endpoint-a:  aaa  /mnt/a",
            "endpoint-b:  bbb",
        ]

    def test_long_aligns_names(self, cfg_file, capsys):
        _save_config({"a": {"uuid": "u1"}, "longer": {"uuid": "u2"}})
        cli.main(["listendpoints", "--long"])
        assert capsys.readouterr().out.splitlines() == [
            "a:       u1",
            "longer:  u2",
        ]

    def test_no_config(self, cfg_file, capsys):
        cli.main(["listendpoints"])
        out, err = capsys.readouterr()
        assert out == ""
        assert str(cfg_file) in err


class TestConfigCommand:
    def test_needs_terminal(self, monkeypatch, capsys):
        monkeypatch.setattr(sys, "stdin", io.StringIO())
        monkeypatch.setattr(
            config_mod, "edit_mode", lambda: pytest.fail("editor opened")
        )
        with pytest.raises(SystemExit) as e:
            cli.main(["config"])
        assert e.value.code == 1
        assert "needs a terminal" in capsys.readouterr().err

    def test_opens_editor(self, monkeypatch):
        class Tty(io.StringIO):
            def isatty(self):
                return True

        opened = []
        monkeypatch.setattr(sys, "stdin", Tty())
        monkeypatch.setattr(config_mod, "edit_mode", lambda: opened.append(1))
        cli.main(["config"])
        assert opened == [1]


# ---------------------------------------------------------------------------
# Sorting, key quoting and validation on load
# ---------------------------------------------------------------------------

UUID_A = "16fd2706-8baf-433b-82eb-8c7fada847da"
UUID_B = "f47ac10b-58cc-4372-a567-0e02b2c3d479"


class TestSorted:
    def test_save_writes_sorted(self, cfg_file):
        _save_config(
            {"zeta": {"uuid": "z"}, "Alpha": {"uuid": "A"}, "alpha": {"uuid": "a"}}
        )
        assert list(_read_config()) == ["Alpha", "alpha", "zeta"]

    def test_save_writes_known_keys_first(self, cfg_file):
        _save_config({"ep": {"note": "n", "basedir": "/b", "uuid": "u"}})
        assert cfg_file.read_text().splitlines()[1:4] == [
            'uuid = "u"',
            'basedir = "/b"',
            'note = "n"',
        ]

    def test_listendpoints_sorted(self, cfg_file, capsys):
        cfg_file.write_text('[b]\nuuid = "2"\n[a]\nuuid = "1"\n')
        cli.main(["listendpoints"])
        assert capsys.readouterr().out == "a:\nb:\n"

    def test_editor_menu_sorted(self, cfg_file, monkeypatch, capsys):
        cfg_file.write_text('[b]\nuuid = "2"\n[a]\nuuid = "1"\n')
        monkeypatch.setattr("builtins.input", lambda prompt="": "q")
        config_mod.edit_mode()
        out = capsys.readouterr().out
        assert out.index("1) a") < out.index("2) b")


class TestTomlKeyEdgeCases:
    @pytest.mark.parametrize("name", ["", "café"])
    def test_quoted(self, name):
        assert _toml_key(name) == _json.dumps(name, ensure_ascii=False)

    @pytest.mark.parametrize("name", ["", "café", "scans-\U0001f600", "del\x7f"])
    def test_roundtrip(self, cfg_file, name):
        _save_config({name: {"uuid": "u", "basedir": f"/{name}"}})
        assert _read_config() == {name: {"uuid": "u", "basedir": f"/{name}"}}


class TestValidateOnLoad:
    @pytest.fixture
    def no_uuid(self, cfg_file):
        cfg_file.write_text(f'[lab]\nuuid = "{UUID_A}"\n[scratch]\nbasedir = "/tmp"\n')

    def test_accessors_raise(self, no_uuid):
        for fn in (endpoint_uuids, endpoint_names, config_mod.endpoints):
            with pytest.raises(ConfigError, match="scratch: no uuid"):
                fn()

    @pytest.mark.parametrize("argv", [["listendpoints"], ["listendpoints", "--long"]])
    def test_listendpoints_exits_with_message(self, no_uuid, capsys, argv):
        with pytest.raises(SystemExit) as e:
            cli.main(argv)
        assert e.value.code == 1
        err = capsys.readouterr().err
        assert "scratch: no uuid" in err
        assert "el-globus config check" in err

    def test_legacy_listing_exits_with_message(self, no_uuid, monkeypatch, capsys):
        monkeypatch.setattr(sys, "argv", ["el-globus-config"])
        with pytest.raises(SystemExit) as e:
            config_mod.main()
        assert e.value.code == 1
        assert "scratch: no uuid" in capsys.readouterr().err

    def test_editor_can_still_open(self, no_uuid):
        assert config_mod._fresh_cfg()["scratch"] == {"basedir": "/tmp"}

    @pytest.mark.parametrize(
        "text, msg",
        [
            ("[lab\n", "invalid TOML"),
            ('lab = "x"\n', "lab: not a table"),
            ("[lab]\nuuid = 5\n", "lab: uuid is not a string"),
        ],
    )
    def test_structure_errors(self, cfg_file, text, msg):
        cfg_file.write_text(text)
        with pytest.raises(ConfigError, match=msg):
            _read_config()


# ---------------------------------------------------------------------------
# el-globus config check
# ---------------------------------------------------------------------------


def _check(argv=()):
    """Run ``config check`` and return its exit code."""
    code = 0
    try:
        cli.main(["config", "check", *argv])
    except SystemExit as e:
        code = e.code
    return code


class TestCheck:
    def test_no_config(self, cfg_file, capsys):
        assert _check() == 0
        assert "no config file" in capsys.readouterr().err

    def test_clean(self, cfg_file, capsys):
        _save_config({"a": {"uuid": UUID_A, "basedir": "/x"}, "b": {"uuid": UUID_B}})
        assert _check() == 0
        out, err = capsys.readouterr()
        assert out == ""
        assert "no problems" in err

    @pytest.mark.parametrize(
        "entry, msg",
        [
            ('basedir = "/x"', "ep: no uuid"),
            ('uuid = "abc"', "ep: malformed uuid 'abc'"),
            (
                f'uuid = "{UUID_A}"\nbase_dir = "/x"',
                "ep: unknown key 'base_dir' (did you mean 'basedir'?)",
            ),
            (f'uuid = "{UUID_A}"\ncolor = "red"', "ep: unknown key 'color'"),
            (
                f'uuid = "{UUID_A}"\nbasedir = "data"',
                "ep: basedir 'data' is not absolute",
            ),
            ("uuid = 5", "ep: uuid is not a string"),
        ],
    )
    def test_unfixable(self, cfg_file, capsys, entry, msg):
        cfg_file.write_text(f"[ep]\n{entry}\n")
        before = cfg_file.read_text()
        assert _check(["--fix"]) == 1
        out, err = capsys.readouterr()
        assert out.splitlines() == [msg]
        assert "1 problem(s)" in err
        assert cfg_file.read_text() == before

    def test_not_a_table(self, cfg_file, capsys):
        cfg_file.write_text('ep = "x"\n')
        assert _check() == 1
        assert capsys.readouterr().out == "ep: not a table\n"

    def test_invalid_toml(self, cfg_file, capsys):
        cfg_file.write_text("[ep\n")
        assert _check() == 1
        assert "invalid TOML" in capsys.readouterr().err

    def test_duplicate_target(self, cfg_file, capsys):
        cfg_file.write_text(
            f'[a]\nuuid = "{UUID_A}"\nbasedir = "/x"\n'
            f'[b]\nuuid = "{UUID_A.upper()}"\n'
            'basedir = "/x"\n'
            f'[c]\nuuid = "{UUID_A}"\nbasedir = "/y"\n'
        )
        assert _check(["--fix"]) == 1
        assert "b: same uuid and basedir as 'a'" in capsys.readouterr().out

    def test_duplicate_target_trailing_slash(self, cfg_file, capsys):
        cfg_file.write_text(
            f'[a]\nuuid = "{UUID_A}"\nbasedir = "/x"\n'
            f'[b]\nuuid = "{UUID_A}"\nbasedir = "/x/"\n'
        )
        assert _check() == 1
        assert "b: same uuid and basedir as 'a'" in capsys.readouterr().out

    @pytest.mark.parametrize(
        "entry, msgs",
        [
            (
                f'uuid = "{UUID_A}"\nextra = 5',
                ["ep: unknown key 'extra'", "ep: extra is not a string"],
            ),
            ("uuid = false", ["ep: uuid is not a string"]),
        ],
    )
    def test_non_string_reported_once(self, cfg_file, capsys, entry, msgs):
        cfg_file.write_text(f"[ep]\n{entry}\n")
        assert _check() == 1
        assert capsys.readouterr().out.splitlines() == msgs

    def test_reports_fixable_without_changing(self, cfg_file, capsys):
        text = f'[b]\nuuid = "{UUID_B}"\n[a]\nuuid = "{UUID_A}"\n'
        cfg_file.write_text(text)
        assert _check() == 1
        assert capsys.readouterr().out == (
            "endpoints are not sorted by name (--fix can repair this)\n"
        )
        assert cfg_file.read_text() == text

    def test_fix(self, cfg_file, capsys):
        cfg_file.write_text(
            f'[b]\nuuid = "{UUID_B.upper()}"\n'
            '[a]\nuuid = "{%s}"\n'
            "basedir = 'C:\\data\\scans'\n" % UUID_A
        )
        assert _check(["--fix"]) == 0
        out, err = capsys.readouterr()
        assert out.splitlines() == [
            f"a: uuid '{{{UUID_A}}}' should be written '{UUID_A}' (fixed)",
            (
                "a: basedir 'C:\\\\data\\\\scans' has backslashes; "
                "copy uses '/C/data/scans' (fixed)"
            ),
            f"b: uuid '{UUID_B.upper()}' should be written '{UUID_B}' (fixed)",
            "endpoints are not sorted by name (fixed)",
        ]
        assert "fixed 4 problem(s)" in err
        assert _read_config() == {
            "a": {"uuid": UUID_A, "basedir": "/C/data/scans"},
            "b": {"uuid": UUID_B},
        }
        assert list(_read_config()) == ["a", "b"]
        assert _check() == 0

    def test_fix_with_remaining_problems(self, cfg_file, capsys):
        cfg_file.write_text(f'[b]\nuuid = "{UUID_B}"\n[a]\nbasedir = "/x"\n')
        assert _check(["--fix"]) == 1
        assert capsys.readouterr().out.splitlines() == [
            "a: no uuid",
            "endpoints are not sorted by name (fixed)",
        ]
        assert list(_read_config()) == ["a", "b"]
