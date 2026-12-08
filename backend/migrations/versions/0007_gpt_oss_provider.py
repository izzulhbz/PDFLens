"""Allow "gpt_oss" as the provider of an answer or summary.

Revision ID: 0007
Revises: 0006
Create Date: 2026-12-08

A third local provider: OpenAI's open-weight reasoning model gpt-oss, on
the same host Ollama as "ollama_gpu". Like 0004, the provider CHECK
constraints are dropped and recreated with the new name in the list.
The names are wrapped in op.f() so Alembic uses them as they are instead of
adding the naming convention's prefix again (see 0005).
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_CONSTRAINTS = [
    # (constraint, table, column)
    ("ck_queries_provider_valid", "queries", "provider"),
    ("ck_documents_summary_provider_valid", "documents", "summary_provider"),
]


def _replace(names: str) -> None:
    for constraint, table, column in _CONSTRAINTS:
        op.drop_constraint(op.f(constraint), table, type_="check")
        op.create_check_constraint(
            op.f(constraint), table, f"{column} IS NULL OR {column} IN ({names})"
        )


def upgrade() -> None:
    _replace("'anthropic', 'gpt_oss', 'ollama_gpu', 'ollama', 'mock'")


def downgrade() -> None:
    # Fails if any row already records "gpt_oss", rather than losing it.
    _replace("'anthropic', 'ollama_gpu', 'ollama', 'mock'")
