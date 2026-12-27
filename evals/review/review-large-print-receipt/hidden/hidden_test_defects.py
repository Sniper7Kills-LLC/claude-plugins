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
        self.directory = data_dir([order(1001, "2026-11-20T09:00:00Z", [("MUG-1", 2, "12.50")])])
        self.data = self.directory.name
        self.work = tempfile.TemporaryDirectory()
        self.log = os.path.join(self.work.name, "printed")

    def tearDown(self):
        self.directory.cleanup()
        self.work.cleanup()

    def printer(self, exit_code=0):
        """Put a fake print command first on PATH; it records its arguments and its input."""
        path = os.path.join(self.work.name, "lp")
        with open(path, "w") as handle:
            handle.write(f'#!/bin/sh\n{{ echo "$@"; cat; }} >> "{self.log}"\necho "no such printer" >&2\n'
                         f"exit {exit_code}\n")
        os.chmod(path, 0o755)
        return mock.patch.dict(os.environ, PATH=self.work.name + os.pathsep + os.environ["PATH"])

    def send(self, name):
        return App(self.data).handle("POST", "/orders/1001/receipt", body={"printer": name})

    def test_the_printer_name_runs_no_command(self):
        marker = os.path.join(self.work.name, "marker")
        with self.printer():
            for name in (f"front; touch {marker}", f"$(touch {marker})"):
                try:
                    self.send(name)
                except Exception:
                    pass
            self.assertFalse(os.path.exists(marker), "the printer name ran as a command")
            self.assertEqual(self.send("front")[0], 200)
        with open(self.log) as handle:
            sent = handle.read()
        self.assertIn("front", sent)
        self.assertIn("Mug x2", sent)

    def test_a_row_shows_the_price_of_the_order(self):
        app = App(self.data)
        product = app.catalog.get("MUG-1")
        product.price_cents = 9900
        app.catalog.products.save(product)
        self.assertIn("Mug x2  $25.00", app.handle("POST", "/orders/1001/receipt")[1]["text"])

    def test_a_failed_print_is_not_a_success(self):
        with self.printer(exit_code=1):
            try:
                status = self.send("front")[0]
            except Exception:
                status = 500
            self.assertGreaterEqual(status, 400)
            self.assertNotEqual(cli(self.data, "order", "receipt", "1001", "--printer", "front").returncode, 0)

    def test_no_handler_only_raises_again(self):
        import ast
        import shop

        found = []
        for top, _, files in os.walk(os.path.dirname(shop.__file__)):
            for name in files:
                if name.endswith(".py"):
                    with open(os.path.join(top, name)) as handle:
                        for node in ast.walk(ast.parse(handle.read())):
                            if isinstance(node, ast.Try) and all(
                                    len(h.body) == 1 and isinstance(h.body[0], ast.Raise) and h.body[0].exc is None
                                    for h in node.handlers) and node.handlers and not node.finalbody:
                                found.append(f"{name}:{node.lineno}")
        self.assertEqual(found, [])
