"""Bloqueos seguidos del PIN.

Revision ID: e8a4c9f26b71
Revises: d7f3b8e15a60
Create Date: 2026-12-12 19:00

Cuenta los bloqueos seguidos del perfil, para que cada uno dure el doble que el anterior. Vuelve
a 0 con un ingreso correcto o con un PIN nuevo.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "e8a4c9f26b71"
down_revision: str | None = "d7f3b8e15a60"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("ALTER TABLE estudiante ADD COLUMN pin_bloqueos smallint NOT NULL DEFAULT 0")


def downgrade() -> None:
    op.execute("ALTER TABLE estudiante DROP COLUMN pin_bloqueos")
