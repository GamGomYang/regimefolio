"""All automated tests run offline; localhost fake HTTP servers are allowed."""
import socket
import pytest


@pytest.fixture(autouse=True)
def no_external_network(monkeypatch):
    import os
    from pathlib import Path
    child = str(Path(__file__).parent / "offline_child")
    monkeypatch.setenv("PYTHONPATH", os.pathsep.join(filter(None,[child,os.environ.get("PYTHONPATH")])))
    original = socket.socket.connect
    def connect(sock, address):
        if isinstance(address, tuple) and address[0] not in {'127.0.0.1', '::1', 'localhost'}:
            raise AssertionError('External network forbidden in automated tests')
        return original(sock, address)
    monkeypatch.setattr(socket.socket, 'connect', connect)


@pytest.fixture(scope='session', autouse=True)
def record_revision(record_testsuite_property):
    from verification_identity import identity
    record_testsuite_property('source_revision',identity())
