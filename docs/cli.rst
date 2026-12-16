Command-line reference
======================

``educelab-globus`` installs a single ``el-globus`` command with seven
subcommands: ``config``, ``listendpoints``, ``login``, ``copy``,
``listtransfers``, ``status`` and ``cancel``.
Run ``el-globus <command> --help`` for a summary of a subcommand's options.
``python -m educelab.globus`` works the same as ``el-globus``.

``--verbose``/``-v`` and ``--quiet``/``-q`` may be given before or after the
subcommand, e.g. ``el-globus -v copy ...`` or ``el-globus copy -v ...``.

.. deprecated:: 1.2.0
   The ``el-globus-config``, ``el-globus-login`` and ``el-globus-cp``
   commands still work, with the same options, but print a deprecation
   warning. They will be removed in 1.3.0. Use ``el-globus login`` and
   ``el-globus copy`` instead of ``el-globus-login`` and ``el-globus-cp``.
   Use ``el-globus listendpoints`` instead of ``el-globus-config``, and
   ``el-globus config`` instead of ``el-globus-config --edit``.

el-globus config
----------------

Open the interactive editor to add, edit, rename or delete endpoints. It
needs a terminal and exits with an error if stdin isn't one. Endpoints are
listed by name, and every save rewrites the config file sorted by name.

.. code-block:: shell

   el-globus config

el-globus config check
----------------------

Check the config file and print one line per problem. A file that isn't
valid TOML is instead reported as an error on stderr. Exits with status 1
if any problem remains, and 0 otherwise (including when there is no config
file).

.. code-block:: shell

   el-globus config check
   el-globus config check --fix

It reports:

- invalid TOML, or an entry that isn't a table of strings
- an endpoint with no ``uuid``, or one that isn't a UUID
- a UUID not written in the standard lowercase, hyphenated form
- unknown keys, which are often typos such as ``base_dir``
- a ``basedir`` with backslashes, which ``el-globus copy`` converts to a
  POSIX path (``C:\data`` becomes ``/C/data``)
- a ``basedir`` that isn't absolute
- two endpoints with the same UUID and ``basedir``
- endpoints that aren't sorted by name

Options
~~~~~~~

``--fix``
    Rewrite the file to fix the problems marked as fixable: it sorts the
    endpoints, rewrites UUIDs in standard form, and replaces a backslash
    ``basedir`` with the path ``el-globus copy`` already uses. Sorting and
    the ``basedir`` rewrite don't change what any command does; the UUID
    rewrite changes only how the UUID is written. Like the editor, the
    rewrite drops comments. Other problems need to be fixed by hand or with
    ``el-globus config``.

If an endpoint has no ``uuid``, the other commands that read the config exit
with an error naming it. ``el-globus config`` still opens, so the entry can
be fixed there.

el-globus listendpoints
-----------------------

Print the name of each configured endpoint followed by a colon, one per
line, sorted by name. This is the ``endpoint:`` prefix that
``el-globus copy`` takes. If there's no config file, nothing is printed to
stdout and a note saying where it looked is logged to stderr.

.. code-block:: shell

   el-globus listendpoints
   el-globus listendpoints --long

Options
~~~~~~~

``--long``
    Also print each endpoint's UUID and basedir.

el-globus login
---------------

Log into Globus and cache tokens for one or more endpoints.

.. code-block:: shell

   el-globus login
   el-globus login --endpoints lab-server archive
   el-globus login --force
   el-globus login --no-browser     # headless / SSH-friendly flow

Options
~~~~~~~

``--endpoints``, ``-e``
    Names or UUIDs of specific endpoints to authorize. Defaults to every
    endpoint in the configuration file.

``--force``, ``-f``
    Force a new login even if cached tokens look valid.

``--no-browser``
    Print the auth URL instead of opening a browser. Selected automatically
    when ``SSH_TTY`` or ``SSH_CONNECTION`` is set.

``--ignore-offline``
    Treat offline endpoints as a warning rather than a hard failure.

el-globus copy
--------------

Copy a file or directory between two configured endpoints.

.. code-block:: shell

   el-globus copy src-endpoint:/abs/path  dst-endpoint:/abs/path
   el-globus copy src-endpoint:rel/path   dst-endpoint:rel/path
   el-globus copy --sync-level mtime src:data/ dst:data/
   el-globus copy --verify src:data/ dst:data/
   el-globus copy --background src:data/ dst:data/

Paths may be absolute or relative to the endpoint's configured ``basedir``.
Missing destination directories, including parents, are created.

Once the transfer is submitted, its task ID is logged to stderr:
``transfer queued (ID: ...)``. The transfer runs on Globus, so it continues
even if ``el-globus copy`` is interrupted with Ctrl-C, which exits with status
130. If the connection drops, ``el-globus copy`` keeps trying until it's back,
with no time limit. Use the ID with
``el-globus status`` to see how it went, or ``el-globus cancel`` to stop it.

Options
~~~~~~~

``--label LABEL``
    Custom transfer label shown in the Globus UI.

``--background``, ``-b``
    Submit the transfer and exit immediately. Otherwise, the command polls
    until the transfer completes and reports progress.

``--parsable``
    Print only the task ID to stdout, for use in scripts. It is printed as
    soon as the transfer is submitted, with or without ``--background``, and
    replaces the ``transfer queued`` message and the progress display. Other
    messages still go to stderr; add ``--quiet`` to hide all but warnings and
    errors. Nothing is printed if there was nothing to transfer.

``--sync-level {exists,size,mtime,checksum}``
    Only transfer files whose destination does not match the source under
    the chosen comparison. By default, every file is transferred
    unconditionally.

``--verify``
    Enable checksum verification on the transfer.

``--notify-success`` / ``--no-notify-success``
    Send (or suppress) the success notification email. Default: suppress.

``--notify-failed`` / ``--no-notify-failed``
    Send (or suppress) the failure notification email. Default: send.

``--notify-inactive`` / ``--no-notify-inactive``
    Send (or suppress) the "inactive" notification email. Default: send.

``--dry-run``, ``-n``
    Log in, list the source as far as the filters need, and print the
    transfer plan: Globus filter rules, directories to create and transfer
    items. Nothing is created or submitted. Lists are shortened unless
    ``--verbose`` is given.

``--dry-run-files``
    Print every source file the filters include, followed by a count and
    total size, then exit. This lists the whole filtered source tree, which
    can be slow for large directories.

Filtering
~~~~~~~~~

When the source is a directory, ``el-globus copy`` accepts `rclone's filter
flags <https://rclone.org/filtering/>`_, with the same rule syntax and
meaning:

.. code-block:: shell

   # skip a commonly named file everywhere
   el-globus copy --exclude intermediate.tar.gz src:data/ dst:data/

   # copy two subdirectories, without any intermediate.tar.gz files
   el-globus copy --filter '- intermediate.tar.gz' \
                  --filter '+ /scan01/**' --filter '+ /scan02/**' \
                  --filter '- **' src:data/ dst:data/

   # check what would be copied first
   el-globus copy --dry-run-files --include '*.tif' src:data/ dst:data/

``--filter RULE``, ``--filter-from FILE``
    Add a ``+ glob`` (include), ``- glob`` (exclude) or ``!`` (clear) rule.

``--include GLOB``, ``--include-from FILE``
    Include matching files. Anything not included is excluded.

``--exclude GLOB``, ``--exclude-from FILE``
    Exclude matching files.

``--files-from FILE``
    Copy only the listed files (paths relative to the source). It can't be
    combined with other filter flags.

``-from`` files take one entry per line, and ``-`` reads from stdin (for at
most one ``-from`` flag). Blank lines and lines starting with ``#`` or ``;``
are ignored. Each flag can be repeated.

Patterns are matched against paths relative to the source directory, so a
leading ``/`` anchors a pattern there. Rules are checked in order and the
first match wins. As in rclone, the flags are applied in a fixed order no
matter how they appear on the command line: ``--include``, ``--exclude``,
then ``--filter`` rules. Using ``--filter`` alone is clearest. Filters
cannot be used when the source is a single file.

A rule ending in ``/`` (``+ PGS/``) only matches directories, and only
ones the walk reaches: it doesn't make parent directories get walked, and
``- *`` excludes every directory. To copy whole subdirectories, include
their contents instead, e.g. ``--include '/PHerc*/PGS/**'``.

Basename-only rules such as ``- *.tmp`` or ``- cache/`` are passed to
Globus and need no listing. Rules that depend on the path, like
``+ /scan01/**``, make ``el-globus copy`` list the source only as deep as
needed to resolve them. A single transfer task is submitted either way.
The log says which rules required listing; ``--dry-run`` shows the plan.

Differences from rclone:

- Every directory the filters walk into is created on the destination, even
  if none of its files are included. rclone skips empty directories.
- A negated character class such as ``[^a]`` never matches ``/``.
- ``{{regex}}`` sections use Python's regular expressions instead of Go's.
- ``--ignore-case``, ``--min-size``/``--max-size``,
  ``--min-age``/``--max-age``, ``--max-depth`` and ``--exclude-if-present``
  are not supported yet.

el-globus listtransfers
-----------------------

List your transfers that haven't finished, oldest first, one per line. This
includes transfers started elsewhere, such as in the Globus web app. If there
are none, nothing is printed to stdout and a note is logged to stderr.

.. code-block:: shell

   el-globus listtransfers

Each line shows:

- the task ID, which ``el-globus status`` and ``el-globus cancel`` take
- the status: ``ACTIVE``, or ``INACTIVE`` if the transfer is stalled until you
  act, e.g. by logging in again. Any further detail from Globus follows in
  parentheses, such as ``ACTIVE (Queued)`` or ``ACTIVE (PERMISSION_DENIED)``.
- files done out of files found so far, counting files skipped by
  ``--sync-level`` as done
- the amount of data transferred and the average speed
- the source and destination endpoints
- the label

Endpoints are shown by their configured name. An endpoint that isn't in the
config file, or that has several names there, is shown by its Globus display
name. Source and destination paths aren't shown because Globus doesn't report
them for transfers started by ``el-globus copy``; use ``--label`` to tell
transfers apart.

el-globus status
----------------

Show the status of one transfer by task ID, whether or not it has finished.
Get the ID from ``el-globus copy`` or ``el-globus listtransfers``.

.. code-block:: shell

   el-globus status 5a6f1c9e-0d0b-4c55-9f0e-2f6f6f0b7c11

The status is ``ACTIVE`` or ``INACTIVE`` as in ``el-globus listtransfers``, or
``SUCCEEDED`` or ``FAILED`` once the transfer has finished. A canceled transfer
is shown as ``FAILED (CANCELED)``. The command exits with status 0 whenever the
lookup works, even if the transfer failed.

el-globus cancel
----------------

Cancel one or more active transfers by task ID. Get the ID from
``el-globus copy`` or ``el-globus listtransfers``.

.. code-block:: shell

   el-globus cancel 5a6f1c9e-0d0b-4c55-9f0e-2f6f6f0b7c11

   # start a transfer, then cancel it
   id=$(el-globus copy --background --parsable src:data/ dst:data/)
   el-globus cancel "$id"

Files already copied stay at the destination. A transfer that has already
finished is left alone, with a warning. If a transfer can't be canceled, the
rest are still tried and the command exits with status 1.
