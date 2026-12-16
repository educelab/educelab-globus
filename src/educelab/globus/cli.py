"""The ``el-globus`` command and its subcommands."""

import argparse
from importlib import import_module

from educelab.globus._cli import add_log_arguments, run_command, setup_logging

# (name, help, module, add_arguments attr or None, run attr). Modules are
# named because the package re-exports a login() function that shadows the
# login submodule as an attribute.
_COMMANDS = (
    (
        "config",
        "Interactively edit endpoints, or check the config file",
        "educelab.globus.config",
        "add_arguments",
        "run",
    ),
    (
        "listendpoints",
        "List configured endpoints",
        "educelab.globus.config",
        "add_list_arguments",
        "run_list",
    ),
    (
        "login",
        "Log in to Globus and cache tokens for endpoints",
        "educelab.globus.login",
        "add_arguments",
        "run",
    ),
    (
        "copy",
        "Copy a file or directory between endpoints",
        "educelab.globus.cp.main",
        "add_arguments",
        "run",
    ),
    (
        "listtransfers",
        "List your active transfers",
        "educelab.globus.transfers",
        None,
        "run_list",
    ),
    (
        "status",
        "Show the status of a transfer, including a finished one",
        "educelab.globus.transfers",
        "add_status_arguments",
        "run_status",
    ),
    (
        "cancel",
        "Cancel active transfers",
        "educelab.globus.transfers",
        "add_cancel_arguments",
        "run_cancel",
    ),
)


def build_parser():
    parser = argparse.ArgumentParser(
        prog="el-globus",
        description="EduceLab tools for Globus endpoints and transfers.",
    )
    add_log_arguments(parser)
    subparsers = parser.add_subparsers(
        title="commands", metavar="<command>", dest="command", required=True
    )
    for name, help_text, module_name, add_attr, run_attr in _COMMANDS:
        module = import_module(module_name)
        sub = subparsers.add_parser(name, help=help_text, description=help_text)
        if add_attr:
            getattr(module, add_attr)(sub)
        add_log_arguments(sub, suppress_defaults=True)
        sub.set_defaults(_run=getattr(module, run_attr), _parser=sub)
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    # Each parser level has its own exclusive group, so check across levels.
    if args.verbose and args.quiet:
        parser.error("--verbose and --quiet cannot be used together")
    setup_logging(verbose=args.verbose, quiet=args.quiet)
    run_command(args._run, args, args._parser)


if __name__ == "__main__":
    main()
