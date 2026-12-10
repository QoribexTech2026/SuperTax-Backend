"""
Tests del cliente de validez de comprobante (req 5), con httpx mockeado (sin red):
mapeo de estadoCp a etiqueta, y degradación a None cuando SUNAT no responde 200.
"""
import httpx
import pytest

from src.modules.sire.infrastructure.reconciliation import worker
from src.modules.sire.infrastructure.sunat import validez


class _Resp:
    def __init__(self, status_code: int, payload: dict):
        self.status_code = status_code
        self._payload = payload

    def json(self) -> dict:
        return self._payload


def test_obtener_token_ok(monkeypatch):
    monkeypatch.setattr(
        validez.httpx, "post", lambda *a, **k: _Resp(200, {"access_token": "tok123"})
    )
    assert validez.obtener_token("cid", "secret") == "tok123"


def test_obtener_token_scope_rechazado_devuelve_none(monkeypatch):
    monkeypatch.setattr(validez.httpx, "post", lambda *a, **k: _Resp(403, {}))
    assert validez.obtener_token("cid", "secret") is None


def test_obtener_token_error_red_devuelve_none(monkeypatch):
    def _boom(*a, **k):
        raise httpx.ConnectError("sin red")

    monkeypatch.setattr(validez.httpx, "post", _boom)
    assert validez.obtener_token("cid", "secret") is None


@pytest.mark.parametrize(
    ("estado", "etiqueta"),
    [("1", "ACEPTADO"), ("0", "NO EXISTE"), ("2", "ANULADO")],
)
def test_validar_mapea_estado_cp(monkeypatch, estado, etiqueta):
    monkeypatch.setattr(
        validez.httpx, "post", lambda *a, **k: _Resp(200, {"data": {"estadoCp": estado}})
    )
    rpta = validez.validar(
        "tok", "20563529378", "20563529378", "01", "F001", "00000010", "07/09/2026", monto=66.0
    )
    assert rpta == etiqueta


def test_validar_no_200_devuelve_none(monkeypatch):
    monkeypatch.setattr(validez.httpx, "post", lambda *a, **k: _Resp(422, {}))
    assert validez.validar(
        "tok", "20563529378", "20563529378", "01", "F001", "00000010", "07/09/2026"
    ) is None


def test_validar_numero_invalido_devuelve_none():
    assert validez.validar(
        "tok", "20563529378", "20563529378", "01", "F001", "   ", "07/09/2026"
    ) is None


# ─────────── Resguardos del worker (req 5.3) ───────────
def test_fecha_ddmmyyyy_normaliza():
    assert worker._fecha_ddmmyyyy("07/09/2026") == "07/09/2026"
    assert worker._fecha_ddmmyyyy("2026-09-07") == "07/09/2026"
    assert worker._fecha_ddmmyyyy("") == ""


def test_consultar_validez_refresca_token_al_expirar(monkeypatch):
    tokens = iter(["t1", "t2"])
    monkeypatch.setattr(worker.validez_sunat, "obtener_token", lambda *a, **k: next(tokens))

    def _validar(token, *a, **k):
        if token == "t1":
            raise worker.validez_sunat.TokenExpirado()
        return "ACEPTADO"

    monkeypatch.setattr(worker.validez_sunat, "validar", _validar)
    items = [
        (("01", "F001", "00000010"), "20563529378", "01", "F001", "00000010", "07/09/2026", 66.0)
    ]
    out = worker._consultar_validez("cid", "sec", "20563529378", items)
    assert out == {("01", "F001", "00000010"): "ACEPTADO"}


def test_consultar_validez_sin_token_devuelve_vacio(monkeypatch):
    monkeypatch.setattr(worker.validez_sunat, "obtener_token", lambda *a, **k: None)
    items = [(("01", "F", "1"), "20605435221", "01", "F", "1", "07/09/2026", 1.0)]
    assert worker._consultar_validez("c", "s", "r", items) == {}


def test_validar_rpta_sunat_compras_usa_ruc_proveedor_y_salta_dua(monkeypatch):
    """En compras el emisor es el proveedor de cada fila (no la empresa) y las DUA
    (tipo 50) se saltan porque el servicio no las admite."""
    from types import SimpleNamespace

    from src.modules.sire.infrastructure.reconciliation.engine import ScenarioARecord

    capturado: dict = {}

    def _captura(cid, sec, ruc_consulta, items):
        capturado["ruc_consulta"] = ruc_consulta
        capturado["items"] = items
        return {}

    monkeypatch.setattr(worker, "_consultar_validez", _captura)

    scenario_a = [
        ScenarioARecord(
            tipo_cdp="01", serie="E001", numero="847", fecha_emision="2026-07-01",
            base_imponible=100.0, igv=18.0, importe_total=118.0, es_alerta_roja=True,
            ruc_proveedor="10434001183",
        ),
        ScenarioARecord(
            tipo_cdp="50", serie="118", numero="574353", fecha_emision="2026-01-07",
            base_imponible=1000.0, igv=180.0, importe_total=1180.0, es_alerta_roja=True,
            ruc_proveedor="20131312955",  # DUA → se salta (tipo no consultable)
        ),
    ]
    recon = SimpleNamespace(scenario_a=scenario_a)
    payload = {"validez_client_id": "cid", "validez_client_secret": "sec"}

    worker._validar_rpta_sunat(payload, "compras", "20508810912", [], [], recon)

    assert capturado["ruc_consulta"] == "20508810912"  # la empresa es quien consulta
    items = capturado["items"]
    assert len(items) == 1  # la DUA (50) quedó fuera
    _clave, emisor, tipo, _serie, _numero, fecha, _monto = items[0]
    assert tipo == "01"
    assert emisor == "10434001183"  # emisor = proveedor, NO la empresa
    assert fecha == "01/07/2026"
