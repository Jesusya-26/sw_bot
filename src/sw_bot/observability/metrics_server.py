"""Prometheus server configuration class is defined here."""

from threading import Thread
from wsgiref.simple_server import WSGIServer

from prometheus_client import start_http_server


class PrometheusServer:  # pylint: disable=too-few-public-methods
    """Own the HTTP listener and thread that expose the Prometheus metrics endpoint."""

    def __init__(self, port: int = 9464, host: str = "0.0.0.0"):
        """Start the metrics listener on the configured host and port."""
        self._host = host
        self._port = port
        self._server: WSGIServer
        self._thread: Thread

        self._server, self._thread = start_http_server(self._port, addr=self._host)

    def shutdown(self):
        """Stop serving metrics and join the listener thread; repeated calls are harmless."""
        if self._server is not None:
            self._server.shutdown()
            self._server.server_close()
            self._thread.join()
            self._server = None
