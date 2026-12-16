from enum import StrEnum


class OrderStatus(StrEnum):
    PENDING = "pending"
    CONFIRMED = "confirmed"
    SHIPPED = "shipped"
    DELIVERED = "delivered"
    CANCELLED = "cancelled"


class PaymentStatus(StrEnum):
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    REFUNDED = "refunded"


class PaymentMethod(StrEnum):
    UPI = "upi"
    CREDIT_CARD = "credit_card"
    DEBIT_CARD = "debit_card"
    NET_BANKING = "net_banking"
    WALLET = "wallet"


class EventType(StrEnum):
    CUSTOMER_CREATED = "customer_created"
    PRODUCT_CREATED = "product_created"
    PRODUCT_RESTOCKED = "product_restocked"
    ORDER_CREATED = "order_created"
    ORDER_CONFIRMED = "order_confirmed"
    ORDER_SHIPPED = "order_shipped"
    ORDER_DELIVERED = "order_delivered"
    ORDER_CANCELLED = "order_cancelled"
    PAYMENT_SUCCEEDED = "payment_succeeded"
    PAYMENT_FAILED = "payment_failed"
    PAYMENT_REFUNDED = "payment_refunded"


class BatchStatus(StrEnum):
    RUNNING = "running"
    COMPLETED = "completed"
    EXPORT_FAILED = "export_failed"


class BatchType(StrEnum):
    SIMULATION = "simulation"  # POST /simulate/orders
    API_ACTIVITY = "api_activity"  # records created through individual API calls, batched by the worker
    CATALOG_SNAPSHOT = "catalog_snapshot"  # one-off full product catalogue export


class ExportStatus(StrEnum):
    PENDING = "pending"  # waiting for (another) upload attempt
    UPLOADED = "uploaded"  # object verified in S3
    FAILED = "failed"  # gave up (max attempts, conflict or local file problem); can be re-queued
    EXCLUDED = "excluded"  # deliberately not uploaded (e.g. S3 export disabled when the batch was written)


class ExclusionEntity(StrEnum):
    CUSTOMER = "customer"
    ORDER = "order"
    PAYMENT = "payment"
    EVENT = "event"


def sql_in(column: str, enum: type[StrEnum]) -> str:
    """Build a CHECK constraint expression restricting `column` to the enum's values."""
    values = ", ".join(f"'{member.value}'" for member in enum)
    return f"{column} IN ({values})"
