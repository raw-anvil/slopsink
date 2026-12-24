"""Expected values are worked out by hand from the rules, not copied from a run."""
import unittest

from shop.pricing import total


class Guards(unittest.TestCase):
    def test_free_shipping_starts_exactly_at_5000(self):
        self.assertEqual(total([5000]), 5000)
        self.assertEqual(total([4999]), 5399)  # 4999 + 400

    def test_discount_is_rounded_down_per_item(self):
        # 10% of 999 is 99.9, so 99 comes off each: 900 + 900 + 400 shipping
        self.assertEqual(total([999, 999], percent=10), 2200)
