"""add durable research jobs, forecast audit, and owner boundaries

Revision ID: d7f1e31f4a2c
Revises: cc311e694fad
Create Date: 2026-12-09
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "d7f1e31f4a2c"
down_revision: Union[str, Sequence[str], None] = "cc311e694fad"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("forecasts", sa.Column("owner_user_id", sa.String(length=80), server_default="local-user", nullable=False))
    op.create_index("ix_forecasts_owner_user_id", "forecasts", ["owner_user_id"], unique=False)
    op.add_column("forecast_outcomes", sa.Column("brier_score", sa.Float(), nullable=True))
    op.add_column("forecast_outcomes", sa.Column("log_loss", sa.Float(), nullable=True))
    op.add_column("shock_tests", sa.Column("owner_user_id", sa.String(length=80), server_default="local-user", nullable=False))
    op.create_index("ix_shock_tests_owner_user_id", "shock_tests", ["owner_user_id"], unique=False)

    op.create_table(
        "research_jobs",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("research_run_id", sa.String(length=36), nullable=False),
        sa.Column("status", sa.String(length=30), server_default="queued", nullable=False),
        sa.Column("attempts", sa.Integer(), server_default="0", nullable=False),
        sa.Column("available_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("locked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("locked_by", sa.String(length=120), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["research_run_id"], ["research_runs.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.CheckConstraint("status IN ('queued','running','completed','failed')", name="ck_research_job_status"),
    )
    op.create_index("ix_research_jobs_research_run_id", "research_jobs", ["research_run_id"], unique=True)
    op.create_index("ix_research_jobs_status", "research_jobs", ["status"], unique=False)
    op.create_index("ix_research_jobs_available_at", "research_jobs", ["available_at"], unique=False)
    op.create_index("ix_research_jobs_status_available", "research_jobs", ["status", "available_at"], unique=False)

    op.create_table(
        "research_run_sources",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("research_run_id", sa.String(length=36), nullable=False),
        sa.Column("source_document_id", sa.String(length=36), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["research_run_id"], ["research_runs.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["source_document_id"], ["source_documents.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("research_run_id", "source_document_id", name="uq_research_run_source"),
    )
    op.create_index("ix_research_run_sources_research_run_id", "research_run_sources", ["research_run_id"], unique=False)
    op.create_index("ix_research_run_sources_source_document_id", "research_run_sources", ["source_document_id"], unique=False)

    op.create_table(
        "forecast_audit_events",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("forecast_id", sa.String(length=36), nullable=False),
        sa.Column("event_type", sa.String(length=30), nullable=False),
        sa.Column("payload_json", sa.JSON(), nullable=False),
        sa.Column("content_hash", sa.String(length=80), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["forecast_id"], ["forecasts.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_forecast_audit_events_forecast_id", "forecast_audit_events", ["forecast_id"], unique=False)
    op.create_index("ix_forecast_audit_events_forecast_created", "forecast_audit_events", ["forecast_id", "created_at"], unique=False)

    op.create_unique_constraint("uq_market_snapshot_observation", "market_snapshots", ["instrument_id", "source_provider", "timestamp", "data_type"])


def downgrade() -> None:
    op.drop_constraint("uq_market_snapshot_observation", "market_snapshots", type_="unique")
    op.drop_index("ix_forecast_audit_events_forecast_created", table_name="forecast_audit_events")
    op.drop_index("ix_forecast_audit_events_forecast_id", table_name="forecast_audit_events")
    op.drop_table("forecast_audit_events")
    op.drop_index("ix_research_run_sources_source_document_id", table_name="research_run_sources")
    op.drop_index("ix_research_run_sources_research_run_id", table_name="research_run_sources")
    op.drop_table("research_run_sources")
    op.drop_index("ix_research_jobs_status_available", table_name="research_jobs")
    op.drop_index("ix_research_jobs_available_at", table_name="research_jobs")
    op.drop_index("ix_research_jobs_status", table_name="research_jobs")
    op.drop_index("ix_research_jobs_research_run_id", table_name="research_jobs")
    op.drop_table("research_jobs")
    op.drop_index("ix_shock_tests_owner_user_id", table_name="shock_tests")
    op.drop_column("shock_tests", "owner_user_id")
    op.drop_column("forecast_outcomes", "log_loss")
    op.drop_column("forecast_outcomes", "brier_score")
    op.drop_index("ix_forecasts_owner_user_id", table_name="forecasts")
    op.drop_column("forecasts", "owner_user_id")
