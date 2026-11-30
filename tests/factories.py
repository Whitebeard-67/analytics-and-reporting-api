"""Fixtures helpers for building realistic-but-minimal rows in the test database."""

from datetime import datetime
from decimal import Decimal
from typing import List, Sequence, Tuple

from sqlalchemy.orm import Session

from app.models import Customer, Order, OrderItem, Product, Seller

CUSTOMER_ID = "c" * 32
SELLER_ID = "s" * 32
PRODUCT_ID = "p" * 32


def seed_revenue_rows(
    session: Session,
    prices: List[str],
    statuses: List[str] = None,
) -> None:
    """Insert `len(prices)` order items, one order per item.

    Parents (customer, seller, product) are created too, so the data would still
    be valid under a database that enforces foreign keys.
    """
    statuses = statuses or ["delivered"] * len(prices)

    session.add(Customer(customer_id=CUSTOMER_ID, customer_unique_id="u" * 32))
    session.add(Seller(seller_id=SELLER_ID))
    session.add(Product(product_id=PRODUCT_ID))

    for index, (price, status) in enumerate(zip(prices, statuses), start=1):
        order_id = f"{index:032d}"
        session.add(
            Order(order_id=order_id, customer_id=CUSTOMER_ID, order_status=status)
        )
        session.add(
            OrderItem(
                order_id=order_id,
                order_item_id=1,
                product_id=PRODUCT_ID,
                seller_id=SELLER_ID,
                price=Decimal(price),
                freight_value=Decimal("0.00"),
            )
        )

    session.commit()


def seed_monthly_rows(
    session: Session,
    items: Sequence[Tuple[datetime, Sequence[str]]],
    statuses: Sequence[str] = None,
) -> None:
    """Insert one order per `(purchase_timestamp, prices)` pair.

    Each price becomes a separate order item on the same order, so a month's
    total can combine several line items and one order can span several items.
    Order ids use an `m` prefix so they cannot collide with `seed_revenue_rows`.
    """
    statuses = list(statuses or ["delivered"] * len(items))

    session.add(Customer(customer_id=CUSTOMER_ID, customer_unique_id="u" * 32))
    session.add(Seller(seller_id=SELLER_ID))
    session.add(Product(product_id=PRODUCT_ID))

    for index, ((purchased_at, prices), status) in enumerate(
        zip(items, statuses), start=1
    ):
        order_id = f"m{index:031d}"
        session.add(
            Order(
                order_id=order_id,
                customer_id=CUSTOMER_ID,
                order_status=status,
                order_purchase_timestamp=purchased_at,
            )
        )
        for item_id, price in enumerate(prices, start=1):
            session.add(
                OrderItem(
                    order_id=order_id,
                    order_item_id=item_id,
                    product_id=PRODUCT_ID,
                    seller_id=SELLER_ID,
                    price=Decimal(price),
                    freight_value=Decimal("0.00"),
                )
            )

    session.commit()
