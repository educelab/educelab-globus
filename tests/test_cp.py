import sys
from pathlib import PurePosixPath
from unittest.mock import Mock

import globus_sdk
import pytest

from educelab import globus
from educelab.globus import cli
from educelab.globus.cp.main import _fmt_bytes, resolve_path, to_posix_path
from filter_helpers import DST, EP, SRC, FakeTransferClient, api_error

# ---------------------------------------------------------------------------
# to_posix_path
# ---------------------------------------------------------------------------


class TestToPosixPath:
    def test_posix_absolute(self):
        assert to_posix_path("/data/files") == PurePosixPath("/data/files")

    def test_posix_relative(self):
        assert to_posix_path("data/files") == PurePosixPath("data/files")

    def test_windows_backslashes(self):
        assert to_posix_path("data\\files\\item") == PurePosixPath("data/files/item")

    def test_windows_drive_letter(self):
        assert to_posix_path("C:\\Users\\user\\data") == PurePosixPath(
            "/C/Users/user/data"
        )

    def test_windows_lowercase_drive(self):
        assert to_posix_path("d:\\projects\\exp") == PurePosixPath("/d/projects/exp")

    def test_posix_root(self):
        assert to_posix_path("/") == PurePosixPath("/")


# ---------------------------------------------------------------------------
# resolve_path
# ---------------------------------------------------------------------------


class TestResolvePath:
    def test_absolute_path_ignores_basedir(self):
        ep = {"uuid": "x", "basedir": "/base"}
        assert resolve_path(ep, "/abs/path") == "/abs/path"

    def test_absolute_path_no_basedir(self):
        ep = {"uuid": "x"}
        assert resolve_path(ep, "/abs/path") == "/abs/path"

    def test_relative_path_joined_to_basedir(self):
        ep = {"uuid": "x", "basedir": "/base"}
        assert resolve_path(ep, "rel/path") == "/base/rel/path"

    def test_empty_path_returns_basedir(self):
        ep = {"uuid": "x", "basedir": "/base/dir"}
        assert resolve_path(ep, "") == "/base/dir"

    def test_relative_path_no_basedir_raises(self):
        with pytest.raises(ValueError, match="basedir"):
            resolve_path({"uuid": "x"}, "rel/path")

    def test_empty_path_no_basedir_raises(self):
        with pytest.raises(ValueError, match="basedir"):
            resolve_path({"uuid": "x"}, "")

    def test_windows_path_resolved(self):
        ep = {"uuid": "x", "basedir": "/base"}
        result = resolve_path(ep, "sub\\dir")
        assert result == "/base/sub/dir"


# ---------------------------------------------------------------------------
# _fmt_bytes
# ---------------------------------------------------------------------------


class TestFmtBytes:
    @pytest.mark.parametrize(
        "n,expected",
        [
            (0, "0.0 B"),
            (512, "512.0 B"),
            (1023, "1023.0 B"),
            (1024, "1.0 KB"),
            (1536, "1.5 KB"),
            (1024**2, "1.0 MB"),
            (1024**3, "1.0 GB"),
            (1024**4, "1.0 TB"),
            (1024**5, "1.0 PB"),
        ],
    )
    def test_units(self, n, expected):
        assert _fmt_bytes(n) == expected


# ---------------------------------------------------------------------------
# main() with a fake TransferClient
# ---------------------------------------------------------------------------


class CpTransferClient(FakeTransferClient):
    def __init__(self):
        super().__init__()
        self.submitted = []

    def operation_stat(self, endpoint_id, path):
        return {"type": "dir" if path == SRC else "file", "size": 10}

    def submit_transfer(self, tx):
        self.submitted.append(tx)
        return {"task_id": "task-1"}

    def get_task(self, task_id):
        return {"status": "SUCCEEDED"}


@pytest.fixture
def run_cp(monkeypatch):
    tc = CpTransferClient()
    endpoints = {"src": {"uuid": EP}, "dst": {"uuid": "dst-uuid"}}
    monkeypatch.setattr(globus, "endpoint_names", lambda: list(endpoints))
    monkeypatch.setattr(globus, "get_endpoint", endpoints.__getitem__)
    monkeypatch.setattr(globus, "login", lambda uuids: tc)

    def run(*args, src=SRC, background=True):
        if background:
            args = ("--background", *args)
        try:
            cli.main(["copy", f"src:{src}", f"dst:{DST}", *args])
        except SystemExit as e:
            if e.code:
                raise
        return tc

    return run


class TestMain:
    def test_filtered_transfer(self, run_cp):
        tc = run_cp(
            "--filter",
            "- intermediate.tar.gz",
            "--filter",
            "+ /data/**",
            "--filter",
            "- **",
        )
        assert tc.mkdirs == []
        (tx,) = tc.submitted
        assert [r["name"] for r in tx["filter_rules"]] == ["intermediate.tar.gz"]
        assert [(i["source_path"], i["recursive"]) for i in tx["DATA"]] == [
            (f"{SRC}/data", True)
        ]

    def test_unfiltered_transfer_unchanged(self, run_cp):
        tc = run_cp()
        (tx,) = tc.submitted
        assert "filter_rules" not in tx
        assert [
            (i["source_path"], i["destination_path"], i["recursive"])
            for i in tx["DATA"]
        ] == [(SRC, DST, True)]
        assert tc.ls_calls == []

    @pytest.mark.parametrize("background", [True, False])
    def test_task_id_logged(self, run_cp, capsys, background):
        run_cp(background=background)
        out, err = capsys.readouterr()
        assert out == ""
        assert "transfer queued (ID: task-1)" in err

    @pytest.mark.parametrize("background", [True, False])
    def test_quiet_hides_task_id(self, run_cp, capsys, background):
        run_cp("-q", background=background)
        assert capsys.readouterr() == ("", "")

    @pytest.mark.parametrize("background", [True, False])
    @pytest.mark.parametrize("args", [[], ["-q"]])
    def test_parsable_prints_only_task_id(self, run_cp, capsys, args, background):
        run_cp("--parsable", *args, background=background)
        out, err = capsys.readouterr()
        assert out == "task-1\n"
        assert "task-1" not in err

    @pytest.mark.parametrize("flag", ["-q", "--parsable"])
    def test_inactive_warns_once_without_progress(
        self, run_cp, monkeypatch, capsys, flag
    ):
        statuses = iter(["INACTIVE", "INACTIVE", "SUCCEEDED"])
        monkeypatch.setattr(
            CpTransferClient, "get_task", lambda self, _: {"status": next(statuses)}
        )
        monkeypatch.setattr("time.sleep", lambda _: None)
        run_cp(flag, background=False)
        assert capsys.readouterr().err.count("transfer paused (INACTIVE)") == 1

    def test_keeps_polling_after_lost_connection(self, run_cp, monkeypatch, capsys):
        lost = globus_sdk.GlobusConnectionError("offline", OSError())
        polls = [lost, {"status": "ACTIVE"}, {"status": "SUCCEEDED"}]
        monkeypatch.setattr(CpTransferClient, "get_task", Mock(side_effect=polls))
        monkeypatch.setattr(
            CpTransferClient, "task_event_list", Mock(side_effect=lost), raising=False
        )
        monkeypatch.setattr("time.sleep", lambda _: None)
        run_cp(background=False)
        err = capsys.readouterr().err
        assert "error polling task status: offline" in err
        assert "done." in err

    @pytest.mark.parametrize("args", [[], ["-q"], ["--parsable"]])
    def test_interrupted_wait_gives_id(self, run_cp, monkeypatch, capsys, args):
        monkeypatch.setattr(
            CpTransferClient, "get_task", Mock(side_effect=KeyboardInterrupt)
        )
        with pytest.raises(SystemExit) as e:
            run_cp(*args, background=False)
        assert e.value.code == 130
        assert "transfer continues on Globus (ID: task-1)" in capsys.readouterr().err

    @pytest.mark.parametrize("args", [[], ["-q"], ["--parsable"]])
    def test_login_error_while_waiting_gives_id(
        self, run_cp, monkeypatch, capsys, args
    ):
        expired = api_error("invalid_grant", "expired", 400, globus_sdk.AuthAPIError)
        monkeypatch.setattr(CpTransferClient, "get_task", Mock(side_effect=expired))
        with pytest.raises(SystemExit) as e:
            run_cp(*args, background=False)
        assert e.value.code == 1
        err = capsys.readouterr().err
        assert "continues on Globus (ID: task-1)" in err
        assert "Globus login failed: expired" in err

    def test_failed_cancel_warns_with_id(self, run_cp, monkeypatch, capsys):
        lost = globus_sdk.GlobusConnectionError("offline", OSError())
        stubs = {
            "get_task": Mock(return_value={"status": "ACTIVE"}),
            "task_event_list": Mock(return_value={"DATA": [{"description": "bad"}]}),
            "cancel_task": Mock(side_effect=lost),
        }
        for name, stub in stubs.items():
            monkeypatch.setattr(CpTransferClient, name, stub, raising=False)
        with pytest.raises(SystemExit) as e:
            run_cp(background=False)
        assert e.value.code == 1
        err = capsys.readouterr().err
        assert "may still be running on Globus (ID: task-1): offline" in err

    @pytest.mark.parametrize(
        "error, code",
        [
            (globus_sdk.GlobusTimeoutError("timed out", OSError()), 1),
            (KeyboardInterrupt, 130),
        ],
    )
    def test_no_reply_to_submit(self, run_cp, monkeypatch, capsys, error, code):
        monkeypatch.setattr(
            CpTransferClient, "submit_transfer", Mock(side_effect=error)
        )
        with pytest.raises(SystemExit) as e:
            run_cp()
        assert e.value.code == code
        assert "may have been submitted" in capsys.readouterr().err

    def test_interrupted_before_submit(self, run_cp, monkeypatch, capsys):
        monkeypatch.setattr(globus, "login", Mock(side_effect=KeyboardInterrupt))
        with pytest.raises(SystemExit) as e:
            run_cp()
        assert e.value.code == 130
        assert "continues on Globus" not in capsys.readouterr().err

    def test_poll_warning_replaces_progress_line(self, run_cp, monkeypatch, capsys):
        lost = globus_sdk.GlobusConnectionError("offline", OSError())
        polls = [{"status": "INACTIVE"}, lost, {"status": "SUCCEEDED"}]
        monkeypatch.setattr(CpTransferClient, "get_task", Mock(side_effect=polls))
        monkeypatch.setattr("time.sleep", lambda _: None)
        monkeypatch.setattr("sys.stdout.isatty", lambda: True, raising=False)
        monkeypatch.setenv("NO_COLOR", "1")
        # Send logs to stdout too, to see both in the order a terminal would.
        monkeypatch.setattr("sys.stderr", sys.stdout)
        run_cp(background=False)
        before, _ = capsys.readouterr().out.split("[warning]")
        assert "Transfer paused" in before
        assert before.endswith(" \r")

    @pytest.mark.parametrize(
        "args, shown", [([], True), (["-q"], False), (["--parsable"], False)]
    )
    def test_progress_on_terminal(self, run_cp, monkeypatch, capsys, args, shown):
        monkeypatch.setattr("sys.stdout.isatty", lambda: True, raising=False)
        run_cp(*args, background=False)
        assert ("waiting for transfer" in capsys.readouterr().out) == shown

    def test_empty_dirs_created_before_submit(self, run_cp):
        tc = run_cp("--include", "/logs/run1.log", "--include", "/empty/x")
        assert f"{DST}/empty" in tc.existing
        (tx,) = tc.submitted
        assert [i["source_path"] for i in tx["DATA"]] == [f"{SRC}/logs/run1.log"]

    def test_nothing_matched_skips_submit(self, run_cp, capsys):
        tc = run_cp("--include", "/missing/x")
        assert DST in tc.existing
        assert tc.submitted == []
        out, err = capsys.readouterr()
        assert out == ""
        assert "no files match the filters" in err

    def test_dry_run_short_flag(self, run_cp, capsys):
        tc = run_cp("-n", "--include", "/PHerc000*/PGS/**")
        assert tc.submitted == []
        assert "Transfer items (0" in capsys.readouterr().out

    def test_dry_run_changes_nothing(self, run_cp, capsys):
        tc = run_cp("--dry-run", "--include", "/a/b/c.txt")
        assert tc.mkdirs == [] and tc.submitted == []
        out = capsys.readouterr().out
        assert f"[file] {SRC}/a/b/c.txt -> {DST}/a/b/c.txt" in out
        assert "Source directories listed: 3" in out

    def test_dry_run_files(self, run_cp, capsys):
        tc = run_cp("--dry-run-files", "--include", "*.json")
        assert tc.mkdirs == [] and tc.submitted == []
        assert capsys.readouterr().out.splitlines() == [
            "scans/scan01/meta.json",
            "scans/scan02/meta.json",
            "2 files, 20.0 B",
        ]

    def test_filters_on_file_source_fail(self, run_cp):
        with pytest.raises(SystemExit) as e:
            run_cp("--exclude", "*.tmp", src=f"{SRC}/README.md")
        assert e.value.code == 1

    def test_bad_rule_is_usage_error(self, run_cp):
        with pytest.raises(SystemExit) as e:
            run_cp("--filter", "oops")
        assert e.value.code == 2
