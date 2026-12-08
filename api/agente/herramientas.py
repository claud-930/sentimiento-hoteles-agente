"""Herramientas que el agente puede pedir. Aquí el servicio del primer parcial."""
import os

import httpx


class ErrorServicio(Exception):
    """El servicio de predicción falló; el mensaje es apto para mostrar al usuario."""


URL_PREDICCION = os.getenv("PREDICCION_URL", "http://127.0.0.1:8000/api/predecir")

DEFINICIONES = [{
    "nombre": "clasificar_resena",
    "descripcion": ("Clasifica el sentimiento de la reseña de un hotel (negativo, neutro o positivo) "
                    "con el modelo entrenado en el primer parcial. Devuelve sentimiento, confianza y probabilidades."),
    "parametros": {"texto": "Texto completo de la reseña tal como la escribió el huésped."},
}]
NOMBRES = {d["nombre"] for d in DEFINICIONES}

_TOKEN = {"valor": None}   # token guardado en memoria entre llamadas


def _buscar_token(datos, nivel=0):
    """Busca el token en la respuesta del login (acepta varios nombres de campo)."""
    if not isinstance(datos, dict) or nivel > 2:
        return None
    for clave in ("token", "access_token", "accessToken", "jwt"):
        if isinstance(datos.get(clave), str):
            return datos[clave]
    for valor in datos.values():
        t = _buscar_token(valor, nivel + 1)
        if t:
            return t
    return None


def _iniciar_sesion(base: str, timeout: float):
    """Inicia sesión con PREDICCION_USUARIO / PREDICCION_CLAVE (o usa PREDICCION_TOKEN)."""
    usuario, clave = os.getenv("PREDICCION_USUARIO"), os.getenv("PREDICCION_CLAVE")
    if not usuario or not clave:
        return os.getenv("PREDICCION_TOKEN")
    try:
        r = httpx.post(f"{base}/api/auth/login", json={"correo": usuario, "contrasena": clave}, timeout=timeout)
    except httpx.HTTPError as e:
        raise ErrorServicio("El servicio de predicción no está disponible en este momento.") from e
    if r.status_code != 200:
        raise ErrorServicio(f"No se pudo iniciar sesión en el servicio de predicción ({r.status_code}).")
    token = _buscar_token(r.json())
    if not token:
        raise ErrorServicio("El servicio de autenticación no devolvió un token.")
    return token


def predecir_http(texto: str, url: str | None = None, timeout: float = 10.0) -> dict:
    """Llama al servicio original POST /api/predecir y devuelve su resultado real."""
    url = url or URL_PREDICCION
    base = url.split("/api/")[0]
    for intento in (1, 2):
        if not _TOKEN["valor"]:
            _TOKEN["valor"] = _iniciar_sesion(base, timeout)
        headers = {"Authorization": f"Bearer {_TOKEN['valor']}"} if _TOKEN["valor"] else {}
        try:
            r = httpx.post(url, json={"texto": texto}, headers=headers, timeout=timeout)
        except httpx.HTTPError as e:
            raise ErrorServicio("El servicio de predicción no está disponible en este momento.") from e
        if r.status_code == 401 and intento == 1:
            _TOKEN["valor"] = None      # token vencido o inválido: se inicia sesión otra vez
            continue
        break
    if r.status_code in (401, 403):
        raise ErrorServicio(f"El servicio de predicción rechazó las credenciales del agente ({r.status_code}).")
    if r.status_code != 200:
        raise ErrorServicio(f"El servicio de predicción respondió con un error ({r.status_code}).")
    d = r.json()
    return {"sentimiento": d.get("sentimiento"), "confianza": d.get("confianza"),
            "probabilidades": d.get("probabilidades"), "aviso": d.get("aviso")}