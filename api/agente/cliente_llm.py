"""Clientes del modelo de lenguaje.

El resto del agente solo conoce la interfaz ClienteLLM. Cambiar de proveedor
(Gemini, Claude...) es escribir otra clase con el mismo método `paso`.
"""
import os
import time
from dataclasses import dataclass


class ErrorLLM(Exception):
    """El modelo de lenguaje no respondió o devolvió algo inutilizable."""


@dataclass
class RespuestaLLM:
    texto: str | None = None        # respuesta final en texto
    llamada: tuple | None = None    # (nombre_herramienta, argumentos) si pide una herramienta
    crudo: object = None            # contenido original del proveedor (para reenviarlo tal cual)


class ClienteLLM:
    def paso(self, sistema: str, historial: list, herramientas: list | None = None,
             json: bool = False) -> RespuestaLLM:
        raise NotImplementedError


class ClienteSimulado(ClienteLLM):
    """Modelo de mentira para pruebas reproducibles: devuelve un guion fijo.

    Cada elemento del guion puede ser: un str (respuesta de texto), una tupla
    (nombre, args) (pide una herramienta) o una excepción (falla).
    """

    def __init__(self, guion):
        self.guion = list(guion)
        self.llamadas = []

    def paso(self, sistema, historial, herramientas=None, json=False):
        self.llamadas.append({"sistema": sistema, "historial": list(historial)})
        if not self.guion:
            raise ErrorLLM("El guion simulado se agotó.")
        x = self.guion.pop(0)
        if isinstance(x, Exception):
            raise x
        if isinstance(x, tuple):
            return RespuestaLLM(llamada=x)
        return RespuestaLLM(texto=x)


class ClienteGemini(ClienteLLM):
    def __init__(self, modelo: str | None = None, reintentos: int = 2):
        from dotenv import load_dotenv
        load_dotenv()
        from google import genai
        from google.genai import types
        self.types = types
        self.modelo = modelo or os.getenv("GEMINI_MODEL")
        if not self.modelo:
            raise ErrorLLM("Falta la variable GEMINI_MODEL en el archivo .env.")
        try:
            self.cliente = genai.Client()   # lee GEMINI_API_KEY del entorno
        except Exception as e:
            raise ErrorLLM(f"No se pudo iniciar el cliente de Gemini: {e}") from e
        self.reintentos = reintentos

    def _declaracion(self, h):
        t = self.types
        props = {k: t.Schema(type="STRING", description=v) for k, v in h["parametros"].items()}
        return t.FunctionDeclaration(
            name=h["nombre"], description=h["descripcion"],
            parameters=t.Schema(type="OBJECT", properties=props, required=list(props)))

    def _contenidos(self, historial):
        t, out = self.types, []
        for h in historial:
            r = h["rol"]
            if r == "usuario":
                out.append(t.Content(role="user", parts=[t.Part(text=h["texto"])]))
            elif r == "modelo":
                out.append(t.Content(role="model", parts=[t.Part(text=h["texto"])]))
            elif r == "herramienta_solicita":
                # Se reenvía el contenido original del modelo (conserva sus firmas internas).
                out.append(h.get("crudo") or t.Content(role="model", parts=[
                    t.Part(function_call=t.FunctionCall(name=h["nombre"], args=h["args"]))]))
            elif r == "herramienta_resultado":
                out.append(t.Content(role="user", parts=[t.Part.from_function_response(
                    name=h["nombre"], response={"resultado": h["resultado"]})]))
        return out

    def _config(self, sistema, herramientas, json):
        t = self.types
        kw = dict(system_instruction=sistema, temperature=0,
                  automatic_function_calling=t.AutomaticFunctionCallingConfig(disable=True))
        if herramientas:
            kw["tools"] = [t.Tool(function_declarations=[self._declaracion(h) for h in herramientas])]
        if json:
            kw["response_mime_type"] = "application/json"
        return t.GenerateContentConfig(**kw)

    def paso(self, sistema, historial, herramientas=None, json=False):
        contenidos = self._contenidos(historial)
        config = self._config(sistema, herramientas, json)
        for intento in range(self.reintentos + 1):
            try:
                resp = self.cliente.models.generate_content(
                    model=self.modelo, contents=contenidos, config=config)
                break
            except Exception as e:
                if intento == self.reintentos:
                    raise ErrorLLM(f"El modelo no respondió: {e}") from e
                time.sleep(2 * (intento + 1))   # reintento corto (p. ej. límite de cuota 429)
        cand = resp.candidates[0] if resp.candidates else None
        partes = (cand.content.parts if cand and cand.content else None) or []
        for p in partes:
            if getattr(p, "function_call", None):
                fc = p.function_call
                return RespuestaLLM(llamada=(fc.name, dict(fc.args or {})), crudo=cand.content)
        texto = "".join(p.text for p in partes if getattr(p, "text", None)).strip()
        if not texto:
            raise ErrorLLM("El modelo devolvió una respuesta vacía.")
        return RespuestaLLM(texto=texto)
