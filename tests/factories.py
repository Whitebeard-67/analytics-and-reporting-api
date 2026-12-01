"""Fixtures helpers for building realistic-but-minimal rows in the test database."""

from datetime import datetime
from decimal import Decimal
from typing import List, Optional, Sequence, Tuple

from sqlalchemy.orm import Session

from app.models import (
    CategoryTranslation,
    Customer,
    Order,
    OrderItem,
    OrderPayment,
    OrderReview,
    Product,
    Seller,
)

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


def seed_order_item_rows(
    session: Session,
    rows: Sequence[Tuple[str, str, str, str]],
) -> None:
    """Insert order items grouped into orders.

    `rows` is `(order_key, product_key, price, freight)`. Rows sharing an
    `order_key` land on the same order with ascending `order_item_id`, so a test
    can express "this order has three items". Product keys are per-order unique
    only by convention here: the metrics under test read `order_items` alone, so
    product identity does not need to be distinct.
    """
    session.add(Customer(customer_id=CUSTOMER_ID, customer_unique_id="u" * 32))
    session.add(Seller(seller_id=SELLER_ID))

    order_ids = {}
    sequences = {}
    products = {}

    for order_key, product_key, price, freight in rows:
        if order_key not in order_ids:
            index = len(order_ids) + 1
            order_id = f"v{index:031d}"
            session.add(
                Order(
                    order_id=order_id,
                    customer_id=CUSTOMER_ID,
                    order_status="delivered",
                )
            )
            order_ids[order_key] = order_id
            sequences[order_key] = 0

        if product_key not in products:
            product_id = f"o{len(products) + 1:031d}"
            session.add(Product(product_id=product_id))
            products[product_key] = product_id

        sequences[order_key] += 1
        session.add(
            OrderItem(
                order_id=order_ids[order_key],
                order_item_id=sequences[order_key],
                product_id=products[product_key],
                seller_id=SELLER_ID,
                price=Decimal(price),
                freight_value=Decimal(freight),
            )
        )

    session.commit()


def seed_product_rows(
    session: Session,
    rows: Sequence[Tuple[str, Optional[str], Optional[str], str]],
    statuses: Optional[Sequence[str]] = None,
) -> None:
    """Insert order items for top-product tests.

    `rows` is `(product_key, category, english, price)`. Rows sharing a
    `product_key` land on the **same** product with one order each, which is how
    a product earns several sold units; different keys create different products.
    The first row seen for a key fixes its category. A translation row is created
    on demand when `english` is given.

    `statuses`, when given, sets the `order_status` of each row's order in the
    same positional order (one order per row), which is what lets a test compare
    the all-status ranking with a status-filtered one. The default stays
    `delivered`.
    """
    statuses = statuses or ["delivered"] * len(rows)
    session.add(Customer(customer_id=CUSTOMER_ID, customer_unique_id="u" * 32))
    session.add(Seller(seller_id=SELLER_ID))

    products = {}
    translations = set()

    for index, (key, category, english, price) in enumerate(rows, start=1):
        status = statuses[index - 1]
        if key not in products:
            product_id = f"t{len(products) + 1:031d}"
            session.add(
                Product(product_id=product_id, product_category_name=category)
            )
            if (
                category is not None
                and english is not None
                and (category, english) not in translations
            ):
                session.add(
                    CategoryTranslation(
                        product_category_name=category,
                        product_category_name_english=english,
                    )
                )
                translations.add((category, english))
            products[key] = product_id

        order_id = f"z{index:031d}"
        session.add(
            Order(
                order_id=order_id,
                customer_id=CUSTOMER_ID,
                order_status=status,
            )
        )
        session.add(
            OrderItem(
                order_id=order_id,
                order_item_id=1,
                product_id=products[key],
                seller_id=SELLER_ID,
                price=Decimal(price),
                freight_value=Decimal("0.00"),
            )
        )

    session.commit()


def seed_delivery_rows(
    session: Session,
    rows: Sequence[Tuple[str, Optional[datetime], Optional[datetime], Optional[datetime]]],
) -> None:
    """Insert orders for delivery tests.

    `rows` is `(order_status, purchase, delivered_customer_date, estimated_date)`,
    with `None` for a missing timestamp. Missing timestamps are the point of the
    metric, so the factory must be able to express them rather than defaulting to
    a value.
    """
    for index, (status, purchase, delivered, estimated) in enumerate(rows, start=1):
        customer_id = f"d{index:031d}"
        order_id = f"w{index:031d}"
        session.add(
            Customer(customer_id=customer_id, customer_unique_id=customer_id)
        )
        session.add(
            Order(
                order_id=order_id,
                customer_id=customer_id,
                order_status=status,
                order_purchase_timestamp=purchase,
                order_delivered_customer_date=delivered,
                order_estimated_delivery_date=estimated,
            )
        )

    session.commit()


def seed_payment_rows(
    session: Session,
    rows: Sequence[Tuple[str, str, int, str]],
) -> None:
    """Insert payment rows; `rows` is `(order_key, payment_type, installments, value)`.

    `order_key` is a test-local label, not an order id: rows sharing a key land on
    the same order with ascending `payment_sequential`, so a test can express
    "this order was paid with a credit card and a voucher" without hand-writing
    ids. `value` is a string so the amount is built as an exact `Decimal`.
    """
    order_ids = {}
    sequences = {}

    for order_key, payment_type, installments, value in rows:
        if order_key not in order_ids:
            index = len(order_ids) + 1
            customer_id = f"p{index:031d}"
            order_id = f"q{index:031d}"
            session.add(
                Customer(customer_id=customer_id, customer_unique_id=customer_id)
            )
            session.add(
                Order(
                    order_id=order_id,
                    customer_id=customer_id,
                    order_status="delivered",
                )
            )
            order_ids[order_key] = order_id
            sequences[order_key] = 0

        sequences[order_key] += 1
        session.add(
            OrderPayment(
                order_id=order_ids[order_key],
                payment_sequential=sequences[order_key],
                payment_type=payment_type,
                payment_installments=installments,
                payment_value=Decimal(value),
            )
        )

    session.commit()


def seed_review_rows(session: Session, scores: Sequence[Optional[int]]) -> None:
    """Insert one order review per score in `scores`.

    Each review gets its own order (and customer) so the factory never depends on
    how `order_reviews` is keyed. A `None` entry creates a row with a NULL score,
    which the schema allows even though the loaded data has none.
    """
    for index, score in enumerate(scores, start=1):
        customer_id = f"r{index:031d}"
        order_id = f"e{index:031d}"
        session.add(
            Customer(customer_id=customer_id, customer_unique_id=customer_id)
        )
        session.add(
            Order(order_id=order_id, customer_id=customer_id, order_status="delivered")
        )
        session.add(
            OrderReview(
                review_id=f"v{index:031d}",
                order_id=order_id,
                review_score=score,
            )
        )

    session.commit()


def seed_customer_orders(
    session: Session,
    rows: Sequence[Tuple[str, Sequence[str]]],
) -> None:
    """Insert one customer record and one order per status for each customer.

    `rows` is `(customer_unique_id, [order_status, ...])`. Each order gets its
    own `customer_id`, which is what the real dataset does: `customer_id`
    identifies a customer *record* tied to a single order, while
    `customer_unique_id` is the person. So a customer with three statuses here has
    three physical records and three orders, and any query grouping by
    `customer_id` would wrongly see three one-time buyers.
    """
    for customer_index, (unique_id, statuses) in enumerate(rows, start=1):
        padded_unique_id = str(unique_id).ljust(32, "0")
        for order_index, status in enumerate(statuses, start=1):
            customer_id = f"u{customer_index:03d}{order_index:028d}"
            order_id = f"o{customer_index:03d}{order_index:028d}"
            session.add(
                Customer(
                    customer_id=customer_id,
                    customer_unique_id=padded_unique_id,
                )
            )
            session.add(
                Order(
                    order_id=order_id,
                    customer_id=customer_id,
                    order_status=status,
                )
            )

    session.commit()


def seed_category_rows(
    session: Session,
    rows: Sequence[Tuple[str, Optional[str], Optional[str], str]],
) -> None:
    """Insert one order item per `(price, category, english, status)` tuple.

    Each item gets its own product, so two rows with the same Portuguese
    category exercise the `GROUP BY` rather than collapsing in the fixture. A
    translation row is created once per distinct `(category, english)` pair; pass
    `english=None` to create a category with no translation at all, and
    `category=None` for a product with no category.
    """
    session.add(Customer(customer_id=CUSTOMER_ID, customer_unique_id="u" * 32))
    session.add(Seller(seller_id=SELLER_ID))

    translations = set()
    for index, (price, category, english, status) in enumerate(rows, start=1):
        if category is not None and english is not None:
            if (category, english) not in translations:
                session.add(
                    CategoryTranslation(
                        product_category_name=category,
                        product_category_name_english=english,
                    )
                )
                translations.add((category, english))

        product_id = f"c{index:031d}"
        order_id = f"k{index:031d}"
        session.add(
            Product(product_id=product_id, product_category_name=category)
        )
        session.add(
            Order(order_id=order_id, customer_id=CUSTOMER_ID, order_status=status)
        )
        session.add(
            OrderItem(
                order_id=order_id,
                order_item_id=1,
                product_id=product_id,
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
