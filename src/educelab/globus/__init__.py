"""EduceLab Globus: configuration and helpers for Globus endpoint transfers."""

from importlib.metadata import PackageNotFoundError, version

from .config import ConfigError, endpoint_names, endpoint_uuids, endpoints, get_endpoint
from .login import login

try:
    __version__ = version("educelab-globus")
except PackageNotFoundError:
    __version__ = "0.0.0"

__all__ = [
    "ConfigError",
    "endpoint_names",
    "endpoint_uuids",
    "endpoints",
    "get_endpoint",
    "login",
]
