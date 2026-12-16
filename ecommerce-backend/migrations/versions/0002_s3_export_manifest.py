"""S3 export: upload manifest, export exclusions, batch types, payments.batch_id

Additive only - no existing rows are deleted or rewritten except:
  * payments.batch_id is backfilled from the payment's order (same batch it was exported with);
  * simulation_batches.batch_type defaults to 'simulation' for existing batches.

Revision ID: 0002_s3_export
Revises: 0001_initial
Create Date: 2026-11-09
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002_s3_export"
down_revision: str | None = "0001_initial"
branch_labels: Sequence[str] | None = None
depends_on: Sequence[str] | None = None

TS = sa.DateTime(timezone=True)


def upgrade() -> None:
    # ---- simulation_batches: batch type, relaxed fields for non-simulation batches ----
    op.add_column(
        "simulation_batches",
        sa.Column("batch_type", sa.String(20), server_default="simulation", nullable=False),
    )
    op.create_check_constraint(
        "ck_simulation_batches_batch_type_valid",
        "simulation_batches",
        "batch_type IN ('simulation', 'api_activity', 'catalog_snapshot')",
    )
    op.drop_constraint("ck_simulation_batches_requested_count_positive", "simulation_batches", type_="check")
    op.create_check_constraint(
        "ck_simulation_batches_requested_count_non_negative", "simulation_batches", "requested_count >= 0"
    )
    op.alter_column("simulation_batches", "seed", existing_type=sa.BigInteger(), nullable=True)
    op.alter_column("simulation_batches", "days_back", existing_type=sa.Integer(), nullable=True)

    # ---- payments.batch_id (payments made later through the API get their own export batch) ----
    op.add_column("payments", sa.Column("batch_id", sa.String(32), nullable=True))
    op.create_foreign_key(
        "fk_payments_batch_id_simulation_batches", "payments", "simulation_batches", ["batch_id"], ["batch_id"]
    )
    op.create_index("ix_payments_batch_id", "payments", ["batch_id"])
    op.execute(
        "UPDATE payments p SET batch_id = o.batch_id FROM orders o "
        "WHERE o.order_id = p.order_id AND o.batch_id IS NOT NULL AND p.batch_id IS NULL"
    )

    # ---- upload manifest ----
    op.create_table(
        "export_files",
        sa.Column("file_id", sa.Uuid(), nullable=False),
        sa.Column("batch_id", sa.String(32), nullable=False),
        sa.Column("dataset", sa.String(32), nullable=False),
        sa.Column("local_path", sa.String(512), nullable=False),
        sa.Column("s3_key", sa.String(512), nullable=False),
        sa.Column("upload_order", sa.Integer(), nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("next_attempt_at", TS, nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("etag", sa.String(128), nullable=True),
        sa.Column("uploaded_at", TS, nullable=True),
        sa.Column("created_at", TS, server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", TS, server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("file_id", name="pk_export_files"),
        sa.ForeignKeyConstraint(
            ["batch_id"], ["simulation_batches.batch_id"], name="fk_export_files_batch_id_simulation_batches"
        ),
        sa.UniqueConstraint("local_path", name="uq_export_files_local_path"),
        sa.UniqueConstraint("s3_key", name="uq_export_files_s3_key"),
        sa.CheckConstraint(
            "status IN ('pending', 'uploaded', 'failed', 'excluded')", name="ck_export_files_status_valid"
        ),
        sa.CheckConstraint("attempts >= 0", name="ck_export_files_attempts_non_negative"),
        sa.CheckConstraint("size_bytes >= 0", name="ck_export_files_size_non_negative"),
    )
    op.create_index("ix_export_files_batch_id", "export_files", ["batch_id"])
    op.create_index("ix_export_files_status", "export_files", ["status"])

    # ---- records deliberately kept out of API-activity batches ----
    op.create_table(
        "export_exclusions",
        sa.Column("entity_type", sa.String(16), nullable=False),
        sa.Column("entity_id", sa.String(64), nullable=False),
        sa.Column("reason", sa.String(64), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("excluded_at", TS, server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("entity_type", "entity_id", name="pk_export_exclusions"),
        sa.CheckConstraint(
            "entity_type IN ('customer', 'order', 'payment', 'event')", name="ck_export_exclusions_entity_type_valid"
        ),
    )


def downgrade() -> None:
    op.drop_table("export_exclusions")
    op.drop_table("export_files")
    op.drop_index("ix_payments_batch_id", table_name="payments")
    op.drop_constraint("fk_payments_batch_id_simulation_batches", "payments", type_="foreignkey")
    op.drop_column("payments", "batch_id")
    op.alter_column("simulation_batches", "days_back", existing_type=sa.Integer(), nullable=False)
    op.alter_column("simulation_batches", "seed", existing_type=sa.BigInteger(), nullable=False)
    op.drop_constraint("ck_simulation_batches_requested_count_non_negative", "simulation_batches", type_="check")
    op.create_check_constraint(
        "ck_simulation_batches_requested_count_positive", "simulation_batches", "requested_count > 0"
    )
    op.drop_constraint("ck_simulation_batches_batch_type_valid", "simulation_batches", type_="check")
    op.drop_column("simulation_batches", "batch_type")
