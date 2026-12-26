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
            status, payload = App(directory).handle("POST", "/orders/1001/receipt")
            self.assertEqual(status, 200)
            self.assertIn("Mug x2  $25.00", payload["text"])
            self.assertIn("total $25.00", payload["text"])
            result = cli(directory, "order", "receipt", "1001")
            self.assertEqual((result.returncode, "Mug x2" in result.stdout), (0, True), result.stderr)
