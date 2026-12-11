from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from measurements import read_values


class MeasurementsTest(TestCase):
    def test_sample(self):
        sample = Path(__file__).with_name("readings.csv")
        self.assertEqual(read_values(sample), [4, 7, 10])

    def test_empty_series(self):
        with TemporaryDirectory() as directory:
            empty = Path(directory) / "empty.csv"
            empty.write_text("label,value\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "at least one"):
                read_values(empty)
