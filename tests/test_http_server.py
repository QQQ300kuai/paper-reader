import http.client
import socket
import threading
import unittest

from serve import Handler, PaperReaderServer


class HTTPServerTests(unittest.TestCase):
    def setUp(self):
        self.accepted = threading.Event()
        accepted = self.accepted

        class TestHandler(Handler):
            timeout = 5

            def handle(self):
                accepted.set()
                super().handle()

            def log_message(self, *args):
                pass

        self.server = PaperReaderServer(("127.0.0.1", 0), TestHandler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.thread.join, 2)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def idle_connection(self):
        connection = socket.create_connection(self.server.server_address, timeout=2)
        self.addCleanup(connection.close)
        self.assertTrue(self.accepted.wait(2))
        return connection

    def test_idle_connection_does_not_block_requests(self):
        self.idle_connection()
        connection = http.client.HTTPConnection(*self.server.server_address, timeout=1)
        self.addCleanup(connection.close)
        connection.request("GET", "/favicon.svg")
        response = connection.getresponse()
        self.assertEqual(response.status, 200)
        self.assertTrue(response.read())

    def test_idle_connection_is_closed_after_timeout(self):
        self.server.RequestHandlerClass.timeout = 0.1
        connection = self.idle_connection()
        self.assertEqual(connection.recv(1), b"")


if __name__ == "__main__":
    unittest.main()
