"""La herramienta inicia sesión sola en el servicio protegido y reintenta si el token venció."""
import httpx
import pytest

from api.agente import herramientas
from api.agente.herramientas import ErrorServicio, predecir_http


class Resp:
    def __init__(self, codigo, datos=None):
        self.status_code, self._d = codigo, datos or {}

    def json(self):
        return self._d


@pytest.fixture(autouse=True)
def entorno(monkeypatch):
    herramientas._TOKEN["valor"] = None
    monkeypatch.setenv("PREDICCION_USUARIO", "admin")
    monkeypatch.setenv("PREDICCION_CLAVE", "clave")
    monkeypatch.delenv("PREDICCION_TOKEN", raising=False)


def servidor(monkeypatch, validos, login_ok=True):
    """Simula el servicio: login entrega un token nuevo y /predecir exige un token válido."""
    llamadas = {"login": 0}

    def post(url, json=None, headers=None, timeout=None):
        if url.endswith("/api/auth/login"):
            llamadas["login"] += 1
            if not login_ok:
                return Resp(401)
            return Resp(200, {"access_token": validos[-1]})
        if (headers or {}).get("Authorization", "").replace("Bearer ", "") in validos[-1:]:
            return Resp(200, {"sentimiento": "negativo", "confianza": 0.9, "probabilidades": {"negativo": 0.9}})
        return Resp(401)
    monkeypatch.setattr(httpx, "post", post)
    return llamadas


def test_inicia_sesion_y_envia_el_token(monkeypatch):
    servidor(monkeypatch, ["tok1"])
    assert predecir_http("texto")["sentimiento"] == "negativo"


def test_reintenta_con_un_token_nuevo_si_el_anterior_vencio(monkeypatch):
    llamadas = servidor(monkeypatch, ["viejo", "nuevo"])
    herramientas._TOKEN["valor"] = "viejo"          # token que el servidor ya no acepta
    assert predecir_http("texto")["sentimiento"] == "negativo"
    assert llamadas["login"] == 1


def test_credenciales_incorrectas_dan_mensaje_claro(monkeypatch):
    servidor(monkeypatch, ["tok1"], login_ok=False)
    with pytest.raises(ErrorServicio, match="iniciar sesión"):
        predecir_http("texto") 