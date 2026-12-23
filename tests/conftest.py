import socket

import pytest


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    """Make an attempt to open a connection, or to look up a host for one, fail the test.

    It does not reach a process that a test starts: give that no web links, or `--offline`.
    """

    def fail(*args, **kwargs):
        # Not an `Exception`, so no `except` in linkcheck or urllib can hide it.
        pytest.fail("the test tried to open a network connection")

    for name in ("connect", "connect_ex"):
        monkeypatch.setattr(socket.socket, name, fail)
    for name in ("create_connection", "getaddrinfo", "gethostbyname"):
        monkeypatch.setattr(socket, name, fail)
    # Python can look up a host to decide whether the proxy of the system applies to it.
    monkeypatch.setenv("no_proxy", "*")
