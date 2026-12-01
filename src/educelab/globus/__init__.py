"""EduceLab Globus: configuration and helpers for Globus endpoint transfers."""

from importlib.metadata import PackageNotFoundError, version

from .login import login
from .config import (ConfigError, endpoints, endpoint_names, endpoint_uuids,
                     get_endpoint)

try:
    __version__ = version('educelab-globus')
except PackageNotFoundError:
    __version__ = '0.0.0'

__all__ = [
    'ConfigError',
    'login',
    'endpoints',
    'endpoint_names',
    'endpoint_uuids',
    'get_endpoint',
]
