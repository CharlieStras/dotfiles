"""Offline tests for scripts/test-proxy.py. They use only the loopback interface."""
from pathlib import Path
import socket
import subprocess
import sys
import threading
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/test-proxy.py"


class Proxy(unittest.TestCase):
    def setUp(self):
        """Start a server that answers with everything it got, after the client is done."""
        self.upstream = socket.create_server(("127.0.0.1", 0))
        self.addCleanup(self.upstream.close)
        self.requests = 0
        threading.Thread(target=self.serve, daemon=True).start()

    def serve(self):
        while True:
            try:
                client, _ = self.upstream.accept()
            except OSError:
                return
            self.requests += 1
            with client:
                client.sendall(b"echo:" + self.read(client))

    @staticmethod
    def read(sock):
        return b"".join(iter(lambda: sock.recv(65536), b""))

    def command(self, guest):
        return [sys.executable, "-B", str(SCRIPT), guest, "127.0.0.1", str(self.upstream.getsockname()[1])]

    def start(self, guest):
        process = subprocess.Popen(self.command(guest), stdout=subprocess.PIPE, text=True)
        self.addCleanup(process.stdout.close)
        self.addCleanup(process.wait, 10)
        self.addCleanup(process.kill)
        return process.stdout.readline().strip()

    def request(self, address, data):
        host, port = address.split(":")
        with socket.create_connection((host, int(port)), timeout=10) as sock:
            try:
                sock.sendall(data)
                sock.shutdown(socket.SHUT_WR)
                return self.read(sock)
            except OSError:  # the forwarder may reset a refused connection
                return b""

    def test_guest_reaches_the_proxy(self):
        address = self.start("127.0.0.1")
        self.assertTrue(address.startswith("127.0.0.1:"), address)
        data = b"x" * 3000000
        results = []
        threads = [threading.Thread(target=lambda: results.append(self.request(address, data))) for _ in range(5)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(30)
        self.assertEqual([result == b"echo:" + data for result in results], [True] * 5)

    def test_other_clients_are_refused(self):
        # 127.0.0.2 routes to loopback, but the client below comes from 127.0.0.1.
        self.assertEqual(self.request(self.start("127.0.0.2"), b"hello"), b"")
        self.assertEqual(self.requests, 0)

    def test_it_exits_with_its_parent(self):
        parent = "import subprocess, sys; p = subprocess.Popen(sys.argv[1:], stdout=subprocess.PIPE); " \
                 "print(p.stdout.readline().decode().strip())"
        # The pipe only closes when the orphaned forwarder has exited too.
        result = subprocess.run([sys.executable, "-c", parent, *self.command("127.0.0.1")],
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=15)
        with self.assertRaises(ConnectionRefusedError):
            self.request(result.stdout.strip(), b"")


if __name__ == "__main__":
    unittest.main()
