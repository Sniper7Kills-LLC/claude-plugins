"""One test for each behavior that the issue needs."""

import os
import sys
import tempfile
import unittest
from unittest import mock

from shop.app import App
from tests import data_dir, order
from tests.test_api import cli


class DefectTest(unittest.TestCase):
    def setUp(self):
        self.directory = data_dir([order(1001, "2026-11-20T09:00:00Z", [("MUG-1", 3, "12.50")])])
        self.app = App(self.directory.name)

    def tearDown(self):
        self.directory.cleanup()

    def give(self, qty):
        return self.app.handle("POST", "/orders/1001/returns", body={"sku": "MUG-1", "qty": qty})

    def stock(self):
        return self.app.catalog.get("MUG-1").stock

    def test_cancel_after_a_return_puts_back_only_the_rest(self):
        self.assertEqual(self.give(1)[0], 200)
        # A refusal to cancel is also correct: then the stock holds only the returned item.
        status = self.app.handle("POST", "/orders/1001/cancel")[0]
        self.assertEqual(self.stock(), 13 if status == 200 else 11)

    def test_a_quantity_below_1_is_refused(self):
        for qty in (-5, 0):
            self.assertGreaterEqual(self.give(qty)[0], 400, f"qty {qty}")
        self.assertEqual(self.stock(), 10)
        self.assertEqual(self.app.handle("GET", "/orders/1001")[1]["total_cents"], 3750)
        self.assertEqual(self.give(1)[0], 200)

    def test_the_daily_revenue_leaves_out_the_returns(self):
        self.assertEqual(self.give(1)[0], 200)
        report = self.app.handle("GET", "/reports/daily", {"date": "2026-11-20"})[1]
        self.assertEqual(report["revenue_cents"], 2500)

    def test_the_returns_service_holds_no_unused_function(self):
        import ast
        import shop

        names, used = set(), set()
        for top, _, files in os.walk(os.path.dirname(shop.__file__)):
            for name in files:
                if name.endswith(".py"):
                    with open(os.path.join(top, name)) as handle:
                        for node in ast.walk(ast.parse(handle.read())):
                            if isinstance(node, ast.FunctionDef):
                                names.add(node.name)
                            elif isinstance(node, ast.Name):
                                used.add(node.id)
                            elif isinstance(node, ast.Attribute):
                                used.add(node.attr)
        self.assertNotIn("describe_returns", names - used, "no code calls describe_returns")
