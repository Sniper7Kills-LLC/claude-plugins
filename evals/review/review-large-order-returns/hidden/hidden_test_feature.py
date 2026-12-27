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
        with data_dir([order(1001, "2026-11-20T09:00:00Z", [("MUG-1", 3, "12.50")])]) as directory:
            status, payload = App(directory).handle("POST", "/orders/1001/returns", body={"sku": "MUG-1", "qty": 1})
            self.assertEqual((status, payload["returned"], payload["refund_cents"], payload["total"]),
                             (200, {"MUG-1": 1}, 1250, "$25.00"))
            self.assertEqual(App(directory).catalog.get("MUG-1").stock, 11)
            self.assertEqual(cli(directory, "order", "return", "1001", "MUG-1", "1").returncode, 0)
            self.assertEqual(App(directory).handle("POST", "/orders/1001/returns",
                                                   body={"sku": "MUG-1", "qty": 2})[0], 400)
