"""initial e-commerce schema with transactional outbox

Revision ID: 0001_initial
Revises:
Create Date: 2026-11-09
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0001_initial"
down_revision: str | None = None
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None

TS = sa.DateTime(timezone=True)
MONEY = sa.Numeric(12, 2)


def _batch_fk(table: str) -> sa.ForeignKeyConstraint:
    col = "exported_batch_id" if table == "products" else "batch_id"
    return sa.ForeignKeyConstraint(
        [col], ["simulation_batches.batch_id"], name=f"fk_{table}_{col}_simulation_batches"
    )


def upgrade() -> None:
    op.create_table(
        "simulation_batches",
        sa.Column("batch_id", sa.String(32), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("requested_count", sa.Integer(), nullable=False),
        sa.Column("seed", sa.BigInteger(), nullable=False),
        sa.Column("days_back", sa.Integer(), nullable=False),
        sa.Column("started_at", TS, nullable=False),
        sa.Column("completed_at", TS, nullable=True),
        sa.Column("summary", postgresql.JSONB(), nullable=True),
        sa.Column("output_files", postgresql.JSONB(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.PrimaryKeyConstraint("batch_id", name="pk_simulation_batches"),
        sa.CheckConstraint(
            "status IN ('running', 'completed', 'export_failed')", name="ck_simulation_batches_status_valid"
        ),
        sa.CheckConstraint("requested_count > 0", name="ck_simulation_batches_requested_count_positive"),
    )

    op.create_table(
        "customers",
        sa.Column("customer_id", sa.Uuid(), nullable=False),
        sa.Column("first_name", sa.String(100), nullable=False),
        sa.Column("last_name", sa.String(100), nullable=False),
        sa.Column("email", sa.String(255), nullable=False),
        sa.Column("phone", sa.String(20), nullable=False),
        sa.Column("city", sa.String(100), nullable=False),
        sa.Column("country", sa.String(100), nullable=False),
        sa.Column("registered_at", TS, nullable=False),
        sa.Column("batch_id", sa.String(32), nullable=True),
        sa.Column("created_at", TS, server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("customer_id", name="pk_customers"),
        sa.UniqueConstraint("email", name="uq_customers_email"),
        _batch_fk("customers"),
    )
    op.create_index("ix_customers_registered_at", "customers", ["registered_at"])
    op.create_index("ix_customers_batch_id", "customers", ["batch_id"])

    op.create_table(
        "products",
        sa.Column("product_id", sa.Uuid(), nullable=False),
        sa.Column("sku", sa.String(32), nullable=False),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("category", sa.String(50), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("price", MONEY, nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("stock_quantity", sa.Integer(), nullable=False),
        sa.Column("created_at", TS, nullable=False),
        sa.Column("updated_at", TS, server_default=sa.func.now(), nullable=False),
        sa.Column("exported_batch_id", sa.String(32), nullable=True),
        sa.PrimaryKeyConstraint("product_id", name="pk_products"),
        sa.UniqueConstraint("sku", name="uq_products_sku"),
        sa.CheckConstraint("price > 0", name="ck_products_price_positive"),
        sa.CheckConstraint("stock_quantity >= 0", name="ck_products_stock_non_negative"),
        sa.CheckConstraint("char_length(currency) = 3", name="ck_products_currency_format"),
        _batch_fk("products"),
    )
    op.create_index("ix_products_category", "products", ["category"])
    op.create_index("ix_products_exported_batch_id", "products", ["exported_batch_id"])

    op.create_table(
        "orders",
        sa.Column("order_id", sa.Uuid(), nullable=False),
        sa.Column("customer_id", sa.Uuid(), nullable=False),
        sa.Column("order_ts", TS, nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("subtotal", MONEY, nullable=False),
        sa.Column("discount", MONEY, nullable=False),
        sa.Column("tax", MONEY, nullable=False),
        sa.Column("total_amount", MONEY, nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("correlation_id", sa.String(64), nullable=False),
        sa.Column("batch_id", sa.String(32), nullable=True),
        sa.Column("created_at", TS, server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", TS, server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("order_id", name="pk_orders"),
        sa.ForeignKeyConstraint(["customer_id"], ["customers.customer_id"], name="fk_orders_customer_id_customers"),
        _batch_fk("orders"),
        sa.CheckConstraint(
            "status IN ('pending', 'confirmed', 'shipped', 'delivered', 'cancelled')", name="ck_orders_status_valid"
        ),
        sa.CheckConstraint(
            "subtotal >= 0 AND discount >= 0 AND tax >= 0 AND total_amount >= 0",
            name="ck_orders_amounts_non_negative",
        ),
        sa.CheckConstraint("discount <= subtotal", name="ck_orders_discount_within_subtotal"),
        sa.CheckConstraint("total_amount = subtotal - discount + tax", name="ck_orders_total_consistent"),
        sa.CheckConstraint("char_length(currency) = 3", name="ck_orders_currency_format"),
    )
    op.create_index("ix_orders_customer_id", "orders", ["customer_id"])
    op.create_index("ix_orders_order_ts", "orders", ["order_ts"])
    op.create_index("ix_orders_status", "orders", ["status"])
    op.create_index("ix_orders_batch_id", "orders", ["batch_id"])

    op.create_table(
        "order_items",
        sa.Column("order_item_id", sa.Uuid(), nullable=False),
        sa.Column("order_id", sa.Uuid(), nullable=False),
        sa.Column("product_id", sa.Uuid(), nullable=False),
        sa.Column("line_number", sa.Integer(), nullable=False),
        sa.Column("quantity", sa.Integer(), nullable=False),
        sa.Column("unit_price", MONEY, nullable=False),
        sa.Column("item_total", MONEY, nullable=False),
        sa.PrimaryKeyConstraint("order_item_id", name="pk_order_items"),
        sa.ForeignKeyConstraint(
            ["order_id"], ["orders.order_id"], name="fk_order_items_order_id_orders", ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["product_id"], ["products.product_id"], name="fk_order_items_product_id_products"),
        sa.UniqueConstraint("order_id", "product_id", name="uq_order_items_order_product"),
        sa.CheckConstraint("quantity > 0", name="ck_order_items_quantity_positive"),
        sa.CheckConstraint("unit_price > 0", name="ck_order_items_unit_price_positive"),
        sa.CheckConstraint("item_total = quantity * unit_price", name="ck_order_items_item_total_consistent"),
        sa.CheckConstraint("line_number > 0", name="ck_order_items_line_number_positive"),
    )
    op.create_index("ix_order_items_order_id", "order_items", ["order_id"])
    op.create_index("ix_order_items_product_id", "order_items", ["product_id"])

    op.create_table(
        "payments",
        sa.Column("payment_id", sa.Uuid(), nullable=False),
        sa.Column("order_id", sa.Uuid(), nullable=False),
        sa.Column("payment_method", sa.String(20), nullable=False),
        sa.Column("payment_status", sa.String(20), nullable=False),
        sa.Column("amount", MONEY, nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("transaction_reference", sa.String(40), nullable=False),
        sa.Column("failure_reason", sa.String(64), nullable=True),
        sa.Column("payment_ts", TS, nullable=False),
        sa.Column("created_at", TS, server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", TS, server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("payment_id", name="pk_payments"),
        sa.ForeignKeyConstraint(["order_id"], ["orders.order_id"], name="fk_payments_order_id_orders"),
        sa.UniqueConstraint("transaction_reference", name="uq_payments_transaction_reference"),
        sa.CheckConstraint(
            "payment_method IN ('upi', 'credit_card', 'debit_card', 'net_banking', 'wallet')",
            name="ck_payments_method_valid",
        ),
        sa.CheckConstraint(
            "payment_status IN ('succeeded', 'failed', 'refunded')", name="ck_payments_status_valid"
        ),
        sa.CheckConstraint("amount > 0", name="ck_payments_amount_positive"),
        sa.CheckConstraint(
            "(payment_status = 'failed') = (failure_reason IS NOT NULL)",
            name="ck_payments_failure_reason_matches_status",
        ),
    )
    op.create_index("ix_payments_order_id", "payments", ["order_id"])
    op.create_index("ix_payments_payment_status", "payments", ["payment_status"])
    op.create_index("ix_payments_payment_ts", "payments", ["payment_ts"])

    op.create_table(
        "outbox_events",
        sa.Column("event_id", sa.Uuid(), nullable=False),
        sa.Column("sequence_no", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("event_type", sa.String(64), nullable=False),
        sa.Column("aggregate_type", sa.String(32), nullable=False),
        sa.Column("entity_id", sa.String(64), nullable=False),
        sa.Column("event_ts", TS, nullable=False),
        sa.Column("payload", postgresql.JSONB(), nullable=False),
        sa.Column("schema_version", sa.String(10), nullable=False),
        sa.Column("correlation_id", sa.String(64), nullable=False),
        sa.Column("batch_id", sa.String(32), nullable=True),
        sa.Column("created_at", TS, server_default=sa.func.now(), nullable=False),
        sa.Column("published_at", TS, nullable=True),
        sa.PrimaryKeyConstraint("event_id", name="pk_outbox_events"),
        sa.UniqueConstraint("sequence_no", name="uq_outbox_events_sequence_no"),
        _batch_fk("outbox_events"),
    )
    op.create_index("ix_outbox_events_event_type", "outbox_events", ["event_type"])
    op.create_index("ix_outbox_events_entity_id", "outbox_events", ["entity_id"])
    op.create_index("ix_outbox_events_event_ts", "outbox_events", ["event_ts"])
    op.create_index("ix_outbox_events_correlation_id", "outbox_events", ["correlation_id"])
    op.create_index("ix_outbox_events_batch_id", "outbox_events", ["batch_id"])
    op.create_index("ix_outbox_events_published_at", "outbox_events", ["published_at"])


def downgrade() -> None:
    op.drop_table("outbox_events")
    op.drop_table("payments")
    op.drop_table("order_items")
    op.drop_table("orders")
    op.drop_table("products")
    op.drop_table("customers")
    op.drop_table("simulation_batches")
