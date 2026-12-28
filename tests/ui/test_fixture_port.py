"""Only unavailable loopback ports can advance to another candidate."""
import errno
import unittest
from unittest.mock import patch

from fixture import browser_server


class BrowserOrigin(unittest.TestCase):
    def test_occupied_and_excluded_ports(self):
        reserved=PermissionError(errno.EACCES,'Reserved port')
        reserved.winerror=10013
        used=OSError(errno.EADDRINUSE,'In use')
        ready=object()
        with patch('fixture.random.randrange',return_value=0), \
             patch('fixture.FixtureServer',side_effect=[used,reserved,ready]) as bind:
            self.assertIs(browser_server(None),ready)
            self.assertEqual([args[0][0] for args in bind.call_args_list],
                             [('127.0.0.1',port) for port in range(49152,49155)])

    def test_other_permission_failures_are_not_retried(self):
        with patch('fixture.FixtureServer',side_effect=PermissionError(errno.EACCES,'Denied')) as bind:
            with self.assertRaises(PermissionError):
                browser_server(None)
            self.assertEqual(bind.call_count,1)
