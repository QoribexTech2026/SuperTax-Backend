"""sire: guardar la propuesta SUNAT para descarga

Dos columnas en `sire.reconciliation_jobs`:
- `sunat_propuesta_path`: ruta en el storage del TXT de la propuesta SUNAT (antes
  se descargaba, se parseaba y se borraba). Permite descargar la propuesta (TXT
  original o Excel on-demand). La retención la gobierna la política de ciclo de
  vida de R2 (~90 días sobre el prefijo `sire/propuestas/`).
- `solo_propuesta`: marca los pedidos de solo-descarga (sin PLE ni cruce).

Revision ID: sire_propuesta_descarga_005
Revises: sire_period_index_004
Create Date: 2026-12-18 00:00:00.000000
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "sire_propuesta_descarga_005"
down_revision: Union[str, None] = "sire_period_index_004"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "reconciliation_jobs",
        sa.Column("sunat_propuesta_path", sa.String(length=500), nullable=True),
        schema="sire",
    )
    op.add_column(
        "reconciliation_jobs",
        sa.Column(
            "solo_propuesta",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
        schema="sire",
    )


def downgrade() -> None:
    op.drop_column("reconciliation_jobs", "solo_propuesta", schema="sire")
    op.drop_column("reconciliation_jobs", "sunat_propuesta_path", schema="sire")
