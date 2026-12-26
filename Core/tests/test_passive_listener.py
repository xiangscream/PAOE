"""No timer wake-ups in the receiver. Closing an idle server needs no dummy request."""
from pathlib import Path
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler
from threading import Event, Thread
import sys
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'code/paoe/scripts'))
import paos_event_server as listener


class PassiveEndpoint(unittest.TestCase):
    def test_idle_request_and_stop_wait_only_for_events(self):
        class Echo(BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response_only(204)
                self.end_headers()

        calls = []
        waiting = Event()
        wait = listener.select

        def see_wait(*args):
            calls.append(len(args))
            waiting.set()
            return wait(*args)

        with listener.ReceiverServer(('127.0.0.1', 0), Echo) as server:
            with patch.object(listener, 'select', see_wait):
                loop = Thread(target=server.serve_forever, daemon=True)
                loop.start()
                try:
                    self.assertTrue(waiting.wait(2))
                    time.sleep(0.61)  # longer than the old default 500 ms interval
                    self.assertEqual(calls, [3])  # no fourth (timeout) argument
                    waiting.clear()
                    conn = HTTPConnection('127.0.0.1', server.server_port, timeout=3)
                    try:
                        conn.request('GET', '/')
                        self.assertEqual(conn.getresponse().status, 204)
                    finally:
                        conn.close()
                    self.assertTrue(waiting.wait(2))
                finally:
                    server.shutdown()
                    loop.join(2)
                self.assertFalse(loop.is_alive())
                self.assertEqual(calls, [3, 3])
