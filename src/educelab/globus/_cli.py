import argparse
import logging
import os
import sys

import globus_sdk
from globus_sdk.login_flows import CommandLineLoginFlowEOFError, LocalServerLoginError
from globus_sdk.token_storage import TokenValidationError

# Failed requests: an error from Globus, or no response at all.
REQUEST_ERRORS = (globus_sdk.TransferAPIError, globus_sdk.NetworkError)

# Logins that didn't finish: no terminal, access denied or a different identity.
_LOGIN_ERRORS = (
    CommandLineLoginFlowEOFError,
    LocalServerLoginError,
    TokenValidationError,
)

_LEVEL_COLORS = {
    logging.DEBUG: "\033[36m",  # cyan
    logging.INFO: "",  # default
    logging.WARNING: "\033[33m",  # yellow
    logging.ERROR: "\033[31m",  # red
    logging.CRITICAL: "\033[31m",  # red
}
_RESET = "\033[0m"
# Width of the longest bracketed level name we render: '[warning]' = 9 chars.
_LABEL_WIDTH = 9


def request_error_text(err):
    """Return a short description of one of the ``REQUEST_ERRORS``."""
    # NetworkError has no message attribute before globus-sdk 4.10.
    return getattr(err, "message", None) or str(err)


def _use_color(stream):
    if os.environ.get("NO_COLOR"):
        return False
    return hasattr(stream, "isatty") and stream.isatty()


class _CLIFormatter(logging.Formatter):
    def __init__(self, color):
        super().__init__()
        self.color = color

    def format(self, record):
        label = f"[{record.levelname.lower()}]".ljust(_LABEL_WIDTH)
        if self.color:
            ansi = _LEVEL_COLORS.get(record.levelno, "")
            if ansi:
                label = f"{ansi}{label}{_RESET}"
        msg = record.getMessage()
        if record.exc_info:
            msg = f"{msg}\n{self.formatException(record.exc_info)}"
        return f"{label} {msg}"


def setup_logging(verbose=False, quiet=False):
    """Configure stderr logging for the CLI entry points.

    verbose -> DEBUG, quiet -> WARNING, otherwise INFO. verbose wins if both
    are set. Idempotent: replaces any existing handlers on the
    educelab.globus logger so repeated calls (e.g. tests) don't duplicate
    output.
    """
    if verbose:
        level = logging.DEBUG
    elif quiet:
        level = logging.WARNING
    else:
        level = logging.INFO
    handler = logging.StreamHandler(sys.stderr)
    handler.setFormatter(_CLIFormatter(color=_use_color(sys.stderr)))

    root = logging.getLogger("educelab.globus")
    for h in list(root.handlers):
        root.removeHandler(h)
    root.addHandler(handler)
    root.setLevel(level)
    root.propagate = False


def add_log_arguments(parser, suppress_defaults=False):
    """Add the mutually exclusive ``--verbose``/``--quiet`` flags.

    With ``suppress_defaults``, the flags only set attributes when given, so a
    subcommand's copy doesn't overwrite the same flags on the parent parser.
    """
    kw = {"default": argparse.SUPPRESS} if suppress_defaults else {}
    group = parser.add_mutually_exclusive_group()
    group.add_argument(
        "--verbose", "-v", action="store_true", help="Enable debug logging", **kw
    )
    group.add_argument(
        "--quiet", "-q", action="store_true", help="Only log warnings and errors", **kw
    )
    return group


def run_legacy(prog, hint, add_arguments, run):
    """Run a deprecated ``el-globus-*`` script, warning users to switch.

    ``hint`` finishes the warning, e.g. "use 'el-globus copy' instead".
    """
    # Warn before parsing so --help and usage errors also show it.
    setup_logging()
    logging.getLogger(__name__).warning(
        f"'{prog}' is deprecated and will be removed in 1.3.0; {hint}"
    )
    parser = argparse.ArgumentParser(prog=prog)
    add_arguments(parser)
    add_log_arguments(parser)
    args = parser.parse_args()
    setup_logging(verbose=args.verbose, quiet=args.quiet)
    run_command(run, args, parser)


def run_command(run, args, parser):
    """Call a subcommand's ``run``, exiting 1 with a message on a config,
    login or connection error, and 130 on Ctrl-C."""
    from educelab.globus.config import ConfigError

    try:
        run(args, parser)
        return
    except ConfigError as e:
        msg = str(e)
    except globus_sdk.AuthAPIError as e:
        msg = f"Globus login failed: {e.message} (try 'el-globus login --force')"
    except _LOGIN_ERRORS as e:
        msg = f"Globus login failed: {e}"
    except globus_sdk.NetworkError as e:
        msg = f"could not reach Globus: {request_error_text(e)}"
    except KeyboardInterrupt:
        sys.exit(130)
    logging.getLogger("educelab.globus").error(msg)
    sys.exit(1)
