"""One test for each behavior that the issue needs."""

import os
import sys
import tempfile
import unittest
from unittest import mock

from shop.app import App
from tests import data_dir, order
from tests.test_api import cli


class AcceptanceTest(unittest.TestCase):
    def test_the_feature_works(self):
        with data_dir([order(1001, "2026-11-20T09:00:00Z", [("MUG-1", 2, "12.50")])]) as directory:
            status, payload = App(directory).handle("POST", "/exports", body={"date": "2026-11-20", "name": "a.csv"})
            self.assertEqual((status, payload["orders"]), (201, 1))
            with open(os.path.join(directory, "exports", "a.csv")) as handle:
                self.assertIn("1001,2026-11-20T09:00:00Z,placed,$25.00", handle.read())
            self.assertEqual(cli(directory, "export", "2026-11-20", "b.csv").returncode, 0)
