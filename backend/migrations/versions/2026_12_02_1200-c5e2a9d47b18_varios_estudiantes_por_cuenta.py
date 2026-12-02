"""Varios estudiantes por cuenta (RF-A1, actualización 23-nov-2026).

Revision ID: c5e2a9d47b18
Revises: a3c1e7d2b9f4
Create Date: 2026-12-02 12:00

Un apoderado puede tener hasta 3 estudiantes (por ejemplo, hermanos que comparten el teléfono);
cada uno sigue entrando con su propio PIN. Se quita el UNIQUE de estudiante.apoderado_id, que
imponía uno solo; el máximo lo controla la API (Settings.max_estudiantes). Queda un índice para
buscar los estudiantes de una cuenta. Equivale a la migración 8d4f2a6c1e37 de la rama test, sin
el traspaso del PIN al apoderado (3b7e1c9d2a54), que el equipo descartó.
"""

from collections.abc import Sequence

from alembic import op

revision: str = "c5e2a9d47b18"
down_revision: str | None = "a3c1e7d2b9f4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute("ALTER TABLE estudiante DROP CONSTRAINT estudiante_apoderado_id_key")
    op.execute("CREATE INDEX ix_estudiante_apoderado_id ON estudiante (apoderado_id)")


def downgrade() -> None:
    # Falla si alguna cuenta ya tiene más de un estudiante: hay que resolverlo a mano antes.
    op.execute("DROP INDEX ix_estudiante_apoderado_id")
    op.execute(
        "ALTER TABLE estudiante ADD CONSTRAINT estudiante_apoderado_id_key UNIQUE (apoderado_id)"
    )
