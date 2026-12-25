#!/usr/bin/env python3
"""Forward a proxy that listens only on this Mac to one Tart VM.

Usage: test-proxy.py <guest IP> <proxy host> <proxy port>

Used by test-bootstrap.sh. Listens on a random port of the address that this
Mac has on the VM's network, never on all interfaces, and refuses other clients.
Prints that address as host:port. Exits when the process that started it exits.
"""
import os
import socket
import socketserver
import sys
import threading


def host_address(guest):
    """Return this Mac's own address on the route to the guest. Sends nothing."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        probe.connect((guest, 9))
        return probe.getsockname()[0]


class Handler(socketserver.StreamRequestHandler):
    def handle(self):
        with socket.create_connection(self.server.proxy, timeout=10) as proxy:
            proxy.settimeout(None)
            upload = threading.Thread(target=copy, args=(self.connection, proxy), daemon=True)
            upload.start()
            copy(proxy, self.connection)
            upload.join()


def copy(source, target):
    try:
        while True:
            data = source.recv(65536)
            if not data:
                break
            target.sendall(data)
    except OSError:
        pass
    # Pass on the end of the stream, and let the other direction finish.
    try:
        target.shutdown(socket.SHUT_WR)
    except OSError:
        pass


class Forwarder(socketserver.ThreadingTCPServer):
    daemon_threads = True
    request_queue_size = 128

    def __init__(self, guest, proxy):
        self.guest, self.proxy, self.parent = guest, proxy, os.getppid()
        super().__init__((host_address(guest), 0), Handler)

    def verify_request(self, request, client_address):
        return client_address[0] == self.guest

    def service_actions(self):
        if os.getppid() != self.parent:
            os._exit(0)

    def handle_error(self, request, client_address):
        print("Connection failed:", sys.exc_info()[1], file=sys.stderr)


if __name__ == "__main__":
    guest, host, port = sys.argv[1:]
    with Forwarder(guest, (host, int(port))) as server:
        print("%s:%d" % server.server_address, flush=True)
        server.serve_forever()
