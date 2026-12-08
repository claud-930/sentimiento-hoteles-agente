"""Agente de respuesta a reseñas de hotel.

Patrones de diseño agéntico:
  - Router y especialistas: el modelo identifica la intención y se deriva a un flujo.
  - Tool use: el clasificador del primer parcial es una herramienta con argumentos definidos.
  - Human in the loop: publicar la respuesta al huésped exige aprobación de una persona.
La política (tope de llamadas, validación, aprobación) vive en este código, no en el prompt.
"""
import json
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path

from .cliente_llm import ErrorLLM
from .herramientas import DEFINICIONES, NOMBRES, ErrorServicio

MAX_CHARS = 2000
UMBRAL_CONFIANZA = 0.6
INTENCIONES = {"analizar_resena", "pregunta_general", "falta_informacion", "fuera_de_alcance"}

SISTEMA_ROUTER = (
    "Eres el enrutador de un asistente que ayuda a gerentes de hotel a responder reseñas de huéspedes. "
    "Clasifica la solicitud y responde SOLO con JSON: "
    '{"intencion": "analizar_resena" | "pregunta_general" | "falta_informacion" | "fuera_de_alcance", '
    '"mensaje": "texto breve para el usuario si falta información o está fuera de alcance"}. '
    "analizar_resena: el usuario entrega el texto de una reseña para analizarla. "
    "pregunta_general: pregunta sobre cómo responder reseñas, tono o buenas prácticas. "
    "falta_informacion: quiere analizar una reseña pero no la incluye o el texto está incompleto. "
    "fuera_de_alcance: cualquier otro tema."
)
SISTEMA_GENERAL = (
    "Eres un asistente para gerentes de hotel. Responde en español, en 4 a 6 líneas, con buenas prácticas "
    "para responder reseñas de huéspedes. No inventes datos del hotel."
)
SISTEMA_ANALISIS = (
    "Ayudas a un gerente de hotel a responder reseñas. ANTES de redactar debes usar la herramienta "
    "clasificar_resena con el texto de la reseña. Con su resultado: si el sentimiento es 'neutro', la confianza "
    "es menor a 0.6 o el resultado trae un aviso, NO redactes: pide más contexto. En otro caso redacta un borrador "
    "breve y cordial de respuesta al huésped (3 a 5 frases; si es negativa, disculpas y compromiso de mejora; "
    "si es positiva, agradecimiento). Responde SOLO con JSON: "
    '{"accion": "responder" | "pedir_informacion", "mensaje": "..."}. '
    "En 'responder', mensaje es el borrador; en 'pedir_informacion', es la pregunta para el usuario."
)


class ErrorEntrada(ValueError):
    """La solicitud no es válida (vacía, demasiado larga...)."""


class ErrorDecision(ValueError):
    """La decisión humana no es válida (id desconocido, acción inexistente...)."""


def _json(texto: str) -> dict | None:
    texto = re.sub(r"^```(?:json)?|```$", "", texto.strip(), flags=re.M).strip()
    for candidato in (texto, (re.search(r"\{.*\}", texto, re.S) or [None])[0] if "{" in texto else None):
        if candidato:
            try:
                d = json.loads(candidato)
                return d if isinstance(d, dict) else None
            except json.JSONDecodeError:
                continue
    return None


class Agente:
    def __init__(self, cliente, predictor, registro, salidas="salidas", max_llamadas: int = 3):
        self.cliente = cliente
        self.predictor = predictor          # función texto -> dict (servicio del primer parcial)
        self.registro = registro
        self.salidas = Path(salidas)
        self.max_llamadas = max_llamadas
        self.pendientes: dict = {}

    # ------------------------------------------------------------ utilidades
    def _validar(self, mensaje):
        if not isinstance(mensaje, str) or not mensaje.strip():
            raise ErrorEntrada("El mensaje está vacío: escribe una reseña o una pregunta.")
        if len(mensaje) > MAX_CHARS:
            raise ErrorEntrada(f"El mensaje es demasiado largo (máximo {MAX_CHARS} caracteres).")

    def _resp(self, sid, ruta, estado, mensaje, **extra):
        r = {"id": sid, "ruta": ruta, "estado": estado, "mensaje": mensaje, **extra}
        self.registro.evento(sid, "respuesta", ruta=ruta, estado=estado, mensaje=mensaje)
        return r

    # ------------------------------------------------------------ flujo principal
    def atender(self, mensaje: str) -> dict:
        self._validar(mensaje)
        sid = uuid.uuid4().hex[:8]
        self.registro.evento(sid, "solicitud", mensaje=mensaje)
        try:
            ruta, aviso = self._enrutar(sid, mensaje)
            if ruta == "fuera_de_alcance":
                return self._resp(sid, ruta, "fuera_de_alcance",
                                  aviso or "Solo puedo ayudarte con reseñas de hotel: analizarlas y redactar respuestas.")
            if ruta == "falta_informacion":
                return self._resp(sid, ruta, "pide_informacion",
                                  aviso or "Pega el texto completo de la reseña para poder analizarla.")
            if ruta == "pregunta_general":
                r = self.cliente.paso(SISTEMA_GENERAL, [{"rol": "usuario", "texto": mensaje}])
                self.registro.evento(sid, "llamada_llm", paso="pregunta_general")
                return self._resp(sid, ruta, "respondida", r.texto or "")
            return self._analizar(sid, mensaje)
        except ErrorLLM as e:
            self.registro.evento(sid, "error", origen="modelo", detalle=str(e))
            return self._resp(sid, "error", "error_modelo",
                              "El asistente no está disponible en este momento. Intenta de nuevo en unos minutos.")

    def _enrutar(self, sid, mensaje):
        r = self.cliente.paso(SISTEMA_ROUTER, [{"rol": "usuario", "texto": mensaje}], json=True)
        datos = _json(r.texto or "") or {}
        intencion = datos.get("intencion")
        self.registro.evento(sid, "ruta", intencion=intencion, respuesta_modelo=r.texto)
        if intencion not in INTENCIONES:
            self.registro.evento(sid, "error", origen="router", detalle="intención no reconocida")
            return "falta_informacion", "No pude interpretar tu solicitud. Pega el texto de la reseña o reformula tu pregunta."
        return intencion, datos.get("mensaje")

    def _analizar(self, sid, mensaje):
        historial = [{"rol": "usuario", "texto": mensaje}]
        usadas, clasificacion = [], None
        for _ in range(self.max_llamadas + 2):
            r = self.cliente.paso(SISTEMA_ANALISIS, historial, herramientas=DEFINICIONES)
            if r.llamada is None:
                return self._cierre(sid, r.texto or "", clasificacion, usadas)
            nombre, args = r.llamada
            if len(usadas) >= self.max_llamadas:
                self.registro.evento(sid, "error", origen="limite", detalle="tope de llamadas a herramientas")
                return self._resp(sid, "analizar_resena", "error",
                                  "El asistente superó el máximo de consultas permitidas. Intenta de nuevo.")
            texto = args.get("texto") if isinstance(args, dict) else None
            if nombre not in NOMBRES or not isinstance(texto, str) or not texto.strip() or len(texto) > MAX_CHARS:
                self.registro.evento(sid, "error", origen="herramienta", detalle=f"llamada inválida: {nombre} {args}")
                return self._resp(sid, "analizar_resena", "error", "No se pudo analizar la reseña. Intenta de nuevo.")
            try:
                clasificacion = self.predictor(texto)
            except ErrorServicio as e:
                self.registro.evento(sid, "error", origen="servicio_prediccion", detalle=str(e))
                return self._resp(sid, "analizar_resena", "error_servicio",
                                  f"{e} Intenta de nuevo más tarde; no se redactó ninguna respuesta.")
            usadas.append({"nombre": nombre, "argumentos": {"texto": texto}, "resultado": clasificacion})
            self.registro.evento(sid, "herramienta", nombre=nombre, argumentos={"texto": texto}, resultado=clasificacion)
            historial += [{"rol": "herramienta_solicita", "nombre": nombre, "args": args, "crudo": r.crudo},
                          {"rol": "herramienta_resultado", "nombre": nombre, "resultado": clasificacion}]
        self.registro.evento(sid, "error", origen="limite", detalle="el modelo no terminó")
        return self._resp(sid, "analizar_resena", "error", "No se pudo completar el análisis. Intenta de nuevo.")

    def _cierre(self, sid, texto, clasificacion, usadas):
        if clasificacion is None:     # política: no se redacta sin el resultado real del clasificador
            self.registro.evento(sid, "error", origen="politica", detalle="el modelo no consultó el clasificador")
            return self._resp(sid, "analizar_resena", "error",
                              "No se pudo clasificar la reseña con el modelo. Intenta de nuevo.")
        datos = _json(texto) or {"accion": "responder", "mensaje": texto}
        accion, mensaje = datos.get("accion"), (datos.get("mensaje") or "").strip()
        self.registro.evento(sid, "decision_modelo", accion=accion)
        if accion == "pedir_informacion" and mensaje:
            return self._resp(sid, "analizar_resena", "pide_informacion", mensaje,
                              clasificacion=clasificacion, herramientas=usadas)
        if not mensaje:
            return self._resp(sid, "analizar_resena", "error", "El asistente no produjo una respuesta. Intenta de nuevo.")
        self.pendientes[sid] = {"borrador": mensaje, "clasificacion": clasificacion}
        self.registro.evento(sid, "pendiente_aprobacion", borrador=mensaje)
        return self._resp(sid, "analizar_resena", "pendiente_aprobacion",
                          "Borrador listo. Requiere tu aprobación antes de publicarse.",
                          borrador=mensaje, clasificacion=clasificacion, herramientas=usadas)

    # ------------------------------------------------------------ Human in the loop
    def decidir(self, sid: str, accion: str, texto: str | None = None) -> dict:
        if sid not in self.pendientes:
            raise ErrorDecision("No hay ninguna respuesta pendiente con ese identificador.")
        if accion not in {"aprobar", "editar", "rechazar"}:
            raise ErrorDecision("La acción debe ser: aprobar, editar o rechazar.")
        pendiente = self.pendientes[sid]
        final = pendiente["borrador"]
        if accion == "editar":
            if not texto or not texto.strip():
                raise ErrorDecision("Para editar, envía el texto corregido.")
            final = texto.strip()
        self.pendientes.pop(sid)
        if accion == "rechazar":
            self.registro.evento(sid, "decision_humana", accion=accion)
            return {"id": sid, "estado": "rechazada", "mensaje": "Respuesta descartada; no se publicó nada."}
        self.salidas.mkdir(parents=True, exist_ok=True)
        with (self.salidas / "respuestas_publicadas.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps({"ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                                "id": sid, "texto": final}, ensure_ascii=False) + "\n")
        self.registro.evento(sid, "decision_humana", accion=accion, texto=final)
        return {"id": sid, "estado": "publicada", "mensaje": "Respuesta publicada (simulada).", "texto": final}
