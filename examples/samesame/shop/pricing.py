"""A made-up shop. Prices are whole cents."""

FREE_SHIPPING_FROM = 5000
SHIPPING = 400


def discounted(price: int, percent: int) -> int:
    """Round the discount down, in the shop's favour."""
    return price - price * percent // 100


def total(prices: list[int], percent: int = 0) -> int:
    goods = sum(discounted(p, percent) for p in prices)
    if goods >= FREE_SHIPPING_FROM:
        return goods
    return goods + SHIPPING
