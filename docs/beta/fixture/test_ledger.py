"""Baseline assertions for the disposable beta-test fixture."""

import unittest

from ledger import SAMPLE, total


class LedgerTests(unittest.TestCase):
    def test_total(self):
        self.assertEqual(total(SAMPLE), 10)

    def test_empty_total(self):
        self.assertEqual(total([]), 0)


if __name__ == "__main__":
    unittest.main()
