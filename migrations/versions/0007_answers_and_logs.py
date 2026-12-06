"""Saved answers (what the user told the auto-apply agent, reused on later applications) and each
application's step log, screenshots and open questions.

Revision ID: 0007_answers_and_logs
Revises: 0006_agent_runs
Create Date: 2026-12-06
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0007_answers_and_logs"
down_revision: str | None = "0006_agent_runs"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("applications") as batch:
        batch.add_column(sa.Column("action_log", sa.JSON(), nullable=True))
        batch.add_column(sa.Column("screenshots", sa.JSON(), nullable=True))
        batch.add_column(sa.Column("open_questions", sa.JSON(), nullable=True))
    op.create_table(
        "saved_answers",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("question", sa.Text(), nullable=False),
        sa.Column("question_key", sa.String(), nullable=False),
        sa.Column("answer", sa.Text(), nullable=False),
        sa.Column("company", sa.String(), nullable=True),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("ai_written", sa.Boolean(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_saved_answers_user_id", "saved_answers", ["user_id"])
    op.create_index("ix_saved_answers_question_key", "saved_answers", ["question_key"])


def downgrade() -> None:
    op.drop_index("ix_saved_answers_question_key", table_name="saved_answers")
    op.drop_index("ix_saved_answers_user_id", table_name="saved_answers")
    op.drop_table("saved_answers")
    with op.batch_alter_table("applications") as batch:
        batch.drop_column("open_questions")
        batch.drop_column("screenshots")
        batch.drop_column("action_log")
