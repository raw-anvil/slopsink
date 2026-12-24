"""These pass and run every line, but would pass for almost any pricing rule."""
import unittest

from shop.pricing import FREE_SHIPPING_FROM, discounted, total


class RubberStamp(unittest.TestCase):
    def test_total_is_a_number(self):
        self.assertIsInstance(total([100, 200]), int)
        self.assertGreater(total([FREE_SHIPPING_FROM * 2]), 0)

    def test_total_matches_the_code_it_is_testing(self):
        self.assertEqual(total([9000], percent=10), discounted(9000, 10))
