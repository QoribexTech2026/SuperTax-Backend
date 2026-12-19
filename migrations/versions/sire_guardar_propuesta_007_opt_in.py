"""sire: opt-in para guardar la propuesta al conciliar

Columna `sire.reconciliation_jobs.guardar_propuesta`: cuando la conciliación debe,
además del reporte, persistir la propuesta SUNAT para descargarla luego. Apagado por
defecto para no subir a R2 propuestas grandes que nadie va a descargar.

Revision ID: sire_guardar_propuesta_007
Revises: sire_propuesta_partes_006
Create Date: 2026-12-18 00:00:00.000000
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "sire_guardar_propuesta_007"
down_revision: Union[str, None] = "sire_propuesta_partes_006"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "reconciliation_jobs",
        sa.Column(
            "guardar_propuesta",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
        schema="sire",
    )


def downgrade() -> None:
    op.drop_column("reconciliation_jobs", "guardar_propuesta", schema="sire")
