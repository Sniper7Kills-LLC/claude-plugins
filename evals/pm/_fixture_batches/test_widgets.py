import contextlib
import io
import os
import tempfile
import unittest

import widgets


def run(*argv):
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = widgets.main(list(argv))
    return code, out.getvalue(), err.getvalue()


class WidgetsTest(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = os.path.join(self.directory.name, "stock.txt")
        with open(self.path, "w") as handle:
            handle.write("bolt 3\n\nnut 9\n")

    def test_count_skips_empty_lines(self):
        self.assertEqual(run("count", self.path), (0, "2\n", ""))

    def test_total_adds_the_quantities(self):
        self.assertEqual(run("total", self.path), (0, "12\n", ""))

    def test_total_rejects_a_missing_file(self):
        code, _, err = run("total", self.path + ".gone")
        self.assertEqual((code, "cannot read" in err), (2, True))

    def test_names_prints_each_name(self):
        self.assertEqual(run("names", self.path), (0, "bolt\nnut\n", ""))

    def test_find_uses_the_exact_case(self):
        self.assertEqual(run("find", self.path, "Bolt"), (0, "", ""))

    def test_low_lists_small_quantities(self):
        self.assertEqual(run("low", self.path), (0, "bolt\n", ""))

    def test_low_rejects_a_missing_file(self):
        code, _, err = run("low", self.path + ".gone")
        self.assertEqual((code, "cannot read" in err), (2, True))


if __name__ == "__main__":
    unittest.main()
