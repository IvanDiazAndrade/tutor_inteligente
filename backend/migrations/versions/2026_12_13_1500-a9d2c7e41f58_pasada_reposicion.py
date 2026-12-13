"""Registro de las pasadas de reposición del banco.

Revision ID: a9d2c7e41f58
Revises: f1b6d3a8c204
Create Date: 2026-12-13 15:00

Una fila por pasada: cuándo corrió, cuánto agregó y, si falló, por qué. Sin `fin`, el proceso se
cortó a mitad de camino.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "a9d2c7e41f58"
down_revision: str | None = "f1b6d3a8c204"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE pasada_reposicion (
            id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            inicio       timestamptz NOT NULL DEFAULT now(),
            fin          timestamptz,
            parametricos int NOT NULL DEFAULT 0,
            verbales     int NOT NULL DEFAULT 0,
            descartados  int NOT NULL DEFAULT 0,
            error        text
        )
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE pasada_reposicion")
