import os
import tempfile
import unittest

import app


def stock(text):
    handle = tempfile.NamedTemporaryFile("w", delete=False)
    handle.write(text)
    handle.close()
    return handle.name


class PageTest(unittest.TestCase):
    def test_page_counts_the_widgets(self):
        path = stock("bolt 4\nnut 9\n")
        try:
            self.assertIn("Widgets: 2", app.page(path))
        finally:
            os.unlink(path)


if __name__ == "__main__":
    unittest.main()
