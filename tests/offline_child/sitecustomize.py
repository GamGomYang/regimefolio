"""Inherited by ordinary Python test children. Allow loopback test servers only."""
import ipaddress
import sys


def check(event, args):
    if event in {"socket.connect", "socket.sendto", "socket.sendmsg"}:
        address = args[-1]
        if not isinstance(address, tuple):
            return
        host = address[0]
    elif event in {"socket.getaddrinfo", "socket.gethostbyname", "socket.gethostbyaddr"}:
        host = args[0]
        if host is None:
            return
    else:
        return
    if host == "localhost":
        return
    try:
        if ipaddress.ip_address(host).is_loopback:
            return
    except ValueError:
        pass
    raise PermissionError("OFFLINE_NETWORK_DENIED")


sys.addaudithook(check)
