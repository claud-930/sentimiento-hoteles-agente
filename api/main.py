"""
API del clasificador de sentimiento de reseñas de hoteles.

Carga UNA vez el pipeline completo (preprocesamiento + modelo) que guarda
src/models/entrenar.py en artefactos/modelo_final.joblib, y lo usa con el
texto crudo que envía el usuario. No repite la lógica de NLP: los pasos que
muestra /api/preprocesar salen de src/nlp/preprocesamiento.pasos, la misma
función que usa el pipeline al entrenar y al predecir.

Usuarios y roles (api/bd.py y api/seguridad.py):
  - admin: usa el sistema de análisis (predecir, preprocesar, métricas) y
    administra usuarios y reseñas.
  - portal: se registra desde la landing, deja reseñas (que el modelo clasifica)
    y reserva habitaciones.
Las rutas protegidas piden la cabecera "Authorization: Bearer <token>", que
devuelven /api/auth/login y /api/auth/registro.

Documentación interactiva de los endpoints: /docs (Swagger) y /redoc.

Ejecutar desde la RAÍZ del repositorio (para poder importar src.nlp):

    uvicorn api.main:app --port 8000
"""
import json
import logging
import re
from datetime import date
from contextlib import asynccontextmanager
from pathlib import Path

import joblib
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.openapi.docs import get_redoc_html
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field, StrictStr, field_validator
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from api import bd, seguridad
from api.bd import Habitacion, ResenaHuesped, Reserva, Usuario
from src.nlp.preprocesamiento import normalizar, pasos
from api.agente.rutas import router as agente_router



MAX_CARACTERES = 5000

RAIZ = Path(__file__).resolve().parents[1]       # api -> raíz
MODELO = RAIZ / "artefactos" / "modelo_final.joblib"
METRICAS = RAIZ / "artefactos" / "metricas_modelado.json"

logger = logging.getLogger(__name__)
_modelo = None                                   # None = modelo no disponible


def cargar_modelo(ruta: Path = MODELO) -> None:
    """Carga el pipeline; si falla, la API sigue viva y /salud responde 503."""
    global _modelo
    try:
        _modelo = joblib.load(ruta)
    except Exception:
        logger.exception("No se pudo cargar el modelo desde %s", ruta)
        _modelo = None


def modelo_o_503():
    if _modelo is None:
        raise HTTPException(status_code=503, detail="El modelo no está disponible.")
    return _modelo


def clasificar(texto: str) -> dict:
    """Sentimiento, confianza y probabilidades de una reseña con el pipeline cargado.

    Si ninguna palabra está en el vocabulario del modelo (p. ej. "jajaja"), no
    clasifica: el modelo solo devolvería la proporción de clases del entrenamiento.
    """
    modelo = modelo_o_503()
    # Mismo pipeline que modelo.predict_proba, separado en sus dos pasos para detectar ese caso.
    rasgos = modelo.named_steps["prep"].transform([texto])
    if rasgos.nnz == 0:
        return {"sentimiento": None, "confianza": None, "probabilidades": {},
                "aviso": "El modelo no reconoce ninguna palabra de la reseña; escribe más detalles."}
    clasificador = modelo.named_steps["clf"]
    probabilidades = clasificador.predict_proba(rasgos)[0]
    por_clase = {str(c): round(float(p), 4) for c, p in zip(clasificador.classes_, probabilidades)}
    sentimiento = max(por_clase, key=por_clase.get)
    return {"sentimiento": sentimiento, "confianza": por_clase[sentimiento], "probabilidades": por_clase, "aviso": None}


def _clasificar_si_hay_modelo(texto: str) -> dict | None:
    return clasificar(texto) if _modelo is not None else None


@asynccontextmanager
async def lifespan(app: FastAPI):
    cargar_modelo()
    fabrica = bd.conectar()
    with fabrica() as sesion:
        bd.crear_datos_iniciales(sesion, seguridad.hashear, _clasificar_si_hay_modelo)
    yield


app = FastAPI(title="Sentimiento de reseñas de hoteles", version="1.0.0",
              description="Clasifica una reseña en negativo, neutro o positivo.",
              lifespan=lifespan, redoc_url=None)


# FastAPI carga ReDoc desde el CDN con la etiqueta "redoc@next", que ahora apunta a la
# versión 3 en pruebas (un módulo ES) y deja /redoc en blanco. Se fija la versión 2 estable.
REDOC_JS = "https://cdn.jsdelivr.net/npm/redoc@2.5.4/bundles/redoc.standalone.js"


@app.get("/redoc", include_in_schema=False)
def redoc():
    return get_redoc_html(openapi_url=app.openapi_url, title=f"{app.title} - ReDoc", redoc_js_url=REDOC_JS)


def _mensaje_validacion(error: dict) -> str:
    """Traduce un error de validación de pydantic a un mensaje claro en español."""
    tipo = error.get("type", "")
    campo = str(error.get("loc", ("", ""))[-1])
    if tipo == "json_invalid" or (campo in ("texto", "body") and (tipo == "missing" or tipo.endswith("_type"))):
        return "Envía un JSON con el campo \"texto\" como cadena de texto, por ejemplo {\"texto\": \"Muy buen hotel\"}."
    if tipo.startswith("date"):
        return f"El campo \"{campo}\" debe ser una fecha con el formato AAAA-MM-DD."
    if tipo == "missing" or tipo.endswith("_type"):
        return f"Envía el campo \"{campo}\"."
    if tipo == "string_too_short":
        if campo == "texto":
            return "La reseña está vacía."
        return f"El campo \"{campo}\" debe tener al menos {error.get('ctx', {}).get('min_length')} caracteres."
    if tipo == "string_too_long":
        if campo == "texto":
            return f"La reseña supera los {MAX_CARACTERES} caracteres."
        return f"El campo \"{campo}\" es demasiado largo."
    if tipo == "value_error":
        return str(error.get("ctx", {}).get("error", "Texto no válido."))
    return "La solicitud no es válida."


@app.exception_handler(RequestValidationError)
async def error_de_validacion(request: Request, exc: RequestValidationError):
    errores = exc.errors()
    detalle = _mensaje_validacion(errores[0]) if errores else "La solicitud no es válida."
    return JSONResponse(status_code=422, content={"detail": detalle})


class Resena(BaseModel):
    texto: StrictStr = Field(min_length=1, max_length=MAX_CARACTERES,
                             examples=["La habitación era amplia y el personal muy atento."])

    @field_validator("texto")
    @classmethod
    def texto_legible(cls, valor: str) -> str:
        # Mismo criterio que el pipeline: si tras normalizar no queda nada, no hay qué clasificar.
        if not normalizar(valor):
            raise ValueError("Escribe una reseña con palabras.")
        return valor.strip()


# --- Usuarios y sesión ---------------------------------------------------------

_portador = HTTPBearer(auto_error=False, description="Token de /api/auth/login o /api/auth/registro")
_RE_CORREO = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def usuario_actual(credenciales: HTTPAuthorizationCredentials | None = Depends(_portador),
                   sesion: Session = Depends(bd.obtener_sesion)) -> Usuario:
    datos = seguridad.leer_token(credenciales.credentials) if credenciales else None
    usuario = sesion.get(Usuario, datos["sub"]) if datos else None
    if usuario is None:
        raise HTTPException(status_code=401, detail="Inicia sesión para continuar.")
    if not usuario.activo:
        raise HTTPException(status_code=403, detail="La cuenta está desactivada.")
    return usuario


def solo_admin(usuario: Usuario = Depends(usuario_actual)) -> Usuario:
    if usuario.rol != "admin":
        raise HTTPException(status_code=403, detail="Solo el administrador puede usar esta función.")
    return usuario

app.include_router(agente_router, dependencies=[Depends(solo_admin)])


def usuario_publico(usuario: Usuario) -> dict:
    return {"id": usuario.id, "nombre": usuario.nombre, "correo": usuario.correo, "rol": usuario.rol,
            "activo": usuario.activo, "creado_en": usuario.creado_en}


def sesion_iniciada(usuario: Usuario) -> dict:
    return {"token": seguridad.crear_token(usuario.id, usuario.rol), "usuario": usuario_publico(usuario)}


def resena_publica(resena: ResenaHuesped, con_autor: bool = False) -> dict:
    datos = {"id": resena.id, "texto": resena.texto, "sentimiento": resena.sentimiento,
             "confianza": resena.confianza, "creado_en": resena.creado_en}
    if con_autor:
        datos["autor"] = {"id": resena.usuario.id, "nombre": resena.usuario.nombre, "correo": resena.usuario.correo}
    return datos


class Credenciales(BaseModel):
    correo: StrictStr = Field(min_length=1, max_length=160, examples=["admin"])
    contrasena: StrictStr = Field(min_length=1, max_length=128, examples=["admin"])


class Registro(BaseModel):
    nombre: StrictStr = Field(min_length=2, max_length=120, examples=["Ana Rojas"])
    correo: StrictStr = Field(min_length=3, max_length=160, examples=["ana.rojas@correo.com"])
    contrasena: StrictStr = Field(min_length=6, max_length=128, examples=["secreta123"])

    @field_validator("nombre")
    @classmethod
    def nombre_limpio(cls, valor: str) -> str:
        if len(valor.strip()) < 2:
            raise ValueError("Escribe tu nombre.")
        return " ".join(valor.split())

    @field_validator("correo")
    @classmethod
    def correo_valido(cls, valor: str) -> str:
        valor = valor.strip().lower()
        if not _RE_CORREO.match(valor):
            raise ValueError("Escribe un correo válido, por ejemplo ana@correo.com.")
        return valor


class CambioUsuario(BaseModel):
    activo: bool


MAX_NOCHES = 30


class NuevaReserva(BaseModel):
    habitacion: StrictStr = Field(examples=["suite-mirador"])
    entrada: date = Field(examples=["2026-12-20"])
    salida: date = Field(examples=["2026-12-23"])
    huespedes: int = Field(ge=1, le=10, examples=[2])
    camas: StrictStr = Field(max_length=40, examples=["Cama king"])
    desayuno: bool = True


_SIN_PERMISO = {401: {"description": "Sin sesión iniciada"}, 403: {"description": "Sin permiso para esta función"}}


@app.get("/api/salud", summary="Estado del servicio y del modelo",
         responses={503: {"description": "El modelo no está disponible"}})
def salud():
    """Devuelve 200 si la API y el modelo funcionan; 503 si el modelo no se pudo cargar."""
    modelo_o_503()
    return {"estado": "ok", "modelo": MODELO.name}


@app.post("/api/predecir", summary="Predecir el sentimiento de una reseña (admin)",
          responses={**_SIN_PERMISO, 422: {"description": "Texto vacío, demasiado largo o con formato incorrecto"},
                     503: {"description": "El modelo no está disponible"}})
def predecir(resena: Resena, _: Usuario = Depends(solo_admin)):
    """Devuelve la clase (negativo, neutro o positivo), su probabilidad, las
    probabilidades de cada clase y los pasos del preprocesamiento. Si ninguna
    palabra está en el vocabulario del modelo, no clasifica y devuelve un aviso."""
    return {**clasificar(resena.texto), "preprocesamiento": pasos(resena.texto)}


@app.post("/api/preprocesar", summary="Mostrar el preprocesamiento paso a paso (admin)",
          responses={**_SIN_PERMISO, 422: {"description": "Texto vacío, demasiado largo o con formato incorrecto"}})
def preprocesar(resena: Resena, _: Usuario = Depends(solo_admin)):
    """Texto normalizado, tokens, stop words eliminadas y raíces (stemming): las
    mismas etapas que aplica el modelo antes del TF-IDF. No necesita el modelo."""
    return pasos(resena.texto)


@app.get("/api/metricas", summary="Métricas del modelo y comparación de modelos (admin)",
         responses={**_SIN_PERMISO, 503: {"description": "Métricas no disponibles"}})
def metricas(_: Usuario = Depends(solo_admin)):
    """Validación cruzada de los modelos comparados y evaluación única en el conjunto de prueba."""
    try:
        datos = json.loads(METRICAS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise HTTPException(status_code=503, detail="Métricas no disponibles.")
    return {clave: datos[clave] for clave in
            ("modelo_en_produccion", "mejores_parametros", "validacion_cruzada", "prueba", "clases")
            if clave in datos}


# --- Autenticación ---------------------------------------------------------------

@app.post("/api/auth/registro", status_code=201, summary="Crear una cuenta de usuario portal",
          responses={409: {"description": "Ya existe una cuenta con ese correo"}})
def registrar(datos: Registro, sesion: Session = Depends(bd.obtener_sesion)):
    """Crea un usuario portal (nunca admin) y devuelve el token de sesión."""
    if sesion.scalar(select(Usuario).where(Usuario.correo == datos.correo)):
        raise HTTPException(status_code=409, detail="Ya existe una cuenta con ese correo.")
    usuario = Usuario(nombre=datos.nombre, correo=datos.correo,
                      contrasena_hash=seguridad.hashear(datos.contrasena), rol="portal")
    sesion.add(usuario)
    sesion.commit()
    return sesion_iniciada(usuario)


@app.post("/api/auth/login", summary="Iniciar sesión",
          responses={401: {"description": "Correo o contraseña incorrectos"},
                     403: {"description": "Cuenta desactivada"}})
def iniciar_sesion(datos: Credenciales, sesion: Session = Depends(bd.obtener_sesion)):
    """Devuelve el token (válido 8 horas) y los datos del usuario."""
    usuario = sesion.scalar(select(Usuario).where(Usuario.correo == datos.correo.strip().lower()))
    if usuario is None or not seguridad.verificar(datos.contrasena, usuario.contrasena_hash):
        raise HTTPException(status_code=401, detail="Correo o contraseña incorrectos.")
    if not usuario.activo:
        raise HTTPException(status_code=403, detail="La cuenta está desactivada.")
    return sesion_iniciada(usuario)


@app.get("/api/auth/yo", summary="Usuario de la sesión actual", responses=_SIN_PERMISO)
def yo(usuario: Usuario = Depends(usuario_actual)):
    return usuario_publico(usuario)


# --- Reseñas de huéspedes (landing) ----------------------------------------------

@app.post("/api/resenas", status_code=201, summary="Publicar una reseña (usuario con sesión)",
          responses={**_SIN_PERMISO, 503: {"description": "El modelo no está disponible"}})
def publicar_resena(resena: Resena, usuario: Usuario = Depends(usuario_actual),
                    sesion: Session = Depends(bd.obtener_sesion)):
    """Clasifica la reseña con el modelo y la guarda con su sentimiento."""
    resultado = clasificar(resena.texto)
    nueva = ResenaHuesped(usuario_id=usuario.id, texto=resena.texto,
                          sentimiento=resultado["sentimiento"], confianza=resultado["confianza"])
    sesion.add(nueva)
    sesion.commit()
    return {**resena_publica(nueva), "probabilidades": resultado["probabilidades"], "aviso": resultado["aviso"]}


@app.get("/api/resenas/mias", summary="Reseñas del usuario de la sesión", responses=_SIN_PERMISO)
def mis_resenas(usuario: Usuario = Depends(usuario_actual), sesion: Session = Depends(bd.obtener_sesion)):
    consulta = select(ResenaHuesped).where(ResenaHuesped.usuario_id == usuario.id).order_by(ResenaHuesped.id.desc())
    return [resena_publica(r) for r in sesion.scalars(consulta)]


@app.get("/api/resenas/recientes", summary="Últimas reseñas clasificadas (público)")
def resenas_recientes(sesion: Session = Depends(bd.obtener_sesion)):
    """Las 6 reseñas más recientes de usuarios activos; del autor solo se muestra el nombre y la inicial del apellido."""
    consulta = (select(ResenaHuesped).join(Usuario)
                .where(Usuario.activo, ResenaHuesped.sentimiento.is_not(None))
                .order_by(ResenaHuesped.id.desc()).limit(6))
    recientes = []
    for r in sesion.scalars(consulta):
        partes = r.usuario.nombre.split()
        autor = partes[0] + (f" {partes[1][0]}." if len(partes) > 1 else "")
        recientes.append({**resena_publica(r), "autor": autor})
    return recientes


# --- Administración -------------------------------------------------------------

@app.get("/api/admin/usuarios", summary="Listar usuarios (admin)", responses=_SIN_PERMISO)
def listar_usuarios(_: Usuario = Depends(solo_admin), sesion: Session = Depends(bd.obtener_sesion)):
    conteo = dict(sesion.execute(select(ResenaHuesped.usuario_id, func.count()).group_by(ResenaHuesped.usuario_id)).all())
    reservas = dict(sesion.execute(select(Reserva.usuario_id, func.count())
                                   .where(Reserva.estado == "confirmada").group_by(Reserva.usuario_id)).all())
    return [{**usuario_publico(u), "resenas": conteo.get(u.id, 0), "reservas": reservas.get(u.id, 0)}
            for u in sesion.scalars(select(Usuario).order_by(Usuario.id))]


def _otro_usuario(usuario_id: int, admin: Usuario, sesion: Session) -> Usuario:
    usuario = sesion.get(Usuario, usuario_id)
    if usuario is None:
        raise HTTPException(status_code=404, detail="El usuario no existe.")
    if usuario.id == admin.id:
        raise HTTPException(status_code=400, detail="No puedes desactivar ni eliminar tu propia cuenta.")
    return usuario


@app.patch("/api/admin/usuarios/{usuario_id}", summary="Activar o desactivar un usuario (admin)",
           responses={**_SIN_PERMISO, 404: {"description": "El usuario no existe"}})
def cambiar_usuario(usuario_id: int, cambio: CambioUsuario, admin: Usuario = Depends(solo_admin),
                    sesion: Session = Depends(bd.obtener_sesion)):
    """Un usuario desactivado no puede iniciar sesión y sus reseñas dejan de mostrarse en la landing."""
    usuario = _otro_usuario(usuario_id, admin, sesion)
    usuario.activo = cambio.activo
    sesion.commit()
    return usuario_publico(usuario)


@app.delete("/api/admin/usuarios/{usuario_id}", status_code=204, summary="Eliminar un usuario y sus reseñas (admin)",
            responses={**_SIN_PERMISO, 404: {"description": "El usuario no existe"}})
def eliminar_usuario(usuario_id: int, admin: Usuario = Depends(solo_admin), sesion: Session = Depends(bd.obtener_sesion)):
    sesion.delete(_otro_usuario(usuario_id, admin, sesion))
    sesion.commit()


@app.get("/api/admin/resenas", summary="Todas las reseñas con su autor y un resumen (admin)", responses=_SIN_PERMISO)
def listar_resenas(_: Usuario = Depends(solo_admin), sesion: Session = Depends(bd.obtener_sesion)):
    resenas = [resena_publica(r, con_autor=True)
               for r in sesion.scalars(select(ResenaHuesped).order_by(ResenaHuesped.id.desc()))]
    resumen = {c: 0 for c in ("negativo", "neutro", "positivo", "sin_clasificar")}
    for r in resenas:
        resumen[r["sentimiento"] or "sin_clasificar"] += 1
    return {"resumen": resumen, "resenas": resenas}


@app.delete("/api/admin/resenas/{resena_id}", status_code=204, summary="Eliminar una reseña (admin)",
            responses={**_SIN_PERMISO, 404: {"description": "La reseña no existe"}})
def eliminar_resena(resena_id: int, _: Usuario = Depends(solo_admin), sesion: Session = Depends(bd.obtener_sesion)):
    resena = sesion.get(ResenaHuesped, resena_id)
    if resena is None:
        raise HTTPException(status_code=404, detail="La reseña no existe.")
    sesion.delete(resena)
    sesion.commit()


# --- Habitaciones y reservas -----------------------------------------------------

def habitacion_publica(h: Habitacion) -> dict:
    return {"slug": h.slug, "nombre": h.nombre, "descripcion": h.descripcion, "precio_noche": h.precio_noche,
            "estrellas": h.estrellas, "capacidad": h.capacidad, "opciones_camas": h.opciones_camas,
            "imagenes": h.imagenes, "comodidades": h.comodidades, "especificaciones": h.especificaciones,
            "tarifas": {"personas_incluidas": bd.PERSONAS_INCLUIDAS, "persona_extra": bd.PERSONA_EXTRA,
                        "desayuno_por_persona": bd.DESAYUNO_POR_PERSONA}}


def reserva_publica(r: Reserva, con_autor: bool = False) -> dict:
    datos = {"id": r.id, "codigo": f"R-{r.id:05d}", "entrada": r.entrada, "salida": r.salida, "noches": r.noches,
             "huespedes": r.huespedes, "camas": r.camas, "desayuno": r.desayuno, "total": r.total,
             "estado": r.estado, "creado_en": r.creado_en,
             "habitacion": {"slug": r.habitacion.slug, "nombre": r.habitacion.nombre, "imagen": r.habitacion.imagenes[0]}}
    if con_autor:
        datos["autor"] = {"id": r.usuario.id, "nombre": r.usuario.nombre, "correo": r.usuario.correo}
    return datos


def _habitacion_o_404(slug: str, sesion: Session) -> Habitacion:
    habitacion = sesion.scalar(select(Habitacion).where(Habitacion.slug == slug))
    if habitacion is None:
        raise HTTPException(status_code=404, detail="La habitación no existe.")
    return habitacion


def _validar_fechas(entrada: date, salida: date) -> int:
    if entrada < date.today():
        raise HTTPException(status_code=422, detail="La fecha de entrada no puede ser anterior a hoy.")
    noches = (salida - entrada).days
    if noches < 1:
        raise HTTPException(status_code=422, detail="La fecha de salida debe ser posterior a la de entrada.")
    if noches > MAX_NOCHES:
        raise HTTPException(status_code=422, detail=f"Se puede reservar como máximo {MAX_NOCHES} noches.")
    return noches


def _libres(habitacion: Habitacion, entrada: date, salida: date, sesion: Session) -> int:
    """Unidades de la habitación sin reservas confirmadas que se crucen con esas fechas."""
    ocupadas = sesion.scalar(select(func.count()).select_from(Reserva).where(
        Reserva.habitacion_id == habitacion.id, Reserva.estado == "confirmada",
        Reserva.entrada < salida, Reserva.salida > entrada))
    return habitacion.unidades - ocupadas


@app.get("/api/habitaciones", summary="Habitaciones del hotel (público)")
def listar_habitaciones(sesion: Session = Depends(bd.obtener_sesion)):
    return [habitacion_publica(h) for h in sesion.scalars(select(Habitacion).order_by(Habitacion.precio_noche.desc()))]


@app.get("/api/habitaciones/{slug}", summary="Detalle de una habitación (público)",
         responses={404: {"description": "La habitación no existe"}})
def ver_habitacion(slug: str, sesion: Session = Depends(bd.obtener_sesion)):
    return habitacion_publica(_habitacion_o_404(slug, sesion))


@app.get("/api/habitaciones/{slug}/disponibilidad", summary="Disponibilidad entre dos fechas (público)",
         responses={404: {"description": "La habitación no existe"}, 422: {"description": "Fechas no válidas"}})
def disponibilidad(slug: str, entrada: date, salida: date, sesion: Session = Depends(bd.obtener_sesion)):
    habitacion = _habitacion_o_404(slug, sesion)
    noches = _validar_fechas(entrada, salida)
    libres = _libres(habitacion, entrada, salida, sesion)
    return {"disponible": libres > 0, "libres": max(libres, 0), "noches": noches}


@app.post("/api/reservas", status_code=201, summary="Reservar una habitación (usuario con sesión)",
          responses={**_SIN_PERMISO, 404: {"description": "La habitación no existe"},
                     409: {"description": "Sin disponibilidad en esas fechas"},
                     422: {"description": "Fechas, huéspedes o camas no válidos"}})
def reservar(datos: NuevaReserva, usuario: Usuario = Depends(usuario_actual), sesion: Session = Depends(bd.obtener_sesion)):
    """La API calcula el total (no se confía en el precio que envía el navegador) y
    comprueba que quede alguna unidad libre en esas fechas."""
    habitacion = _habitacion_o_404(datos.habitacion, sesion)
    noches = _validar_fechas(datos.entrada, datos.salida)
    if datos.huespedes > habitacion.capacidad:
        raise HTTPException(status_code=422, detail=f"Esta habitación admite como máximo {habitacion.capacidad} huéspedes.")
    if datos.camas not in habitacion.opciones_camas:
        raise HTTPException(status_code=422, detail="Elige una de las opciones de camas de la habitación.")
    if _libres(habitacion, datos.entrada, datos.salida, sesion) < 1:
        raise HTTPException(status_code=409, detail="No quedan habitaciones de este tipo en esas fechas. Prueba con otras.")
    reserva = Reserva(usuario_id=usuario.id, habitacion=habitacion, entrada=datos.entrada, salida=datos.salida,
                      huespedes=datos.huespedes, camas=datos.camas, desayuno=datos.desayuno, noches=noches,
                      total=noches * bd.precio_por_noche(habitacion, datos.huespedes, datos.desayuno))
    sesion.add(reserva)
    sesion.commit()
    return reserva_publica(reserva)


@app.get("/api/reservas/mias", summary="Reservas del usuario de la sesión", responses=_SIN_PERMISO)
def mis_reservas(usuario: Usuario = Depends(usuario_actual), sesion: Session = Depends(bd.obtener_sesion)):
    consulta = select(Reserva).where(Reserva.usuario_id == usuario.id).order_by(Reserva.entrada.desc())
    return [reserva_publica(r) for r in sesion.scalars(consulta)]


@app.post("/api/reservas/{reserva_id}/cancelar", summary="Cancelar una reserva (su dueño o el admin)",
          responses={**_SIN_PERMISO, 404: {"description": "La reserva no existe"},
                     409: {"description": "La reserva ya está cancelada o ya comenzó"}})
def cancelar_reserva(reserva_id: int, usuario: Usuario = Depends(usuario_actual), sesion: Session = Depends(bd.obtener_sesion)):
    reserva = sesion.get(Reserva, reserva_id)
    if reserva is None or (reserva.usuario_id != usuario.id and usuario.rol != "admin"):
        raise HTTPException(status_code=404, detail="La reserva no existe.")
    if reserva.estado != "confirmada":
        raise HTTPException(status_code=409, detail="La reserva ya está cancelada.")
    if reserva.entrada <= date.today():
        raise HTTPException(status_code=409, detail="No se puede cancelar una reserva que ya comenzó.")
    reserva.estado = "cancelada"
    sesion.commit()
    return reserva_publica(reserva)


@app.get("/api/admin/reservas", summary="Todas las reservas con un resumen (admin)", responses=_SIN_PERMISO)
def listar_reservas(_: Usuario = Depends(solo_admin), sesion: Session = Depends(bd.obtener_sesion)):
    reservas = [reserva_publica(r, con_autor=True)
                for r in sesion.scalars(select(Reserva).order_by(Reserva.entrada.desc()))]
    confirmadas = [r for r in reservas if r["estado"] == "confirmada"]
    return {"resumen": {"confirmadas": len(confirmadas), "canceladas": len(reservas) - len(confirmadas),
                        "ingresos": sum(r["total"] for r in confirmadas),
                        "noches": sum(r["noches"] for r in confirmadas)},
            "reservas": reservas}
