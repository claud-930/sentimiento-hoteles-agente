"""Casos reproducibles del agente. Usan un modelo de lenguaje simulado (sin red ni clave)."""
import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.agente import rutas
from api.agente.agente import Agente
from api.agente.cliente_llm import ClienteSimulado, ErrorLLM
from api.agente.herramientas import ErrorServicio
from api.agente.registro import Registro

RESENA_NEG = "Habitación sucia y personal grosero, no volvería nunca."


def predictor_ok(sentimiento="negativo", confianza=0.91):
    def f(texto):
        return {"sentimiento": sentimiento, "confianza": confianza,
                "probabilidades": {sentimiento: confianza}, "aviso": None}
    return f


def predictor_caido(texto):
    raise ErrorServicio("El servicio de predicción no está disponible en este momento.")


def ruta_json(intencion, mensaje=""):
    return json.dumps({"intencion": intencion, "mensaje": mensaje})


def cierre_json(accion, mensaje):
    return json.dumps({"accion": accion, "mensaje": mensaje})


def montar(tmp_path, guion, predictor=None, **kw):
    registro = Registro(tmp_path / "agente.jsonl")
    agente = Agente(ClienteSimulado(guion), predictor or predictor_ok(), registro, salidas=tmp_path, **kw)
    rutas.usar_agente(agente)
    app = FastAPI()
    app.include_router(rutas.router)
    return TestClient(app), registro, tmp_path


def tipos(registro):
    return [e["tipo"] for e in registro.leer()]


# Caso 1: solicitud válida que usa el modelo del primer parcial (Router + Tool use + HITL)
def test_1_resena_valida_usa_el_clasificador(tmp_path):
    c, reg, _ = montar(tmp_path, [ruta_json("analizar_resena"),
                                  ("clasificar_resena", {"texto": RESENA_NEG}),
                                  cierre_json("responder", "Lamentamos su experiencia...")])
    r = c.post("/api/agente", json={"mensaje": RESENA_NEG}).json()
    assert r["ruta"] == "analizar_resena" and r["estado"] == "pendiente_aprobacion"
    assert r["clasificacion"]["sentimiento"] == "negativo"
    assert [h["nombre"] for h in r["herramientas"]] == ["clasificar_resena"]
    assert "herramienta" in tipos(reg) and "pendiente_aprobacion" in tipos(reg)


# Caso 2: otra ruta (pregunta general), sin herramientas
def test_2_pregunta_general_no_usa_herramientas(tmp_path):
    c, reg, _ = montar(tmp_path, [ruta_json("pregunta_general"), "Responde con empatía y rapidez."])
    r = c.post("/api/agente", json={"mensaje": "¿Cómo respondo una queja?"}).json()
    assert r["ruta"] == "pregunta_general" and r["estado"] == "respondida"
    assert "herramienta" not in tipos(reg)


# Caso 3a: solicitud incompleta -> pide información
def test_3a_solicitud_incompleta_pide_informacion(tmp_path):
    c, _, _ = montar(tmp_path, [ruta_json("falta_informacion", "Pega el texto de la reseña.")])
    r = c.post("/api/agente", json={"mensaje": "Analiza la reseña del huésped de ayer"}).json()
    assert r["estado"] == "pide_informacion" and "reseña" in r["mensaje"]


# Caso 3b: el resultado de la herramienta (neutro) hace que el modelo pida más contexto
def test_3b_resultado_neutro_pide_contexto(tmp_path):
    c, _, _ = montar(tmp_path, [ruta_json("analizar_resena"),
                                ("clasificar_resena", {"texto": "Estuvo bien, normal."}),
                                cierre_json("pedir_informacion", "La reseña es ambigua: ¿qué aspecto quieres atender?")],
                     predictor_ok("neutro", 0.48))
    r = c.post("/api/agente", json={"mensaje": "Estuvo bien, normal."}).json()
    assert r["estado"] == "pide_informacion" and r["clasificacion"]["sentimiento"] == "neutro"
    assert "borrador" not in r


# Caso 4: fuera de alcance
def test_4_fuera_de_alcance(tmp_path):
    c, reg, _ = montar(tmp_path, [ruta_json("fuera_de_alcance", "Solo ayudo con reseñas de hotel.")])
    r = c.post("/api/agente", json={"mensaje": "¿Qué clima hace hoy?"}).json()
    assert r["estado"] == "fuera_de_alcance" and "herramienta" not in tipos(reg)


# Caso 5: falla del servicio de predicción -> mensaje claro, sin borrador
def test_5_falla_del_servicio_de_prediccion(tmp_path):
    c, reg, _ = montar(tmp_path, [ruta_json("analizar_resena"),
                                  ("clasificar_resena", {"texto": RESENA_NEG})], predictor_caido)
    r = c.post("/api/agente", json={"mensaje": RESENA_NEG}).json()
    assert r["estado"] == "error_servicio" and "no está disponible" in r["mensaje"]
    assert "borrador" not in r
    assert any(e["tipo"] == "error" and e["origen"] == "servicio_prediccion" for e in reg.leer())


# Caso 6: Human in the loop -> rechazar no publica nada; aprobar sí
def _pendiente(c):
    return c.post("/api/agente", json={"mensaje": RESENA_NEG}).json()


GUION_OK = [ruta_json("analizar_resena"), ("clasificar_resena", {"texto": RESENA_NEG}),
            cierre_json("responder", "Lamentamos su experiencia.")]


def test_6a_rechazar_no_publica(tmp_path):
    c, _, d = montar(tmp_path, GUION_OK)
    r = _pendiente(c)
    out = c.post("/api/agente/decision", json={"id": r["id"], "accion": "rechazar"}).json()
    assert out["estado"] == "rechazada" and not (d / "respuestas_publicadas.jsonl").exists()


def test_6b_aprobar_publica_y_editar_usa_el_texto_corregido(tmp_path):
    c, _, d = montar(tmp_path, GUION_OK)
    r = _pendiente(c)
    out = c.post("/api/agente/decision", json={"id": r["id"], "accion": "aprobar"}).json()
    assert out["estado"] == "publicada"
    c2, _, d2 = montar(tmp_path / "otro", GUION_OK)
    r2 = _pendiente(c2)
    out2 = c2.post("/api/agente/decision", json={"id": r2["id"], "accion": "editar", "texto": "Texto corregido."}).json()
    assert out2["texto"] == "Texto corregido."
    assert "Texto corregido." in (d2 / "respuestas_publicadas.jsonl").read_text(encoding="utf-8")


# Límites y validación
def test_entrada_vacia_o_muy_larga(tmp_path):
    c, _, _ = montar(tmp_path, [])
    assert c.post("/api/agente", json={"mensaje": "   "}).status_code == 422
    assert c.post("/api/agente", json={"mensaje": "a" * 2001}).status_code == 422


def test_tope_de_llamadas_a_herramientas(tmp_path):
    guion = [ruta_json("analizar_resena")] + [("clasificar_resena", {"texto": RESENA_NEG})] * 5
    c, reg, _ = montar(tmp_path, guion, max_llamadas=2)
    r = c.post("/api/agente", json={"mensaje": RESENA_NEG}).json()
    assert r["estado"] == "error" and any(e.get("origen") == "limite" for e in reg.leer())


def test_no_se_redacta_sin_consultar_el_clasificador(tmp_path):
    c, _, _ = montar(tmp_path, [ruta_json("analizar_resena"), cierre_json("responder", "Hola")])
    assert c.post("/api/agente", json={"mensaje": RESENA_NEG}).json()["estado"] == "error"


def test_falla_del_modelo_de_lenguaje(tmp_path):
    c, _, _ = montar(tmp_path, [ErrorLLM("sin cuota")])
    r = c.post("/api/agente", json={"mensaje": RESENA_NEG}).json()
    assert r["estado"] == "error_modelo"
