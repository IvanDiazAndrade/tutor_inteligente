"""Versión de los tokens.

Revision ID: f1b6d3a8c204
Revises: e8a4c9f26b71
Create Date: 2026-12-13 09:00

Cada token lleva la versión de su cuenta. Al cambiar el PIN o la contraseña la versión sube, y los
tokens anteriores dejan de servir. Los emitidos antes de esta migración valen como versión 0.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "f1b6d3a8c204"
down_revision: str | None = "e8a4c9f26b71"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("ALTER TABLE apoderado ADD COLUMN token_version integer NOT NULL DEFAULT 0")
    op.execute("ALTER TABLE estudiante ADD COLUMN token_version integer NOT NULL DEFAULT 0")


def downgrade() -> None:
    op.execute("ALTER TABLE estudiante DROP COLUMN token_version")
    op.execute("ALTER TABLE apoderado DROP COLUMN token_version")
