"""
Convierte la propuesta SUNAT (TXT pipe-delimited, tal cual la entrega SUNAT) a
Excel para descarga. La propuesta no trae cabecera, así que se vuelca celda a celda
por campo.

Excel no admite más de 1,048,576 filas por hoja. Para propuestas chicas se genera
un único .xlsx (`propuesta_a_excel`, on-demand). Para propuestas grandes (millones
de filas) se genera un ZIP con varios .xlsx, cada uno ≤ `FILAS_POR_PARTE` filas
(`generar_zip_partes`, en un subproceso); así cada parte abre en Excel.
"""
import io
import os
import tempfile
import zipfile

from openpyxl import Workbook

# Tope de filas de datos (Excel admite 1,048,576 en total; se deja margen al aviso).
EXCEL_MAX_DATA_ROWS = 1_048_575
# Filas por parte en la descarga partida (margen bajo el tope de Excel).
FILAS_POR_PARTE = 1_000_000


def _decodificar(contenido: bytes) -> str:
    """UTF-8 si se puede (acentos de razón social); si no, latin-1 (nunca falla)."""
    try:
        return contenido.decode("utf-8")
    except UnicodeDecodeError:
        return contenido.decode("latin-1")


def propuesta_a_excel(contenido: bytes) -> bytes:
    """Vuelca la propuesta pipe-delimited a un .xlsx (una columna por campo)."""
    wb = Workbook(write_only=True)  # streaming: no infla la RAM con la hoja entera
    ws = wb.create_sheet("Propuesta SUNAT")

    truncada = False
    escritas = 0
    for linea in _decodificar(contenido).splitlines():
        if not linea.strip():
            continue
        if escritas >= EXCEL_MAX_DATA_ROWS:
            truncada = True
            break
        ws.append(linea.split("|"))
        escritas += 1

    if truncada:
        ws.append([
            "... Propuesta truncada: supera el máximo de filas de Excel. "
            "Descarga el TXT para la propuesta completa."
        ])

    buffer = io.BytesIO()
    wb.save(buffer)
    return buffer.getvalue()


def generar_zip_partes(payload: dict) -> dict:
    """
    Subproceso CPU-bound: lee el TXT de la propuesta (pipe) en streaming y escribe un
    ZIP con varios .xlsx, cada uno con hasta `filas_por_parte` filas. Mantiene a lo
    sumo una parte en disco a la vez (se agrega al ZIP y se borra) para acotar el uso
    de disco. Devuelve {"zip_path", "partes"}.

    payload: {"txt_path", "zip_path", "base_nombre"?, "filas_por_parte"?}
    """
    txt_path: str = payload["txt_path"]
    zip_path: str = payload["zip_path"]
    base_nombre: str = payload.get("base_nombre", "propuesta")
    filas_por_parte = int(payload.get("filas_por_parte", FILAS_POR_PARTE))

    tmpdir = tempfile.mkdtemp(prefix="propuesta_partes_")
    parte_idx = 0
    # ZIP_STORED: los .xlsx ya vienen comprimidos; re-deflatar gasta CPU sin ganancia.
    try:
        with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_STORED) as zf:
            def volcar_parte(wb: Workbook) -> None:
                nonlocal parte_idx
                parte_idx += 1
                ruta = os.path.join(tmpdir, f"{base_nombre}-parte-{parte_idx}.xlsx")
                wb.save(ruta)
                zf.write(ruta, arcname=os.path.basename(ruta))
                os.remove(ruta)

            wb: Workbook | None = None
            ws = None
            en_parte = 0
            with open(txt_path, "rb") as origen:
                for cruda in origen:
                    linea = cruda.rstrip(b"\r\n")
                    if not linea.strip():
                        continue
                    if wb is None or en_parte >= filas_por_parte:
                        if wb is not None:
                            volcar_parte(wb)
                        wb = Workbook(write_only=True)
                        ws = wb.create_sheet("Propuesta SUNAT")
                        en_parte = 0
                    ws.append(_decodificar(linea).split("|"))
                    en_parte += 1
            if wb is not None:
                volcar_parte(wb)
    finally:
        try:
            os.rmdir(tmpdir)
        except OSError:
            pass

    return {"zip_path": zip_path, "partes": parte_idx}
