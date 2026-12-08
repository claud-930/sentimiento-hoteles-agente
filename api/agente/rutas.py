"""Endpoints del agente. Se registran en la aplicación con app.include_router(router)."""
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from .agente import Agente, ErrorDecision, ErrorEntrada
from .herramientas import predecir_http
from .registro import Registro

router = APIRouter(prefix="/api/agente", tags=["agente"])
_agente: Agente | None = None


def usar_agente(agente: Agente) -> None:
    """Permite inyectar otro agente (las pruebas usan un modelo simulado)."""
    global _agente
    _agente = agente


def obtener_agente() -> Agente:
    global _agente
    if _agente is None:
        from .cliente_llm import ClienteGemini
        _agente = Agente(ClienteGemini(), predecir_http, Registro("logs/agente.jsonl"))
    return _agente


class Solicitud(BaseModel):
    mensaje: str


class Decision(BaseModel):
    id: str
    accion: str          # aprobar | editar | rechazar
    texto: str | None = None


# Se definen con `def` (no async): el agente llama por HTTP al servicio de predicción
# de esta misma aplicación y debe correr en un hilo aparte para no bloquearla.
@router.post("", summary="Enviar un mensaje al agente")
def conversar(s: Solicitud):
    try:
        return obtener_agente().atender(s.mensaje)
    except ErrorEntrada as e:
        raise HTTPException(status_code=422, detail=str(e))


@router.post("/decision", summary="Aprobar, editar o rechazar el borrador pendiente")
def decidir(d: Decision):
    try:
        return obtener_agente().decidir(d.id, d.accion, d.texto)
    except ErrorDecision as e:
        raise HTTPException(status_code=422, detail=str(e))
