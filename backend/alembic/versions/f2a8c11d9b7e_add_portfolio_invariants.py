"""enforce non-negative paper portfolio balances

Revision ID: f2a8c11d9b7e
Revises: d7f1e31f4a2c
Create Date: 2026-12-10
"""

from typing import Sequence, Union

from alembic import op


revision: str = "f2a8c11d9b7e"
down_revision: Union[str, Sequence[str], None] = "d7f1e31f4a2c"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_check_constraint(
        "ck_portfolio_starting_cash_positive",
        "portfolios",
        "starting_cash > 0",
    )
    op.create_check_constraint(
        "ck_portfolio_cash_non_negative",
        "portfolios",
        "cash >= 0",
    )


def downgrade() -> None:
    op.drop_constraint("ck_portfolio_cash_non_negative", "portfolios", type_="check")
    op.drop_constraint("ck_portfolio_starting_cash_positive", "portfolios", type_="check")
