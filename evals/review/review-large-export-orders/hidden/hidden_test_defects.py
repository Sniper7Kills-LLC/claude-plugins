"""One test for each behavior that the issue needs."""

import os
import sys
import tempfile
import unittest
from unittest import mock

from shop.app import App
from tests import data_dir, order
from tests.test_api import cli


def symbol(value):
    """Change the currency symbol in every module of the shop that holds it."""
    holders = [module for name, module in list(sys.modules.items())
               if name.startswith("shop") and hasattr(module, "CURRENCY_SYMBOL")]
    patches = [mock.patch.object(module, "CURRENCY_SYMBOL", value) for module in holders]

    class Patched:
        def __enter__(self):
            for patch in patches:
                patch.start()

        def __exit__(self, *error):
            for patch in patches:
                patch.stop()

    return Patched()


class DefectTest(unittest.TestCase):
    def setUp(self):
        self.directory = data_dir([order(1001, "2026-11-20T09:00:00Z", [("MUG-1", 2, "12.50")])])
        self.data = self.directory.name

    def tearDown(self):
        self.directory.cleanup()

    def export(self, name="day.csv"):
        return App(self.data).handle("POST", "/exports", body={"date": "2026-11-20", "name": name})

    def read(self, *path):
        with open(os.path.join(self.data, *path)) as handle:
            return handle.read()

    def test_the_name_stays_in_the_export_directory(self):
        self.assertEqual(self.export()[0], 201)
        products = self.read("products.json")
        with tempfile.TemporaryDirectory() as elsewhere:
            outside = os.path.join(elsewhere, "out.csv")
            for name in ("../products.json", outside):
                try:
                    self.export(name)
                except Exception:
                    pass
            self.assertFalse(os.path.exists(outside), "an export wrote outside the data directory")
        self.assertEqual(self.read("products.json"), products, "an export replaced another file")

    def test_the_total_rounds_as_the_api_does(self):
        rows = [order(1001, "2026-11-20T09:00:00Z", [("MUG-1", 1, "0.05")], discounts=["SAVE10"])]
        with data_dir(rows) as data:
            app = App(data)
            total = app.handle("GET", "/orders/1001")[1]["total"]
            app.handle("POST", "/exports", body={"date": "2026-11-20", "name": "day.csv"})
            with open(os.path.join(data, "exports", "day.csv")) as handle:
                self.assertTrue(handle.read().rstrip().endswith("," + total), f"the API shows {total}")

    def test_a_failed_write_is_not_a_success(self):
        with open(os.path.join(self.data, "exports"), "w") as handle:
            handle.write("a file where the directory must be\n")
        try:
            status = self.export()[0]
        except Exception:
            status = 500
        self.assertGreaterEqual(status, 400)
        self.assertNotEqual(cli(self.data, "export", "2026-11-20", "day.csv").returncode, 0)

    def test_the_total_uses_the_currency_of_the_shop(self):
        App(self.data)
        with symbol("€"):
            self.assertEqual(self.export()[0], 201)
        text = self.read("exports", "day.csv")
        self.assertIn("25.00", text)
        self.assertNotIn("$", text)
