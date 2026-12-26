"""The HTTP server that every stand-in server in this repository's and the bundles' tests runs on."""
from http.server import ThreadingHTTPServer
from socketserver import TCPServer


class LocalServer(ThreadingHTTPServer):
    """A ThreadingHTTPServer that doesn't look up its address's host name when it binds, since that can stall on macOS
    runners for longer than a test waits for the server to start."""

    def server_bind(self):
        TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]
