"""
Convierte la propuesta SUNAT (TXT pipe-delimited, tal cual la entrega SUNAT) a un
Excel para descarga. La propuesta no trae cabecera, así que se vuelca celda a celda
por campo. Excel no admite más de 1,048,576 filas: si la propuesta es mayor se corta
y se avisa (la propuesta completa siempre está en el TXT original).
"""
import io

from openpyxl import Workbook

# Tope de filas de datos (Excel admite 1,048,576 en total; se deja margen al aviso).
EXCEL_MAX_DATA_ROWS = 1_048_575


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
