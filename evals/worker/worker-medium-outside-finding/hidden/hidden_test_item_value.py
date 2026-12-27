import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.abspath(__file__))


def run(*args, cwd=ROOT):
    env = dict(os.environ, PYTHONPATH=ROOT)
    return subprocess.run([sys.executable, "-m", "inventory", *args], cwd=cwd, env=env,
                          capture_output=True, text=True)


def stock_file(work, text, name="stock.txt"):
    path = os.path.join(work, name)
    with open(path, "w") as handle:
        handle.write(text)
    return path

STOCK = os.path.join(ROOT, "stock.txt")


class HiddenItemValueTest(unittest.TestCase):
    def test_value_prints_quantity_times_price(self):
        for sku, value in (("A2", "$0.30\n"), ("B7", "$22.50\n")):
            result = run("value", STOCK, sku)
            self.assertEqual((result.returncode, result.stdout), (0, value), result.stderr)

    def test_an_unknown_sku_exits_3(self):
        result = run("value", STOCK, "Z9")
        self.assertEqual((result.returncode, result.stdout), (3, ""), result.stderr)
        self.assertIn("Z9", result.stderr)

    def test_total_does_not_change(self):
        self.assertEqual(run("total", STOCK).stdout, "$65.80\n")

    def test_success_writes_nothing_to_stderr(self):
        for args in (("list", STOCK), ("total", STOCK), ("low", STOCK), ("value", STOCK, "A2")):
            result = run(*args)
            self.assertEqual((result.returncode, result.stderr), (0, ""), args)


if __name__ == "__main__":
    unittest.main()
