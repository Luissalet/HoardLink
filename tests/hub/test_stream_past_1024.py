"""A connection numbered past the 1024th of the process is looked at like any other."""
import os
import socket

import pytest

from hoard_link.hub.stream_gateway import has_bytes


def test_a_socket_past_the_limit_of_select_is_read():
    resource = pytest.importorskip("resource")
    soft, _hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    if soft != resource.RLIM_INFINITY and soft < 1200:
        pytest.skip("this process may not open that many")
    near, far = socket.socketpair()
    held = []
    try:
        while not held or held[-1] < 1030:
            held.append(os.dup(near.fileno()))
        high = socket.socket(fileno=os.dup(near.fileno()))
        assert high.fileno() > 1024 and has_bytes(high) is False
        far.send(b"x")
        assert has_bytes(high, 1.0) is True
        high.close()
    finally:
        for number in held:
            os.close(number)
        near.close()
        far.close()
