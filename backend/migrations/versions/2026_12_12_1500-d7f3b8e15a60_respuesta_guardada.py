"""Respuestas guardadas para reintentos seguros

Revision ID: d7f3b8e15a60
Revises: c5e2a9d47b18
Create Date: 2026-12-12 15:00

Guarda lo que se respondió a cada `Idempotency-Key`, para que un reintento de la app no cuente
otro intento ni descuente otra pista. Se borra junto con el ejercicio servido y, por lo tanto,
con el perfil del estudiante (RF-A6).
"""

from collections.abc import Sequence

from alembic import op

revision: str = "d7f3b8e15a60"
down_revision: str | None = "c5e2a9d47b18"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE respuesta_guardada (
            ejercicio_servido_id uuid NOT NULL
                REFERENCES ejercicio_servido(id) ON DELETE CASCADE,
            operacion  text NOT NULL,
            clave      text NOT NULL,
            respuesta  jsonb NOT NULL,
            creado_en  timestamptz NOT NULL DEFAULT now(),
            PRIMARY KEY (ejercicio_servido_id, operacion, clave)
        )
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE respuesta_guardada")
