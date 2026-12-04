import io
import unittest
from contextlib import redirect_stdout

from textkit import cli
from textkit.slug import is_slug, slugify
from textkit.wrap import wrap_paragraphs


class SlugTests(unittest.TestCase):
    def test_slugify(self):
        self.assertEqual(slugify("Nightly ETL (EU)"), "nightly-etl-eu")
        self.assertEqual(slugify("Café crème"), "cafe-creme")
        self.assertTrue(is_slug(slugify("A  B")))

    def test_empty(self):
        with self.assertRaises(ValueError):
            slugify("!!!")


class WrapTests(unittest.TestCase):
    def test_preformatted_kept(self):
        text = "  keep   this\n  as is"
        self.assertEqual(wrap_paragraphs(text, width=10), text)


class CliTests(unittest.TestCase):
    def run_cli(self, *args):
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = cli.main(list(args))
        return rc, buf.getvalue().strip()

    def test_seconds(self):
        self.assertEqual(self.run_cli("seconds", "1h30m"), (0, "5400.0"))

    def test_format(self):
        self.assertEqual(self.run_cli("format", "5400"), (0, "90m"))

    def test_bad_input(self):
        rc, _ = self.run_cli("seconds", "soon")
        self.assertEqual(rc, 1)


if __name__ == "__main__":
    unittest.main()
