import logging
import sys
from importlib import import_module

import pytest

from educelab.globus import cli, config, transfers
from educelab.globus.cp import main as cp

login = import_module("educelab.globus.login")

_RUNNERS = [
    (config, "run"),
    (config, "run_check"),
    (config, "run_list"),
    (config, "_run_legacy_config"),
    (login, "run"),
    (cp, "run"),
    (transfers, "run_list"),
    (transfers, "run_status"),
    (transfers, "run_cancel"),
]


@pytest.fixture
def calls(monkeypatch):
    """Replace every subcommand runner with a recorder of its name."""
    calls = []
    for module, attr in _RUNNERS:
        monkeypatch.setattr(
            module,
            attr,
            lambda args, parser, n=f"{module.__name__}.{attr}": calls.append(
                (n, args, parser)
            ),
        )
    return calls


def _names(calls):
    return [n for n, _, _ in calls]


class TestDispatch:
    @pytest.mark.parametrize(
        "argv, runner",
        [
            (["config"], "educelab.globus.config.run"),
            (["config", "check"], "educelab.globus.config.run_check"),
            (["config", "check", "--fix"], "educelab.globus.config.run_check"),
            (["listendpoints", "--long"], "educelab.globus.config.run_list"),
            (["login", "--force"], "educelab.globus.login.run"),
            (["copy", "a:x", "b:y"], "educelab.globus.cp.main.run"),
            (["listtransfers"], "educelab.globus.transfers.run_list"),
            (
                ["status", "16fd2706-8baf-433b-82eb-8c7fada847da"],
                "educelab.globus.transfers.run_status",
            ),
            (
                ["cancel", "16fd2706-8baf-433b-82eb-8c7fada847da"],
                "educelab.globus.transfers.run_cancel",
            ),
        ],
    )
    def test_subcommand_runs(self, calls, argv, runner):
        cli.main(argv)
        assert _names(calls) == [runner]

    def test_subcommand_args_parsed(self, calls):
        cli.main(["copy", "--label", "L", "a:x", "b:y"])
        _, args, parser = calls[0]
        assert (args.src, args.dst, args.label) == ("a:x", "b:y", "L")
        assert parser.prog == "el-globus copy"

    def test_config_takes_no_edit_flag(self, calls):
        with pytest.raises(SystemExit):
            cli.main(["config", "--edit"])

    def test_command_required(self, calls):
        with pytest.raises(SystemExit) as e:
            cli.main([])
        assert e.value.code == 2
        assert calls == []

    @pytest.mark.parametrize("name", ["nope", "cp"])
    def test_unknown_command(self, calls, name):
        with pytest.raises(SystemExit):
            cli.main([name])


class TestLogFlags:
    @pytest.mark.parametrize(
        "argv, level",
        [
            (["config"], logging.INFO),
            (["-v", "config"], logging.DEBUG),
            (["config", "-v"], logging.DEBUG),
            (["-q", "config"], logging.WARNING),
            (["config", "--quiet"], logging.WARNING),
            (["config", "check", "-v"], logging.DEBUG),
            (["-q", "config", "check"], logging.WARNING),
        ],
    )
    def test_level(self, calls, argv, level):
        cli.main(argv)
        assert logging.getLogger("educelab.globus").level == level

    def test_exclusive_within_level(self, calls):
        with pytest.raises(SystemExit):
            cli.main(["config", "-v", "-q"])

    @pytest.mark.parametrize(
        "argv", [["-q", "config", "-v"], ["-v", "config", "--quiet"]]
    )
    def test_exclusive_across_levels(self, calls, capsys, argv):
        with pytest.raises(SystemExit) as e:
            cli.main(argv)
        assert e.value.code == 2
        assert calls == []
        assert "cannot be used together" in capsys.readouterr().err


class TestLegacy:
    @pytest.mark.parametrize(
        "prog, module, argv, runner, hint",
        [
            (
                "el-globus-config",
                config,
                ["--edit"],
                "educelab.globus.config._run_legacy_config",
                "'el-globus listendpoints' to list endpoints or 'el-globus config'",
            ),
            (
                "el-globus-login",
                login,
                [],
                "educelab.globus.login.run",
                "'el-globus login'",
            ),
            (
                "el-globus-cp",
                cp,
                ["a:x", "b:y"],
                "educelab.globus.cp.main.run",
                "'el-globus copy'",
            ),
        ],
    )
    def test_warns_and_runs(
        self, calls, monkeypatch, capsys, prog, module, argv, runner, hint
    ):
        monkeypatch.setattr(sys, "argv", [prog, *argv])
        module.main()
        assert _names(calls) == [runner]
        err = capsys.readouterr().err
        assert f"'{prog}' is deprecated and will be removed in 1.3.0" in err
        assert hint in err

    @pytest.mark.parametrize("argv", [["--help"], ["--bogus"]])
    def test_warning_shown_on_help_and_errors(self, calls, monkeypatch, capsys, argv):
        monkeypatch.setattr(sys, "argv", ["el-globus-cp", *argv])
        with pytest.raises(SystemExit):
            cp.main()
        assert calls == []
        assert "'el-globus copy'" in capsys.readouterr().err

    def test_warning_shown_when_quiet(self, calls, monkeypatch, capsys):
        monkeypatch.setattr(sys, "argv", ["el-globus-config", "-q"])
        config.main()
        assert "deprecated" in capsys.readouterr().err
