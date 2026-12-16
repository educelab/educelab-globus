import io
from types import SimpleNamespace
from unittest.mock import MagicMock

import globus_sdk
import pytest

from educelab import globus
from educelab.globus import cli
from educelab.globus.transfers import (
    active_transfers,
    format_status,
    format_transfers,
)

SRC = "16fd2706-8baf-433b-82eb-8c7fada847da"
DST = "f47ac10b-58cc-4372-a567-0e02b2c3d479"


def _task(**kwargs):
    task = {
        "task_id": "task-1",
        "status": "ACTIVE",
        "nice_status": "OK",
        "is_paused": False,
        "files": 10,
        "files_transferred": 3,
        "files_skipped": 0,
        "bytes_transferred": 2048,
        "effective_bytes_per_second": 1024,
        "source_endpoint_id": SRC,
        "source_endpoint_display_name": "Source Display",
        "destination_endpoint_id": DST,
        "destination_endpoint_display_name": "Dest Display",
        "label": "my label",
    }
    return task | kwargs


def _client(*tasks):
    tc = MagicMock()
    tc.paginated.task_list.return_value.items.return_value = iter(tasks)
    return tc


def _api_error(cls, message):
    class Error(cls):
        def __init__(self):
            self.messages = [message]

        @property
        def message(self):
            return message

    return Error()


class TestActiveTransfers:
    def test_asks_for_unfinished_transfers(self):
        tc = _client(_task())
        assert active_transfers(tc) == [_task()]
        kwargs = tc.paginated.task_list.call_args.kwargs
        assert kwargs["filter"]["type"] == "TRANSFER"
        assert set(kwargs["filter"]["status"]) == {"ACTIVE", "INACTIVE"}


class TestFormat:
    def test_line(self):
        assert format_transfers([_task()], {SRC: "lab", DST: "archive"}) == (
            "task-1  ACTIVE  3/10 files  2.0 KB  1.0 KB/s  lab -> archive  my label"
        )

    def test_unconfigured_endpoint_uses_display_name(self):
        assert "lab -> Dest Display" in format_transfers([_task()], {SRC: "lab"})

    def test_no_display_name_uses_uuid(self):
        task = _task(destination_endpoint_display_name=None)
        assert f"-> {DST}" in format_transfers([task], {})

    def test_skipped_files_count_as_done(self):
        assert "7/10 files" in format_transfers([_task(files_skipped=4)], {})

    @pytest.mark.parametrize(
        "fields, status",
        [
            ({"nice_status": None}, "ACTIVE  "),
            ({"nice_status": "Queued"}, "ACTIVE (Queued)"),
            ({"nice_status": "PERMISSION_DENIED"}, "ACTIVE (PERMISSION_DENIED)"),
            ({"is_paused": True}, "ACTIVE (PAUSED)"),
            ({"status": "INACTIVE", "nice_status": None}, "INACTIVE  "),
            (
                {"status": "FAILED", "fatal_error": {"code": "CANCELED"}},
                "FAILED (CANCELED)",
            ),
        ],
    )
    def test_status(self, fields, status):
        assert f"task-1  {status}" in format_transfers([_task(**fields)], {})

    def test_null_fields(self):
        task = _task(
            files=None,
            files_transferred=None,
            files_skipped=None,
            bytes_transferred=None,
            effective_bytes_per_second=None,
            label=None,
        )
        line = format_transfers([task], {})
        assert "0/0 files  0.0 B  0.0 B/s" in line
        assert line == line.rstrip()

    def test_columns_align(self):
        lines = format_transfers(
            [_task(), _task(status="INACTIVE", files=100000)], {}
        ).splitlines()
        assert len({line.index("Source Display") for line in lines}) == 1


@pytest.fixture
def env(monkeypatch):
    """Stub config and login; set ``env.tc`` to choose the client."""
    env = SimpleNamespace(
        tc=_client(), logins=[], endpoints={"lab": {"uuid": SRC.upper()}}
    )
    monkeypatch.setattr(globus, "endpoints", lambda: env.endpoints)

    def login(uuids):
        env.logins.append(uuids)
        return env.tc

    monkeypatch.setattr(globus, "login", login)
    return env


class TestRunList:
    def test_prints_to_stdout(self, env, capsys):
        env.tc = _client(_task(), _task(task_id="task-2"))
        cli.main(["listtransfers"])
        lines = capsys.readouterr().out.splitlines()
        assert [line.split()[0] for line in lines] == ["task-1", "task-2"]
        assert "lab -> Dest Display" in lines[0]

    def test_does_not_probe_endpoints(self, env):
        cli.main(["listtransfers"])
        assert env.logins == [[]]

    def test_login_prompts_go_to_stderr(self, env, monkeypatch, capsys):
        def login(uuids):
            print("Please authenticate")
            return env.tc

        monkeypatch.setattr(globus, "login", login)
        cli.main(["listtransfers"])
        out, err = capsys.readouterr()
        assert out == ""
        assert "Please authenticate" in err

    def test_unencodable_name_is_replaced(self, env, monkeypatch):
        stdout = io.TextIOWrapper(io.BytesIO(), encoding="cp1252")
        monkeypatch.setattr("sys.stdout", stdout)
        env.tc = _client(_task(label="\u6771\u4eac"))
        cli.main(["listtransfers"])
        stdout.flush()
        assert stdout.buffer.getvalue().rstrip().endswith(b"??")

    def test_none_active(self, env, capsys):
        cli.main(["listtransfers"])
        out, err = capsys.readouterr()
        assert out == ""
        assert "no active transfers" in err

    def test_shared_uuid_uses_display_name(self, env, capsys):
        env.endpoints = {"a": {"uuid": SRC}, "b": {"uuid": SRC}}
        env.tc = _client(_task())
        cli.main(["listtransfers"])
        assert "Source Display -> " in capsys.readouterr().out

    @pytest.mark.parametrize(
        "error, expected",
        [
            (_api_error(globus_sdk.AuthAPIError, "bad grant"), "login --force"),
            (_api_error(globus_sdk.TransferAPIError, "boom"), "boom"),
            (globus_sdk.GlobusConnectionError("offline", OSError()), "offline"),
        ],
    )
    def test_api_error(self, env, capsys, error, expected):
        env.tc.paginated.task_list.side_effect = error
        with pytest.raises(SystemExit) as e:
            cli.main(["listtransfers"])
        assert e.value.code == 1
        assert expected in capsys.readouterr().err


class TestFormatStatus:
    def test_finished(self):
        task = _task(
            status="FAILED",
            nice_status=None,
            fatal_error={"code": "CANCELED", "description": "canceled"},
            files_skipped=4,
            request_time="2026-12-16T14:11:32+00:00",
            completion_time="2026-12-16T14:15:58+00:00",
        )
        assert format_status(task, {SRC: "lab", DST: "archive"}).splitlines() == [
            "ID:          task-1",
            "Label:       my label",
            "Status:      FAILED (CANCELED)",
            "Details:     canceled",
            "Endpoints:   lab -> archive",
            "Files:       7/10 (4 skipped)",
            "Transferred: 2.0 KB (1.0 KB/s)",
            "Submitted:   2026-12-16 14:11:32 UTC",
            "Finished:    2026-12-16 14:15:58 UTC",
        ]

    def test_unfinished_leaves_out_empty_fields(self):
        text = format_status(_task(label=None, completion_time=None), {})
        assert "Status:      ACTIVE\n" in text
        for key in ("Label", "Details", "Finished"):
            assert f"{key}:" not in text


class TestRunStatus:
    def test_prints_to_stdout(self, env, capsys):
        env.tc.get_task.return_value = _task()
        cli.main(["status", SRC])
        env.tc.get_task.assert_called_once_with(SRC)
        assert env.logins == [[]]
        assert "lab -> Dest Display" in capsys.readouterr().out

    @pytest.mark.parametrize(
        "error, expected",
        [
            (_api_error(globus_sdk.AuthAPIError, "bad grant"), "login --force"),
            (_api_error(globus_sdk.TransferAPIError, "no such task"), "no such task"),
            (globus_sdk.GlobusConnectionError("offline", OSError()), "offline"),
        ],
    )
    def test_api_error(self, env, capsys, error, expected):
        env.tc.get_task.side_effect = error
        with pytest.raises(SystemExit) as e:
            cli.main(["status", SRC])
        assert e.value.code == 1
        assert expected in capsys.readouterr().err


class TestRunCancel:
    def _run(self, env, *codes, ids=(SRC,)):
        env.tc.cancel_task.side_effect = [
            c if isinstance(c, Exception) else {"code": c} for c in codes
        ]
        cli.main(["cancel", *ids])

    @pytest.mark.parametrize(
        "code, message",
        [
            ("Canceled", "canceled: "),
            ("CancelAccepted", "cancel requested"),
            ("TaskComplete", "already finished: "),
        ],
    )
    def test_outcomes(self, env, capsys, code, message):
        self._run(env, code)
        env.tc.cancel_task.assert_called_once_with(SRC)
        assert env.logins == [[]]
        out, err = capsys.readouterr()
        assert out == ""
        assert message in err and SRC in err

    @pytest.mark.parametrize(
        "error",
        [
            _api_error(globus_sdk.TransferAPIError, "no such task"),
            globus_sdk.GlobusTimeoutError("no such task", OSError()),
        ],
    )
    def test_failure_does_not_stop_the_rest(self, env, capsys, error):
        with pytest.raises(SystemExit) as e:
            self._run(env, error, "Canceled", ids=(SRC, DST))
        assert e.value.code == 1
        err = capsys.readouterr().err
        assert f"failed to cancel {SRC}: no such task" in err
        assert f"canceled: {DST}" in err

    def test_auth_error(self, env, capsys):
        with pytest.raises(SystemExit) as e:
            self._run(env, _api_error(globus_sdk.AuthAPIError, "bad grant"))
        assert e.value.code == 1
        assert "login --force" in capsys.readouterr().err

    @pytest.mark.parametrize("argv", [[], ["not-an-id"], [SRC, "../x"]])
    def test_bad_arguments(self, env, argv):
        with pytest.raises(SystemExit) as e:
            cli.main(["cancel", *argv])
        assert e.value.code == 2
        env.tc.cancel_task.assert_not_called()
