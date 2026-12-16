import argparse
import json
import logging
import shutil
import sys
import time
from datetime import UTC
from datetime import datetime as dt
from pathlib import PurePosixPath, PureWindowsPath

import globus_sdk

from educelab import globus
from educelab.globus._cli import REQUEST_ERRORS, request_error_text, run_legacy
from educelab.globus.cp.filters import Filter, FilterError, add_filter_arguments
from educelab.globus.cp.plan import Plan, build_plan, format_plan, mkdir_p, walk_files

# INACTIVE tasks are stalled, not finished, e.g. waiting for a new login.
_UNFINISHED = ("ACTIVE", "INACTIVE")


def to_posix_path(path):
    if "\\" in path:
        path = PureWindowsPath(path)
    else:
        return PurePosixPath(path)

    parts = [p.replace("\\", "") for p in path.parts]

    if ":" in parts[0]:
        parts[0] = "/" + parts[0].replace(":", "")

    return PurePosixPath(*parts)


def resolve_path(endpoint, path_str):
    """Resolve a user-supplied path string against the endpoint's basedir."""
    basedir = endpoint.get("basedir", "")
    if not path_str:
        if not basedir:
            raise ValueError("no path provided and endpoint has no basedir configured")
        return str(to_posix_path(basedir))
    path = to_posix_path(path_str)
    if path.is_absolute():
        return str(path)
    if not basedir:
        raise ValueError(
            f"relative path {path_str!r} requires endpoint basedir to be configured"
        )
    return str(to_posix_path(basedir) / path)


def _fmt_bytes(n):
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(n) < 1024:
            return f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} PB"


def _print_progress(task_info):
    status = task_info.get("status", "ACTIVE")
    files_done = task_info.get("files_transferred") or 0
    files_total = task_info.get("files") or 0
    transferred = task_info.get("bytes_transferred") or 0
    speed = task_info.get("effective_bytes_per_second") or 0

    if status == "INACTIVE":
        line = "Transfer paused (INACTIVE) — check Globus Web App for details"
    elif files_total == 0:
        line = "Queued, waiting for transfer to start..."
    else:
        line = (
            f"{files_done}/{files_total} files  "
            f"{_fmt_bytes(transferred)} transferred  "
            f"{_fmt_bytes(speed)}/s"
        )

    cols = shutil.get_terminal_size().columns
    print(f"\r{line:<{cols}}", end="", flush=True)


def _clear_progress():
    """Blank the progress line so a log message can take its place."""
    cols = shutil.get_terminal_size().columns
    print(f"\r{'':<{cols}}\r", end="", flush=True)


def _wait(tc, task_id, use_progress):
    """Poll a transfer until it finishes, exiting 1 if it fails."""
    logger = logging.getLogger(__name__)
    was_inactive = False
    while True:
        try:
            task_info = tc.get_task(task_id)
        except REQUEST_ERRORS as e:
            if use_progress:
                _clear_progress()
            logger.warning(f"error polling task status: {request_error_text(e)}")
            time.sleep(5)
            continue

        if task_info["status"] == "ACTIVE":
            try:
                task_events = tc.task_event_list(
                    task_id, query_params={"filter": "is_error:1"}
                )["DATA"]
            except REQUEST_ERRORS as e:
                logger.debug(f"error fetching task events: {request_error_text(e)}")
                task_events = []

            if task_events:
                if use_progress:
                    print(flush=True)
                logger.debug(task_events)
                ev = task_events[0]
                err_desc = ev.get("description", "unknown error")
                err_path = ""
                try:
                    details = json.loads(ev.get("details", "{}"))
                    path = details["context"][0].get("path")
                    if path:
                        err_path = f": '{path}'"
                except (json.JSONDecodeError, KeyError, IndexError, TypeError):
                    pass
                logger.error(f"transfer failed. {err_desc}{err_path}")
                try:
                    tc.cancel_task(task_id)
                except REQUEST_ERRORS as e:
                    logger.warning(
                        f"could not cancel the transfer, so it may still be running "
                        f"on Globus (ID: {task_id}): {request_error_text(e)}"
                    )
                sys.exit(1)

        inactive = task_info["status"] == "INACTIVE"
        if use_progress:
            _print_progress(task_info)
        elif inactive and not was_inactive:
            logger.warning(
                f"transfer paused (INACTIVE), check the Globus web app: {task_id}"
            )
        was_inactive = inactive

        if task_info["status"] not in _UNFINISHED:
            break

        time.sleep(5)

    if use_progress:
        print(flush=True)
    if task_info["status"] == "FAILED":
        fatal = task_info.get("fatal_error") or {}
        err_desc = fatal.get("description", "unknown error")
        logger.error(f"transfer task failed: {err_desc}")
        sys.exit(1)
    logger.info("done.")


def add_arguments(parser):
    parser.add_argument(
        "src",
        metavar="endpoint:path",
        help="Source in endpoint-name:/abs/path or endpoint-name:rel/path format",
    )
    parser.add_argument(
        "dst",
        metavar="endpoint:path",
        help="Destination in endpoint-name:/abs/path or endpoint-name:rel/path format",
    )
    parser.add_argument("--label", help="Transfer label shown in the Globus UI")

    tx_opts = parser.add_argument_group("transfer options")
    tx_opts.add_argument(
        "--background",
        "-b",
        action="store_true",
        help="Background mode: Exit immediately after submitting the transfer task",
    )
    tx_opts.add_argument(
        "--parsable",
        action="store_true",
        help="Print only the task ID to stdout once the transfer is submitted",
    )
    tx_opts.add_argument(
        "--notify-success",
        default=False,
        action=argparse.BooleanOptionalAction,
        help="Send a notification e-mail when the transfer completes successfully",
    )
    tx_opts.add_argument(
        "--notify-failed",
        default=True,
        action=argparse.BooleanOptionalAction,
        help="Send a notification e-mail when the transfer fails",
    )
    tx_opts.add_argument(
        "--notify-inactive",
        default=True,
        action=argparse.BooleanOptionalAction,
        help="Send a notification e-mail when the transfer enters an inactive state",
    )
    tx_opts.add_argument(
        "--verify",
        default=False,
        action="store_true",
        help="Enable checksum verification on transfer",
    )
    tx_opts.add_argument(
        "--sync-level",
        choices=("exists", "size", "mtime", "checksum"),
        help="Only transfer files where the destination does "
        "not match the source: exists (dst missing), "
        "size (size differs), mtime (dst older than "
        "src), checksum (checksums differ). Default: "
        "transfer all files unconditionally",
    )
    add_filter_arguments(parser)
    dry_opts = parser.add_mutually_exclusive_group()
    dry_opts.add_argument(
        "--dry-run",
        "-n",
        action="store_true",
        help="Print the transfer plan (Globus filter rules, "
        "directories to create, transfer items) and "
        "exit without changing anything",
    )
    dry_opts.add_argument(
        "--dry-run-files",
        action="store_true",
        help="List every source file the filters include, "
        "with a count and total size, and exit. Lists "
        "the whole filtered source tree",
    )


def run(args, parser):
    logger = logging.getLogger(__name__)

    try:
        filt = Filter.from_args(args)
    except FilterError as e:
        parser.error(str(e))

    valid_endpoints = globus.endpoint_names()

    def parse_ep_path(arg, label):
        if ":" not in arg:
            parser.error(f"{label}: expected 'endpoint-name:path' format, got '{arg}'")
        name, _, path_str = arg.partition(":")
        if name not in valid_endpoints:
            parser.error(
                f"{label}: unknown endpoint '{name}', "
                f"choose from: {', '.join(valid_endpoints)}"
            )
        return name, path_str

    src_name, src_path_str = parse_ep_path(args.src, "src")
    dst_name, dst_path_str = parse_ep_path(args.dst, "dst")

    src = globus.get_endpoint(src_name)
    dst = globus.get_endpoint(dst_name)
    logger.info(f"source endpoint: {src_name}, destination endpoint: {dst_name}")

    try:
        src_path = resolve_path(src, src_path_str)
        dst_path = resolve_path(dst, dst_path_str)
    except ValueError as e:
        parser.error(str(e))

    # login
    uuids = [src["uuid"], dst["uuid"]]
    logger.debug(f"logging in to Globus endpoints: {', '.join(uuids)}")
    try:
        tc = globus.login(uuids)
    except RuntimeError as e:
        logger.error(str(e))
        sys.exit(1)
    except globus_sdk.TransferAPIError as e:
        logger.error(f"Globus API error during login: {e.message}")
        sys.exit(1)

    # stat source to determine file vs directory
    try:
        stat = tc.operation_stat(src["uuid"], src_path)
    except globus_sdk.TransferAPIError as e:
        if e.http_status == 404:
            logger.error(f"source path not found: {src_path}")
        elif e.http_status == 403:
            logger.error(f"permission denied reading source: {src_path}")
        else:
            logger.error(f"error accessing source path: {e.message}")
        sys.exit(1)
    recursive = stat.get("type") == "dir"
    if filt.active and not recursive:
        logger.error(f"filters require a directory source: {src_path}")
        sys.exit(1)

    if args.dry_run_files:
        try:
            files = (
                walk_files(tc, src["uuid"], src_path, filt)
                if recursive
                else [(PurePosixPath(src_path).name, stat.get("size") or 0)]
            )
        except globus_sdk.TransferAPIError as e:
            logger.error(f"error listing source: {e.message}")
            sys.exit(1)
        for path, _ in files:
            print(path)
        print(f"{len(files)} files, {_fmt_bytes(sum(size for _, size in files))}")
        return

    # work out transfer items and the destination directories they need
    if recursive:
        if filt.active:
            logger.info("planning filtered transfer...")
        try:
            plan = build_plan(tc, src["uuid"], src_path, dst_path, filt)
        except globus_sdk.TransferAPIError as e:
            logger.error(f"error listing source: {e.message}")
            sys.exit(1)
    else:
        plan = Plan(items=[(src_path, dst_path, False)])

    if not plan.items:
        logger.warning("no files match the filters; check them with --dry-run-files")
    if args.dry_run:
        print(format_plan(plan, limit=None if args.verbose else 20))
        return

    try:
        mkdir_p(tc, dst["uuid"], plan.mkdirs)
    except globus_sdk.TransferAPIError as e:
        logger.error(f"failed to create destination directory: {e.message}")
        sys.exit(1)
    if not plan.items:
        logger.info(
            f"created {len(plan.mkdirs)} empty directories; nothing to transfer"
        )
        return

    # build the transfer task
    label = args.label
    if args.label is None:
        now = dt.now(tz=UTC)
        now_str = now.strftime("%m/%d/%Y, %H:%M:%S")
        label = f"Pipeline transfer ({now_str})"
    logger.info(f"building transfer task: {label}")
    tx = globus_sdk.TransferData(
        source_endpoint=src["uuid"],
        destination_endpoint=dst["uuid"],
        label=label,
        sync_level=args.sync_level,
        notify_on_succeeded=args.notify_success,
        notify_on_failed=args.notify_failed,
        notify_on_inactive=args.notify_inactive,
        verify_checksum=args.verify,
    )

    logger.debug(
        f"{src_path} -> {dst_path} (recursive: {recursive}, "
        f"{len(plan.items)} items, "
        f"{len(plan.filter_rules)} filter rules)"
    )
    plan.add_to_transfer(tx)

    # queue the transfer task
    logger.info("submitting transfer task...")
    try:
        task = tc.submit_transfer(tx)
    except globus_sdk.TransferAPIError as e:
        logger.error(
            f"failed to submit transfer task ({len(plan.items)} items): {e.message}"
        )
        if plan.walk_reasons:
            logger.error(
                f"files were listed individually because of: "
                f"{', '.join(plan.walk_reasons)}; check the plan "
                f"with --dry-run"
            )
        sys.exit(1)
    except (globus_sdk.NetworkError, KeyboardInterrupt):
        # Globus may have accepted the task even though no reply arrived.
        logger.warning(
            "the transfer may have been submitted; check 'el-globus listtransfers'"
        )
        raise
    task_id = task["task_id"]
    if args.parsable:
        # Flush so the ID isn't lost if this process dies while waiting.
        print(task_id, flush=True)
    else:
        logger.info(f"transfer queued (ID: {task_id})")

    if args.background:
        return

    # wait for completion
    logger.info("waiting for transfer to complete...")
    use_progress = sys.stdout.isatty() and not (args.quiet or args.parsable)
    try:
        _wait(tc, task_id, use_progress)
    except KeyboardInterrupt:
        if use_progress:
            print(flush=True)
        logger.warning(
            f"stopped waiting, but the transfer continues on Globus (ID: {task_id})"
        )
        sys.exit(130)
    except globus_sdk.GlobusError:
        # e.g. the saved login expired; run_command() reports the error itself
        if use_progress:
            print(flush=True)
        logger.warning(
            f"can't check the transfer, but it continues on Globus (ID: {task_id})"
        )
        raise


def main():
    run_legacy("el-globus-cp", "use 'el-globus copy' instead", add_arguments, run)


if __name__ == "__main__":
    main()
