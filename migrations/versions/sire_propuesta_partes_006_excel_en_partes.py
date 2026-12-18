"""sire: Excel de propuesta en partes (ZIP)

Columna `sire.reconciliation_jobs.sunat_propuesta_partes_path`: ruta del ZIP con
varios .xlsx (cada uno ≤ 1M filas) generado para propuestas grandes que no caben en
una sola hoja de Excel. Mismo prefijo/retención que el TXT (`sire/propuestas/`).

Revision ID: sire_propuesta_partes_006
Revises: sire_propuesta_descarga_005
Create Date: 2026-12-18 00:00:00.000000
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "sire_propuesta_partes_006"
down_revision: Union[str, None] = "sire_propuesta_descarga_005"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "reconciliation_jobs",
        sa.Column("sunat_propuesta_partes_path", sa.String(length=500), nullable=True),
        schema="sire",
    )


def downgrade() -> None:
    op.drop_column("reconciliation_jobs", "sunat_propuesta_partes_path", schema="sire")
