import argparse
import logging
import sys
from contextlib import redirect_stdout
from datetime import UTC, datetime
from uuid import UUID

import globus_sdk

from educelab import globus
from educelab.globus.cp.main import _REQUEST_ERRORS, _fmt_bytes

# INACTIVE tasks are stalled, not finished, e.g. waiting for a new login.
_UNFINISHED = ("ACTIVE", "INACTIVE")


def active_transfers(tc):
    """Return the user's unfinished transfer tasks, oldest first.

    Parameters
    ----------
    tc : globus_sdk.TransferClient
        An authorized transfer client, e.g. from ``login()``.

    Returns
    -------
    list of dict
        Globus task documents. Includes transfers started outside this
        package, such as from the Globus web app.
    """
    pages = tc.paginated.task_list(
        filter={"type": "TRANSFER", "status": _UNFINISHED},
        orderby="request_time ASC",
    )
    return list(pages.items())


def _configured_names():
    """Map endpoint UUIDs to config names, leaving out UUIDs with several."""
    names = {}
    for name, entry in globus.endpoints().items():
        names.setdefault(entry["uuid"].lower(), []).append(name)
    return {uuid: found[0] for uuid, found in names.items() if len(found) == 1}


def _endpoint_label(task, side, names):
    uuid = task.get(f"{side}_endpoint_id") or ""
    return (
        names.get(uuid.lower())
        or task.get(f"{side}_endpoint_display_name")
        or uuid
        or "(unknown)"
    )


def _status(task):
    if task.get("is_paused"):
        return f"{task['status']} (PAUSED)"
    detail = (task.get("fatal_error") or {}).get("code") or task.get("nice_status")
    if detail and detail != "OK":
        return f"{task['status']} ({detail})"
    return task["status"]


def _route(task, names):
    src = _endpoint_label(task, "source", names)
    dst = _endpoint_label(task, "destination", names)
    return f"{src} -> {dst}"


def _files(task):
    done = (task.get("files_transferred") or 0) + (task.get("files_skipped") or 0)
    return f"{done}/{task.get('files') or 0}"


def _size(task):
    return _fmt_bytes(task.get("bytes_transferred") or 0)


def _speed(task):
    return f"{_fmt_bytes(task.get('effective_bytes_per_second') or 0)}/s"


def _time(val):
    return f"{datetime.fromisoformat(val).astimezone(UTC):%Y-%m-%d %H:%M:%S} UTC"


def _row(task, names):
    return (
        task["task_id"],
        _status(task),
        f"{_files(task)} files",
        _size(task),
        _speed(task),
        _route(task, names),
        task.get("label") or "",
    )


def format_transfers(tasks, names):
    """Format task documents as aligned columns, one line per task.

    ``names`` maps endpoint UUIDs to the names to show for them.
    """
    rows = [_row(task, names) for task in tasks]
    widths = [max(map(len, col)) for col in zip(*rows, strict=True)]
    return "\n".join(
        "  ".join(f"{val:<{w}}" for val, w in zip(row, widths, strict=True)).rstrip()
        for row in rows
    )


def format_status(task, names):
    """Format one task document as labeled lines, leaving out empty fields.

    ``names`` maps endpoint UUIDs to the names to show for them.
    """
    files = _files(task)
    if task.get("files_skipped"):
        files += f" ({task['files_skipped']} skipped)"
    fatal = task.get("fatal_error") or {}
    fields = {
        "ID": task["task_id"],
        "Label": task.get("label"),
        "Status": _status(task),
        "Details": fatal.get("description")
        or task.get("nice_status_short_description"),
        "Endpoints": _route(task, names),
        "Files": files,
        "Transferred": f"{_size(task)} ({_speed(task)})",
        "Submitted": task.get("request_time") and _time(task["request_time"]),
        "Finished": task.get("completion_time") and _time(task["completion_time"]),
    }
    return "\n".join(f"{key + ':':<13}{val}" for key, val in fields.items() if val)


def _task_id(val):
    """Argparse type: a task ID in standard UUID form."""
    try:
        return str(UUID(val))
    except ValueError:
        raise argparse.ArgumentTypeError(f"{val!r} is not a task ID") from None


def _login():
    """Log in without probing any endpoints, since they may be offline."""
    # Keep login prompts out of the results on stdout.
    with redirect_stdout(sys.stderr):
        return globus.login([])


def _print(text):
    """Print text, replacing characters that stdout can't encode."""
    encoding = sys.stdout.encoding or "utf-8"
    print(text.encode(encoding, "replace").decode(encoding))


def _exit_auth_error(err):
    logging.getLogger(__name__).error(
        f"Globus login failed: {err.message} (try 'el-globus login --force')"
    )
    sys.exit(1)


def run_list(args, parser):
    """``el-globus listtransfers``: print the user's unfinished transfers."""
    logger = logging.getLogger(__name__)
    names = _configured_names()
    try:
        tasks = active_transfers(_login())
    except globus_sdk.AuthAPIError as e:
        _exit_auth_error(e)
    except _REQUEST_ERRORS as e:
        logger.error(f"error listing transfers: {e.message}")
        sys.exit(1)

    if not tasks:
        logger.info("no active transfers")
        return
    _print(format_transfers(tasks, names))


def add_status_arguments(parser):
    parser.add_argument(
        "task_id",
        type=_task_id,
        metavar="task-id",
        help="Task ID, as printed by 'copy' or 'listtransfers'",
    )


def run_status(args, parser):
    """``el-globus status``: print one task's status, finished or not."""
    names = _configured_names()
    try:
        task = _login().get_task(args.task_id)
    except globus_sdk.AuthAPIError as e:
        _exit_auth_error(e)
    except _REQUEST_ERRORS as e:
        logging.getLogger(__name__).error(f"error looking up transfer: {e.message}")
        sys.exit(1)
    _print(format_status(task, names))


def add_cancel_arguments(parser):
    parser.add_argument(
        "task_ids",
        nargs="+",
        type=_task_id,
        metavar="task-id",
        help="Task ID, as printed by 'copy' or 'listtransfers'",
    )


def run_cancel(args, parser):
    """``el-globus cancel``: cancel tasks by ID; exit 1 if any request fails."""
    logger = logging.getLogger(__name__)
    failed = False
    try:
        tc = _login()
        for task_id in args.task_ids:
            try:
                code = tc.cancel_task(task_id)["code"]
            except _REQUEST_ERRORS as e:
                logger.error(f"failed to cancel {task_id}: {e.message}")
                failed = True
                continue
            if code == "TaskComplete":
                logger.warning(f"already finished: {task_id}")
            elif code == "CancelAccepted":
                logger.info(f"cancel requested, may take a moment: {task_id}")
            else:
                logger.info(f"canceled: {task_id}")
    except globus_sdk.AuthAPIError as e:
        _exit_auth_error(e)
    except globus_sdk.NetworkError as e:
        logger.error(f"Globus login failed: {e.message}")
        sys.exit(1)
    if failed:
        sys.exit(1)
