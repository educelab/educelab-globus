import difflib
import json as _json
import logging
import string
import sys
import uuid as _uuid
from functools import lru_cache
from pathlib import Path
from typing import List, Dict

from educelab.globus._cli import (add_log_arguments as _add_log_arguments,
                                  run_legacy as _run_legacy)

_cfg_path = Path.home() / '.globuscp' / 'config.toml'
_KNOWN_KEYS = ('uuid', 'basedir')
_BARE_KEY_CHARS = frozenset(string.ascii_letters + string.digits + '-_')


class ConfigError(Exception):
    """The config file can't be parsed or has an endpoint that can't be used."""


def has_config() -> bool:
    """Return True if the user has a config file at ``~/.globuscp/config.toml``."""
    return _cfg_path.exists()


def _parse_toml():
    """Parse the config file. Raises ConfigError if it isn't valid TOML."""
    logger = logging.getLogger('educelab.globus')
    if sys.version_info >= (3, 11):
        logger.debug('config backend: tomllib')
        import tomllib
    else:
        logger.debug('config backend: tomli')
        import tomli as tomllib

    with _cfg_path.open('rb') as f:
        try:
            return tomllib.load(f)
        except tomllib.TOMLDecodeError as e:
            raise ConfigError(f'{_cfg_path}: invalid TOML: {e}') from None


def _structure_errors(cfg: Dict) -> List[str]:
    """Problems that stop the file being treated as endpoint tables of strings."""
    errors = []
    for name, entry in cfg.items():
        if not isinstance(entry, dict):
            errors.append(f'{name}: not a table')
            continue
        for key, val in entry.items():
            if not isinstance(val, str):
                errors.append(f'{name}: {key} is not a string')
    return errors


def _entry_errors(cfg: Dict) -> List[str]:
    """Problems that make an endpoint unusable (assumes a valid structure)."""
    return [f'{name}: no uuid' for name, entry in cfg.items()
            if not entry.get('uuid')]


def _raise_errors(errors: List[str]) -> None:
    if errors:
        raise ConfigError(f'{_cfg_path}: ' + '; '.join(errors)
                          + " (run 'el-globus config check' for details)")


@lru_cache(maxsize=2)
def _read_config() -> Dict:
    """Load the config without checking that each endpoint has a uuid.

    The editor uses this so it can open, and fix, a file with an incomplete
    entry. Raises ConfigError if the file isn't a set of tables of strings.
    """
    if not has_config():
        return {}
    cfg = _parse_toml()
    _raise_errors(_structure_errors(cfg))
    return cfg


def _load_config() -> Dict:
    """Load the config, sorted by name. Raises ConfigError for a bad entry."""
    cfg = _read_config()
    _raise_errors(_entry_errors(cfg))
    return {name: cfg[name] for name in sorted(cfg)}


def endpoints() -> Dict:
    """Return all configured endpoints keyed by name, sorted by name.

    Each value is a dict containing at least ``uuid`` and optionally
    ``basedir``. An empty dict is returned if no config file exists.
    Raises :class:`ConfigError` if the file is invalid or an endpoint has
    no ``uuid``. The other accessors below do the same.
    """
    return _load_config()


def endpoint_names() -> List[str]:
    """Return the list of configured endpoint names."""
    cfg = _load_config()
    return list(cfg.keys())


def endpoint_uuids() -> List[str]:
    """Return the list of UUIDs for all configured endpoints."""
    cfg = _load_config()
    return [c['uuid'] for c in cfg.values()]


def get_endpoint(key: str):
    """Return the config entry for the named endpoint, or ``None`` if missing.

    Parameters
    ----------
    key : str
        The endpoint name as it appears in the config file.

    Returns
    -------
    dict or None
        A dict with at least a ``uuid`` key (and optionally ``basedir``), or
        ``None`` if no endpoint with that name is configured.
    """
    cfg = _load_config()
    return cfg.get(key, None)


def _toml_key(name: str) -> str:
    """Return a TOML-safe table key: bare if possible, quoted otherwise."""
    if name and set(name) <= _BARE_KEY_CHARS:
        return name
    return _toml_str(name)


def _toml_str(val: str) -> str:
    """Return val as a TOML basic string."""
    # ensure_ascii=False: TOML rejects the surrogate pairs JSON uses for
    # characters outside the BMP. JSON leaves DEL raw, which TOML also rejects.
    return _json.dumps(val, ensure_ascii=False).replace('\x7f', '\\u007f')


def _entry_keys(entry: Dict) -> List[str]:
    """An entry's keys in file order: known keys first, then the rest."""
    known = [k for k in _KNOWN_KEYS if k in entry]
    return known + [k for k in entry if k not in _KNOWN_KEYS]


def _save_config(cfg: Dict) -> None:
    """Write cfg to disk as TOML, sorted by endpoint name."""
    _cfg_path.parent.mkdir(parents=True, exist_ok=True)
    lines = []
    for name in sorted(cfg):
        vals = cfg[name]
        lines.append(f'[{_toml_key(name)}]')
        for k in _entry_keys(vals):
            lines.append(f'{_toml_key(k)} = {_toml_str(str(vals[k]))}')
        lines.append('')
    _cfg_path.write_text('\n'.join(lines), encoding='utf-8')
    _read_config.cache_clear()


def _fresh_cfg() -> Dict:
    """Return a mutable deep-ish copy of the current config."""
    return {k: dict(v) for k, v in _read_config().items()}


def _prompt_value(label: str, default: str = '') -> str | None:
    """Prompt for a value with an editable default. Returns None on Ctrl-C."""
    from prompt_toolkit import prompt as _prompt
    try:
        return _prompt(f'{label}: ', default=default).strip()
    except (KeyboardInterrupt, EOFError):
        return None


def _choose() -> str:
    """Read a menu selection. Returns empty string on Ctrl-C."""
    try:
        return input('> ').strip().lower()
    except (KeyboardInterrupt, EOFError):
        print()
        return ''


def _edit_endpoint(cfg: Dict, name: str) -> None:
    """CLI menu for editing a single endpoint. Mutates cfg and saves on change."""
    while True:
        entry = cfg[name]
        uuid_val = entry.get('uuid', '')
        basedir_val = entry.get('basedir', '(default: /)')

        print(f'\n{name}')
        print(f'  UUID:     {uuid_val}')
        print(f'  Base dir: {basedir_val}')
        print()
        print('  1) Edit UUID')
        print('  2) Edit base directory')
        print('  3) Rename')
        print('  4) Delete')
        print('  b) Back')
        print()

        choice = _choose()

        if choice == '1':
            new_val = _prompt_value('UUID', default=uuid_val)
            if new_val is None or not new_val:
                continue
            cfg[name]['uuid'] = new_val
            _save_config(cfg)
            print('Saved.')

        elif choice == '2':
            new_val = _prompt_value('Base directory (blank to remove)',
                                    default=entry.get('basedir', ''))
            if new_val is None:
                continue
            if new_val:
                cfg[name]['basedir'] = new_val
            else:
                cfg[name].pop('basedir', None)
            _save_config(cfg)
            print('Saved.')

        elif choice == '3':
            new_name = _prompt_value('New name', default=name)
            if new_name is None or not new_name or new_name == name:
                continue
            if new_name in cfg:
                print(f'Error: "{new_name}" already exists.')
                continue
            cfg[new_name] = cfg.pop(name)
            name = new_name
            _save_config(cfg)
            print('Saved.')

        elif choice == '4':
            confirm = input(f'Delete "{name}"? [y/N] ').strip().lower()
            if confirm == 'y':
                del cfg[name]
                _save_config(cfg)
                print('Deleted.')
                return

        elif choice in ('b', ''):
            return


def edit_mode() -> None:
    """Interactive CLI menu for editing the Globus endpoint config."""
    while True:
        cfg = _fresh_cfg()
        names = sorted(cfg)

        print('\nEndpoints')
        print('---------')
        if names:
            for i, name in enumerate(names, 1):
                uuid_short = cfg[name].get('uuid', '')[:8] + '...'
                basedir = cfg[name].get('basedir', '/')
                suffix = f'  {basedir}'
                print(f'  {i}) {name}  [{uuid_short}]{suffix}')
            print()
            print('  Enter a number to edit that endpoint.')
        else:
            print('  (none)')
        print()
        print('  a) Add endpoint')
        print('  q) Quit')
        print()

        choice = _choose()

        if choice in ('q', ''):
            return

        if choice == 'a':
            print()
            name = _prompt_value('Name')
            if not name:
                continue
            if name in cfg:
                print(f'Error: "{name}" already exists.')
                continue
            uuid_val = _prompt_value('UUID')
            if not uuid_val:
                continue
            basedir_val = _prompt_value('Base directory (optional)')
            if basedir_val is None:
                continue
            entry: Dict = {'uuid': uuid_val}
            if basedir_val:
                entry['basedir'] = basedir_val
            cfg[name] = entry
            _save_config(cfg)
            print('Saved.')
            continue

        if choice.isdigit():
            idx = int(choice) - 1
            if 0 <= idx < len(names):
                _edit_endpoint(cfg, names[idx])
                continue

        print(f'Invalid choice: {choice!r}')


def _canonical_uuid(val: str):
    """Return val as a canonical UUID string, or None if it isn't a UUID."""
    try:
        return str(_uuid.UUID(val))
    except ValueError:
        return None


def _find_problems(cfg: Dict) -> List[tuple]:
    """Check a parsed config file. Returns ``(message, fixable)`` pairs."""
    from educelab.globus.cp.main import to_posix_path

    writable = not _structure_errors(cfg)
    problems = []
    targets = {}
    for name in sorted(cfg):
        entry = cfg[name]
        if not isinstance(entry, dict):
            problems.append((f'{name}: not a table', False))
            continue
        for key, val in entry.items():
            if key not in _KNOWN_KEYS:
                hint = difflib.get_close_matches(key, _KNOWN_KEYS, n=1)
                hint = f' (did you mean {hint[0]!r}?)' if hint else ''
                problems.append((f'{name}: unknown key {key!r}{hint}', False))
            if not isinstance(val, str):
                problems.append((f'{name}: {key} is not a string', False))

        uuid_val = entry.get('uuid')
        canon = None
        if uuid_val is None or uuid_val == '':
            problems.append((f'{name}: no uuid', False))
        elif isinstance(uuid_val, str):
            canon = _canonical_uuid(uuid_val)
            if canon is None:
                problems.append((f'{name}: malformed uuid {uuid_val!r}', False))
            elif canon != uuid_val:
                problems.append((f'{name}: uuid {uuid_val!r} should be '
                                 f'written {canon!r}', writable))

        basedir = entry.get('basedir', '')
        if not isinstance(basedir, str):
            continue
        if '\\' in basedir:
            posix = str(to_posix_path(basedir))
            problems.append((f'{name}: basedir {basedir!r} has backslashes; '
                             f'copy uses {posix!r}', writable))
            basedir = posix
        if basedir and not basedir.startswith('/'):
            problems.append((f'{name}: basedir {basedir!r} is not absolute',
                             False))

        if canon:
            # Compare paths the way copy resolves them ('/x/' is '/x').
            target = str(to_posix_path(basedir)) if basedir else ''
            other = targets.setdefault((canon, target), name)
            if other != name:
                problems.append((f'{name}: same uuid and basedir as '
                                 f'{other!r}', False))

    if list(cfg) != sorted(cfg):
        problems.append(('endpoints are not sorted by name', writable))
    return problems


def _fixed_config(cfg: Dict) -> Dict:
    """Apply the fixes ``_find_problems`` marks fixable. Sorting is left to
    ``_save_config``."""
    from educelab.globus.cp.main import to_posix_path

    fixed = {}
    for name, entry in cfg.items():
        entry = dict(entry)
        canon = _canonical_uuid(entry.get('uuid', ''))
        if canon:
            entry['uuid'] = canon
        if '\\' in entry.get('basedir', ''):
            entry['basedir'] = str(to_posix_path(entry['basedir']))
        fixed[name] = entry
    return fixed


def add_arguments(parser):
    sub = parser.add_subparsers(title='commands', metavar='<command>')
    help_text = 'Check the config file for problems'
    check = sub.add_parser('check', help=help_text, description=help_text)
    check.add_argument('--fix', action='store_true',
                       help='Rewrite the file to repair what can be safely '
                            'repaired')
    _add_log_arguments(check, suppress_defaults=True)
    check.set_defaults(_run=run_check, _parser=check)


def run_check(args, parser):
    """``el-globus config check``: report problems; exit 1 if any remain."""
    log = logging.getLogger(__name__)
    if not has_config():
        log.info(f'no config file at {_cfg_path}')
        return

    cfg = _parse_toml()
    problems = _find_problems(cfg)
    fix = args.fix and any(fixable for _, fixable in problems)
    if fix:
        _save_config(_fixed_config(cfg))

    for msg, fixable in problems:
        if fixable:
            msg += ' (fixed)' if fix else ' (--fix can repair this)'
        print(msg)

    remaining = sum(1 for _, fixable in problems if not (fix and fixable))
    if remaining:
        log.error(f'{remaining} problem(s) in {_cfg_path}')
        sys.exit(1)
    if problems:
        log.info(f'fixed {len(problems)} problem(s) in {_cfg_path}')
    else:
        log.info(f'no problems in {_cfg_path}')


def run(args, parser):
    """``el-globus config``: open the interactive editor."""
    if not sys.stdin.isatty():
        logging.getLogger(__name__).error(
            'el-globus config is interactive and needs a terminal')
        sys.exit(1)
    edit_mode()


def add_list_arguments(parser):
    parser.add_argument('--long', action='store_true',
                        help='Also show each endpoint\'s UUID and basedir')


def run_list(args, parser):
    """``el-globus listendpoints``: print endpoint names as ``name:``."""
    if not has_config():
        logging.getLogger(__name__).info(f'no config file at {_cfg_path}')
        return
    end_pts = endpoints()
    if not args.long:
        for name in end_pts:
            print(f'{name}:')
        return
    width = max((len(name) for name in end_pts), default=0) + 1
    for name, val in end_pts.items():
        line = f'{name + ":":<{width}}  {val["uuid"]}  {val.get("basedir", "")}'
        print(line.rstrip())


def _add_legacy_arguments(parser):
    parser.add_argument('--edit', '-e', action='store_true',
                        help='Interactively edit the config')


def _run_legacy_config(args, parser):
    if args.edit:
        edit_mode()
        return

    config_present = has_config()
    print(f'Config detected: {config_present}')
    if not config_present:
        return

    end_pts = endpoints()
    print(f'Number of endpoints: {len(end_pts)}')
    print()

    for name, val in end_pts.items():
        print(f'[{name}]')
        print(f' - UUID: {val["uuid"]}')
        print(f' - Base directory: {val.get("basedir", "/")}')
        print()


def main():
    _run_legacy('el-globus-config',
                "use 'el-globus listendpoints' to list endpoints or "
                "'el-globus config' to edit them",
                _add_legacy_arguments, _run_legacy_config)


if __name__ == '__main__':
    main()
