"""EduceLab Globus: configuration and helpers for Globus endpoint transfers."""

from .login import login
from .config import (ConfigError, endpoints, endpoint_names, endpoint_uuids,
                     get_endpoint)

__all__ = [
    'ConfigError',
    'login',
    'endpoints',
    'endpoint_names',
    'endpoint_uuids',
    'get_endpoint',
]
