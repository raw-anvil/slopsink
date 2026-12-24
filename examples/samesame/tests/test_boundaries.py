"""Additional probes for positive totals away from the exact free shipping threshold."""
import unittest

from shop.pricing import total


class ShippingRange(unittest.TestCase):
    def test_small_order_still_pays_shipping(self):
        self.assertEqual(total([1]), 401)

    def test_larger_orders_stay_free(self):
        self.assertEqual(total([5001]), 5001)
        self.assertEqual(total([4500, 5500]), 10000)
