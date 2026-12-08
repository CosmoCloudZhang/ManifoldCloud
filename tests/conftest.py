"""Keep tests on default settings and block connections to other machines."""

import os
import socket
from typing import Any

import pytest

from manifoldcloud.core.config import DEFAULTS_ONLY_ENV

os.environ[DEFAULTS_ONLY_ENV] = "1"

_LOOPBACK_HOSTS = ("localhost", "127.0.0.1", "::1")


def _check_address(address: str | bytes | tuple[Any, ...]) -> None:
    """Refuse a socket address whose host is outside this machine."""
    if isinstance(address, tuple) and address[0] not in _LOOPBACK_HOSTS:
        raise OSError(
            f"A test tried to connect to {address[0]}. "
            "Tests run offline; mark a live test with network."
        )


@pytest.fixture(autouse=True)
def offline_connections(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    """Allow connections to other machines only for tests marked network."""
    if request.node.get_closest_marker("network") is not None:
        return
    
    original_connect = socket.socket.connect
    original_connect_ex = socket.socket.connect_ex
    
    def connect(sock: socket.socket, address: str | bytes | tuple[Any, ...]) -> None:
        """Check the address before calling the original connect method."""
        _check_address(address)
        original_connect(sock, address)
    
    def connect_ex(sock: socket.socket, address: str | bytes | tuple[Any, ...]) -> int:
        """Check the address before calling the original connect_ex method."""
        _check_address(address)
        return original_connect_ex(sock, address)
    
    monkeypatch.setattr(socket.socket, "connect", connect)
    monkeypatch.setattr(socket.socket, "connect_ex", connect_ex)
