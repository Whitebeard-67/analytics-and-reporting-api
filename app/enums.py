"""The order statuses the dataset actually contains.

One definition, shared by the HTTP layer (which validates the query parameter
and documents it in OpenAPI) and the repository (which binds the value into a
`WHERE` clause). Splitting this into two lists is how a status gets accepted by
FastAPI and then silently matches nothing in SQL.

The values are the eight distinct values of `orders.order_status` in the Olist
dataset. They are an `Enum` subclassing `str`, so FastAPI treats a query
parameter as a documented enum and returns `422` for anything else, while the
value still behaves like a plain string for `order_status.value`.
"""

from enum import Enum


class OrderStatus(str, Enum):
    APPROVED = "approved"
    CANCELED = "canceled"
    CREATED = "created"
    DELIVERED = "delivered"
    INVOICED = "invoiced"
    PROCESSING = "processing"
    SHIPPED = "shipped"
    UNAVAILABLE = "unavailable"
