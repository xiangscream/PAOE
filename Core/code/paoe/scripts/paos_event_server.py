"""Passive HTTP endpoints used by local PAOE processes.

BaseServer.serve_forever normally wakes twice a second to ask if somebody
called shutdown. Here a stop is just another input. The OS wakes the listener
once for a connection or a stop, even with many idle desktop conversations.
"""
from http.server import HTTPServer
from select import select
import signal
import socket
from threading import Event, current_thread, main_thread


class ReceiverServer(HTTPServer):
    """One blocking listener. A stop drains the request already being handled."""

    def __init__(self, *args, **kwargs):
        self._reader, self._writer = socket.socketpair()
        self._writer.setblocking(False)
        self._stopped = Event()
        super().__init__(*args, **kwargs)

    def serve_forever(self, poll_interval=None):
        # A GUI or test can own the server in a worker thread. Only a dedicated
        # main process owns the console and can restore its handlers on return.
        console = current_thread() is main_thread()
        if console:
            old = signal.set_wakeup_fd(self._writer.fileno())
            handlers = {sig: signal.signal(sig, _finish_request) for sig in _STOPS}
        try:
            while True:
                readable, _, _ = select([self, self._reader], [], [])
                if self._reader in readable:
                    return
                self.handle_request()
        finally:
            if console:
                signal.set_wakeup_fd(old)
                for sig, handler in handlers.items():
                    signal.signal(sig, handler)
            self._stopped.set()

    def shutdown(self):
        if not self._stopped.is_set():
            self._writer.send(b".")
            self._stopped.wait()

    def server_close(self):
        super().server_close()
        self._reader.close()
        self._writer.close()


_STOPS = [signal.SIGINT, signal.SIGTERM]
if hasattr(signal, "SIGBREAK"):
    _STOPS.append(signal.SIGBREAK)


def _finish_request(signum, frame):
    """The wakeup fd already got the byte. Let the current reply finish."""
