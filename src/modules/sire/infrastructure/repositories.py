"""Repositorios SQLAlchemy del módulo SIRE (schema `sire`)."""
from datetime import datetime, timedelta

from sqlalchemy import String, bindparam, delete, insert, select, text, update
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Session

from src.modules.sire.domain.entities import (
    JobStatus,
    ReconciliationJob,
    TipoLibro,
)
from src.modules.sire.infrastructure.models import (
    CompanyFileMappingModel,
    PeriodClaveModel,
    ReconciliationJobModel,
    ReconciliationResultModel,
    ReportFileModel,
    SerieMaxModel,
    SireCredentialsModel,
)
from src.platform.database.base import utcnow

_TICKET_FRESCURA_HORAS = 24


class SqlReconciliationRepository:
    def __init__(self, db: Session) -> None:
        self._db = db

    def list_by_company(
        self, company_id: int, limit: int, offset: int
    ) -> list[ReconciliationJob]:
        rows = self._db.scalars(
            select(ReconciliationJobModel)
            .where(ReconciliationJobModel.company_id == company_id)
            .order_by(ReconciliationJobModel.created_at.desc())
            .limit(limit)
            .offset(offset)
        ).all()
        return [self._to_entity(row) for row in rows]

    def get(self, job_id: int, company_id: int) -> ReconciliationJob | None:
        row = self._db.scalar(
            select(ReconciliationJobModel).where(
                ReconciliationJobModel.id == job_id,
                ReconciliationJobModel.company_id == company_id,
            )
        )
        return self._to_entity(row) if row else None

    def create(
        self,
        company_id: int,
        user_id: int,
        periodo: str,
        tipo_libro: TipoLibro,
        filename: str | None,
        empresa_file_path: str | None,
        sin_sire: bool = False,
        mapeo_config: dict | None = None,
        cobertura_fechas: list | None = None,
        reutilizar_propuesta: bool = False,
        incluir_dashboard: bool = True,
        empresa_prev_file_paths: list[str] | None = None,
        solo_propuesta: bool = False,
        guardar_propuesta: bool = False,
    ) -> ReconciliationJob:
        row = ReconciliationJobModel(
            company_id=company_id,
            created_by_id=user_id,
            periodo=periodo,
            tipo_libro=tipo_libro,
            status=JobStatus.en_cola,
            empresa_filename=filename,
            empresa_file_path=empresa_file_path,
            sin_sire=sin_sire,
            mapeo_config=mapeo_config,
            cobertura_fechas=cobertura_fechas,
            reutilizar_propuesta=reutilizar_propuesta,
            incluir_dashboard=incluir_dashboard,
            empresa_prev_file_paths=empresa_prev_file_paths or None,
            solo_propuesta=solo_propuesta,
            guardar_propuesta=guardar_propuesta,
        )
        self._db.add(row)
        self._db.commit()
        self._db.refresh(row)
        return self._to_entity(row)

    def upsert_period_index(
        self,
        company_id: int,
        tipo_libro: str,
        periodo: str,
        claves: list,
        serie_max: list,
    ) -> None:
        """Reemplaza de forma idempotente el índice de un periodo (Opción C):
        borra lo anterior de ese (empresa, libro, periodo) e inserta lo nuevo, en
        una sola transacción. Re-conciliar un mes deja el índice consistente.

        - `claves`: iterable de (tipo, serie, numero) — tipos != 03.
        - `serie_max`: iterable de (tipo, serie, numero_max)."""
        filtro_clave = (
            PeriodClaveModel.company_id == company_id,
            PeriodClaveModel.tipo_libro == tipo_libro,
            PeriodClaveModel.periodo == periodo,
        )
        filtro_serie = (
            SerieMaxModel.company_id == company_id,
            SerieMaxModel.tipo_libro == tipo_libro,
            SerieMaxModel.periodo == periodo,
        )
        try:
            self._db.execute(delete(PeriodClaveModel).where(*filtro_clave))
            self._db.execute(delete(SerieMaxModel).where(*filtro_serie))
            if claves:
                self._db.execute(
                    insert(PeriodClaveModel),
                    [
                        {
                            "company_id": company_id, "tipo_libro": tipo_libro,
                            "periodo": periodo, "tipo": tipo, "serie": serie,
                            "numero": numero,
                        }
                        for tipo, serie, numero in claves
                    ],
                )
            if serie_max:
                self._db.execute(
                    insert(SerieMaxModel),
                    [
                        {
                            "company_id": company_id, "tipo_libro": tipo_libro,
                            "periodo": periodo, "tipo": tipo, "serie": serie,
                            "numero_max": int(numero_max),
                        }
                        for tipo, serie, numero_max in serie_max
                    ],
                )
            self._db.commit()
        except Exception:
            self._db.rollback()  # deja la sesión limpia para el que la reutilice
            raise

    def periodos_con_indice(self, company_id: int, tipo_libro: str) -> list[str]:
        """Periodos (AAAAMM) con índice guardado para la empresa. Permite detectar
        meses faltantes en el historial automático (señal de la Fase 1)."""
        return list(
            self._db.scalars(
                select(PeriodClaveModel.periodo)
                .where(
                    PeriodClaveModel.company_id == company_id,
                    PeriodClaveModel.tipo_libro == tipo_libro,
                )
                .distinct()
                .order_by(PeriodClaveModel.periodo)
            )
        )

    def cruce_duplicidad_store(
        self, company_id: int, tipo_libro: str, periodo: str, claves: list,
    ) -> list:
        """Opción C (lectura): para las claves (tipo, serie, número) del mes actual,
        los periodos < `periodo` del store donde ya aparecen. Devuelve SOLO las que
        colisionan: ``[[tipo, serie, numero, [periodos]], ...]``.

        El cruce es un JOIN indexado contra `period_clave` usando `unnest` de arrays
        (sin tabla temporal → sin estado que limpie el pool): la membresía la resuelve
        Postgres por índice, sin traer el historial a memoria."""
        if not claves:
            return []
        stmt = text(
            """
            SELECT pc.tipo, pc.serie, pc.numero,
                   array_agg(DISTINCT pc.periodo ORDER BY pc.periodo) AS periodos
            FROM sire.period_clave pc
            JOIN unnest(:tipos, :series, :numeros) AS cur(tipo, serie, numero)
              ON pc.tipo = cur.tipo AND pc.serie = cur.serie AND pc.numero = cur.numero
            WHERE pc.company_id = :cid AND pc.tipo_libro = :libro
              AND pc.periodo < :periodo
            GROUP BY pc.tipo, pc.serie, pc.numero
            """
        ).bindparams(
            bindparam("tipos", type_=ARRAY(String)),
            bindparam("series", type_=ARRAY(String)),
            bindparam("numeros", type_=ARRAY(String)),
        )
        rows = self._db.execute(
            stmt,
            {
                "tipos": [c[0] for c in claves],
                "series": [c[1] for c in claves],
                "numeros": [c[2] for c in claves],
                "cid": company_id, "libro": tipo_libro, "periodo": periodo,
            },
        )
        return [[r.tipo, r.serie, r.numero, list(r.periodos)] for r in rows]

    def cruce_correlatividad_store(
        self, company_id: int, tipo_libro: str, periodo: str,
    ) -> list:
        """Opción C (lectura): por serie, el (periodo, numero_max) del periodo previo
        MÁS RECIENTE (< `periodo`). Devuelve ``[[tipo, serie, periodo, numero_max], ...]``.
        No asume `periodo-1`: toma el último disponible por serie (meses no consecutivos)."""
        stmt = text(
            """
            SELECT DISTINCT ON (tipo, serie) tipo, serie, periodo, numero_max
            FROM sire.serie_max
            WHERE company_id = :cid AND tipo_libro = :libro AND periodo < :periodo
            ORDER BY tipo, serie, periodo DESC
            """
        )
        rows = self._db.execute(
            stmt, {"cid": company_id, "libro": tipo_libro, "periodo": periodo}
        )
        return [[r.tipo, r.serie, r.periodo, int(r.numero_max)] for r in rows]

    def buscar_ticket_fresco(
        self,
        company_id: int,
        periodo: str,
        tipo_libro: TipoLibro,
        exclude_job_id: int | None = None,
    ) -> ReconciliationJobModel | None:
        """Último job de la empresa con ticket del mismo periodo/libro y < 24h."""
        limite = utcnow() - timedelta(hours=_TICKET_FRESCURA_HORAS)
        condiciones = [
            ReconciliationJobModel.company_id == company_id,
            ReconciliationJobModel.periodo == periodo,
            ReconciliationJobModel.tipo_libro == tipo_libro,
            ReconciliationJobModel.num_ticket.is_not(None),
            ReconciliationJobModel.created_at > limite,
        ]
        if exclude_job_id is not None:
            condiciones.append(ReconciliationJobModel.id != exclude_job_id)
        return self._db.scalar(
            select(ReconciliationJobModel)
            .where(*condiciones)
            .order_by(ReconciliationJobModel.id.desc())
        )

    def buscar_tickets_frescos_multi(
        self,
        company_id: int,
        periodos: list[str],
        tipo_libro: TipoLibro,
        exclude_job_id: int | None = None,
    ) -> dict[str, str]:
        """Compras 'sin SIRE': {periodo: num_ticket} fresco (<24h) por cada periodo."""
        if not periodos:
            return {}
        limite = utcnow() - timedelta(hours=_TICKET_FRESCURA_HORAS)
        condiciones = [
            ReconciliationJobModel.company_id == company_id,
            ReconciliationJobModel.periodo.in_(periodos),
            ReconciliationJobModel.tipo_libro == tipo_libro,
            ReconciliationJobModel.num_ticket.is_not(None),
            ReconciliationJobModel.created_at > limite,
        ]
        if exclude_job_id is not None:
            condiciones.append(ReconciliationJobModel.id != exclude_job_id)
        rows = self._db.scalars(
            select(ReconciliationJobModel)
            .where(*condiciones)
            .order_by(ReconciliationJobModel.id.asc())
        ).all()
        # Ascendente: el más reciente (id mayor) sobrescribe → gana el último.
        return {row.periodo: row.num_ticket for row in rows if row.num_ticket}

    def requeue_failed(self, job_id: int, company_id: int) -> ReconciliationJob | None:
        """Reencola un job en error para que el worker lo reprocese. None si no existe."""
        row = self._db.scalar(
            select(ReconciliationJobModel).where(
                ReconciliationJobModel.id == job_id,
                ReconciliationJobModel.company_id == company_id,
            )
        )
        if row is None:
            return None
        if row.status != JobStatus.error:
            raise ValueError("Solo se pueden reanudar conciliaciones en estado de error")
        if not row.empresa_file_path:
            raise ValueError("Este job no es reanudable (no se conservó el archivo)")
        row.status = JobStatus.en_cola
        row.error_message = None
        self._db.commit()
        return self._to_entity(row)

    def claim(self, job_id: int) -> bool:
        """Reclama el job de forma atómica (`en_cola` → `procesando`). True si este
        proceso lo ganó; False si otro ya lo tomó o no está en cola. Evita el
        doble-procesado (web on-demand y/o un worker de respaldo)."""
        result = self._db.execute(
            update(ReconciliationJobModel)
            .where(
                ReconciliationJobModel.id == job_id,
                ReconciliationJobModel.status == JobStatus.en_cola,
            )
            .values(status=JobStatus.procesando)
        )
        self._db.commit()
        return result.rowcount == 1

    def ids_por_estado(self, status: JobStatus) -> list[int]:
        return list(
            self._db.scalars(
                select(ReconciliationJobModel.id).where(
                    ReconciliationJobModel.status == status
                )
            ).all()
        )

    def marcar_estado_masivo(
        self, de_estado: JobStatus, a_estado: JobStatus, mensaje: str | None = None
    ) -> int:
        """Cambia el estado de todos los jobs en `de_estado`. Si `mensaje`, lo pone
        como `error_message`. Devuelve cuántos cambió."""
        valores: dict = {"status": a_estado}
        if mensaje is not None:
            valores["error_message"] = mensaje[:1000]
        result = self._db.execute(
            update(ReconciliationJobModel)
            .where(ReconciliationJobModel.status == de_estado)
            .values(**valores)
        )
        self._db.commit()
        return result.rowcount

    def mark_error(self, job_id: int, message: str) -> None:
        row = self._db.get(ReconciliationJobModel, job_id)
        if row is not None:
            row.status = JobStatus.error
            row.error_message = message[:1000]
            self._db.commit()

    def set_ticket_principal(
        self, job_id: int, num_ticket: str, propuesta_origen_at: datetime
    ) -> None:
        """Persiste el ticket de la propuesta principal (escritura breve)."""
        row = self._db.get(ReconciliationJobModel, job_id)
        if row is not None:
            row.num_ticket = num_ticket
            row.propuesta_origen_at = propuesta_origen_at
            self._db.commit()

    def set_extra_tickets(self, job_id: int, extra_tickets: dict[str, str]) -> None:
        """Persiste los tickets de meses rezagados ('sin SIRE') para el reanudar."""
        row = self._db.get(ReconciliationJobModel, job_id)
        if row is not None:
            row.extra_tickets = extra_tickets
            self._db.commit()

    def marcar_propuesta_lista(self, job_id: int) -> None:
        """Marca completado un pedido de solo-descarga (sin resultado ni reporte)."""
        row = self._db.get(ReconciliationJobModel, job_id)
        if row is not None:
            row.status = JobStatus.completado
            row.completed_at = utcnow()
            self._db.commit()

    def save_success(self, job_id: int, result: dict) -> None:
        """Persiste el resultado y el reporte, y marca el job como completado."""
        self._db.add(
            ReconciliationResultModel(
                job_id=job_id,
                escenario_a_count=result["escenario_a_count"],
                escenario_b_count=result["escenario_b_count"],
                escenario_c_count=result["escenario_c_count"],
                escenario_d_count=result["escenario_d_count"],
                igv_diferencia_total=result["igv_diferencia_total"],
                tiene_alertas_rojas=result["tiene_alertas_rojas"],
            )
        )
        self._db.add(
            ReportFileModel(
                job_id=job_id,
                filename=result["filename_xlsx"],
                storage_path=result["path_xlsx"],
                file_size_bytes=result["excel_size"],
                csv_a_storage_path=result["path_csv_a"],
                csv_a_file_size_bytes=result["csv_a_size"],
                csv_b_storage_path=result["path_csv"],
                csv_b_file_size_bytes=result["csv_b_size"],
                csv_c_storage_path=result["path_csv_c"],
                csv_c_file_size_bytes=result["csv_c_size"],
                csv_d_storage_path=result["path_csv_d"],
                csv_d_file_size_bytes=result["csv_d_size"],
            )
        )
        row = self._db.get(ReconciliationJobModel, job_id)
        if row is not None:
            row.status = JobStatus.completado
            row.completed_at = utcnow()
            row.empresa_file_path = None
        self._db.commit()

    def get_report(self, job_id: int, company_id: int) -> ReportFileModel | None:
        """Devuelve el ReportFile del job, validando que sea de la empresa activa."""
        return self._db.scalar(
            select(ReportFileModel)
            .join(
                ReconciliationJobModel,
                ReconciliationJobModel.id == ReportFileModel.job_id,
            )
            .where(
                ReportFileModel.job_id == job_id,
                ReconciliationJobModel.company_id == company_id,
            )
        )

    def _to_entity(self, row: ReconciliationJobModel) -> ReconciliationJob:
        result = self._db.scalar(
            select(ReconciliationResultModel).where(
                ReconciliationResultModel.job_id == row.id
            )
        )
        report = self._db.scalar(
            select(ReportFileModel).where(ReportFileModel.job_id == row.id)
        )
        return ReconciliationJob(
            id=row.id,
            company_id=row.company_id,
            periodo=row.periodo,
            tipo_libro=row.tipo_libro,
            status=row.status,
            created_at=row.created_at,
            empresa_filename=row.empresa_filename,
            completed_at=row.completed_at,
            error_message=row.error_message,
            can_resume=(
                row.status == JobStatus.error and row.empresa_file_path is not None
            ),
            igv_diferencia_total=(
                float(result.igv_diferencia_total) if result else None
            ),
            tiene_alertas_rojas=result.tiene_alertas_rojas if result else None,
            escenario_a_count=result.escenario_a_count if result else None,
            escenario_b_count=result.escenario_b_count if result else None,
            escenario_c_count=result.escenario_c_count if result else None,
            escenario_d_count=result.escenario_d_count if result else None,
            propuesta_origen_at=row.propuesta_origen_at,
            has_report=report is not None,
            has_csv_a=report is not None and report.csv_a_storage_path is not None,
            has_csv_b=report is not None and report.csv_b_storage_path is not None,
            has_csv_c=report is not None and report.csv_c_storage_path is not None,
            has_csv_d=report is not None and report.csv_d_storage_path is not None,
            has_propuesta=row.sunat_propuesta_path is not None,
            has_propuesta_partes=row.sunat_propuesta_partes_path is not None,
            solo_propuesta=bool(row.solo_propuesta),
        )

    def set_propuesta_path(self, job_id: int, storage_path: str) -> None:
        """Registra la ruta de la propuesta SUNAT guardada (escritura breve)."""
        row = self._db.get(ReconciliationJobModel, job_id)
        if row is not None:
            row.sunat_propuesta_path = storage_path
            self._db.commit()

    def get_propuesta_path(self, job_id: int, company_id: int) -> str | None:
        """Ruta de la propuesta guardada, validando que el job sea de la empresa."""
        return self._db.scalar(
            select(ReconciliationJobModel.sunat_propuesta_path).where(
                ReconciliationJobModel.id == job_id,
                ReconciliationJobModel.company_id == company_id,
            )
        )

    def set_propuesta_partes_path(self, job_id: int, storage_path: str) -> None:
        """Registra la ruta del ZIP de Excel en partes (escritura breve)."""
        row = self._db.get(ReconciliationJobModel, job_id)
        if row is not None:
            row.sunat_propuesta_partes_path = storage_path
            self._db.commit()

    def get_propuesta_partes_path(self, job_id: int, company_id: int) -> str | None:
        """Ruta del ZIP de Excel en partes, validando que el job sea de la empresa."""
        return self._db.scalar(
            select(ReconciliationJobModel.sunat_propuesta_partes_path).where(
                ReconciliationJobModel.id == job_id,
                ReconciliationJobModel.company_id == company_id,
            )
        )


class SqlCredentialsRepository:
    def __init__(self, db: Session) -> None:
        self._db = db

    def get(self, company_id: int) -> SireCredentialsModel | None:
        return self._db.scalar(
            select(SireCredentialsModel).where(
                SireCredentialsModel.company_id == company_id
            )
        )

    def upsert(
        self,
        company_id: int,
        updated_by_id: int,
        usuario_sol: str,
        clave_sol_enc: str,
        client_id: str,
        client_secret_enc: str,
    ) -> None:
        creds = self.get(company_id)
        if creds is None:
            creds = SireCredentialsModel(company_id=company_id)
            self._db.add(creds)
        creds.usuario_sol = usuario_sol
        creds.clave_sol_enc = clave_sol_enc
        creds.client_id = client_id
        creds.client_secret_enc = client_secret_enc
        creds.updated_by_id = updated_by_id
        self._db.commit()


class SqlFileMappingRepository:
    def __init__(self, db: Session) -> None:
        self._db = db

    def get(self, company_id: int, tipo_libro: str) -> CompanyFileMappingModel | None:
        return self._db.scalar(
            select(CompanyFileMappingModel).where(
                CompanyFileMappingModel.company_id == company_id,
                CompanyFileMappingModel.tipo_libro == tipo_libro,
            )
        )

    def save(self, company_id: int, tipo_libro: str, cfg: dict) -> CompanyFileMappingModel:
        mapping = self.get(company_id, tipo_libro)
        if mapping is None:
            mapping = CompanyFileMappingModel(company_id=company_id, tipo_libro=tipo_libro)
            self._db.add(mapping)
        mapping.delimiter = cfg.get("delimiter", "|")
        mapping.encoding = cfg.get("encoding", "latin-1")
        mapping.has_header = bool(cfg.get("has_header", False))
        mapping.skip_rows = int(cfg.get("skip_rows", 0))
        mapping.columnas = cfg.get("columnas") or {}
        mapping.serie_numero_combinado = bool(cfg.get("serie_numero_combinado", False))
        mapping.confirmed_by_user = True
        self._db.commit()
        self._db.refresh(mapping)
        return mapping

    def delete(self, company_id: int, tipo_libro: str) -> None:
        mapping = self.get(company_id, tipo_libro)
        if mapping is not None:
            self._db.delete(mapping)
            self._db.commit()

    def get_config(self, company_id: int, tipo_libro: str) -> dict | None:
        """Formato guardado y confirmado como dict plano (para el parser), o None."""
        m = self.get(company_id, tipo_libro)
        if m and m.columnas and m.confirmed_by_user:
            return {
                "delimiter": m.delimiter,
                "encoding": m.encoding,
                "has_header": m.has_header,
                "skip_rows": m.skip_rows,
                "serie_numero_combinado": m.serie_numero_combinado,
                "columnas": m.columnas,
            }
        return None
