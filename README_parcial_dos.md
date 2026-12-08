# Sentimiento de reseñas de hoteles + Agente de IA

Proyecto final de **Tópicos Avanzados de Programación · UAGRM**.

El proyecto base (primer parcial) es una aplicación web que clasifica reseñas de hotel en español como **negativas, neutras o positivas** con un modelo de machine learning. Este parcial añade un **agente de inteligencia artificial** que ayuda al gerente del hotel a analizar una reseña y a redactar una respuesta, usando el servicio de predicción del primer parcial como herramienta.

- **Versión del proyecto base:** `<Sentimiento de reseñas de hoteles + Agente de IA v1.0.0 / `parcial-1` (commit `581c600`)>`
- **Autor:** `<Claudia Evelin Tapia>`
- **Repositorio:** https://github.com/b-boy-serginho/sentimiento-hoteles

---

## 1. Caso de uso del agente

| | |
|---|---|
| **Tarea** | Analizar la reseña de un huésped y preparar una respuesta para publicarla. |
| **Entrada** | Un mensaje de texto del gerente: una reseña, o una pregunta sobre cómo responder reseñas. |
| **Resultado verificable** | La ruta elegida, el sentimiento real del modelo del primer parcial (con su confianza), un borrador de respuesta y la decisión humana (aprobar, editar o rechazar). |
| **Quién lo usa** | Solo el administrador (el agente exige sesión de admin). |

## 2. Patrones de diseño agéntico

El agente combina **tres** de los nueve patrones estudiados:

| Patrón | Dónde interviene | Código |
|---|---|---|
| **7. Router y especialistas** | Un modelo de lenguaje identifica la intención y deriva a un flujo: `analizar_resena`, `pregunta_general`, `falta_informacion` o `fuera_de_alcance`. | `Agente._enrutar` |
| **1. Tool use** | El clasificador del primer parcial se expone como la herramienta `clasificar_resena`, con argumentos validados y un tope de llamadas. | `Agente._analizar`, `herramientas.py` |
| **9. Human in the loop** | El borrador **no se publica** hasta que una persona lo aprueba, lo edita o lo rechaza. | `Agente.decidir` |

La política (validación, tope de llamadas, aprobación) vive en el código, no en el prompt.

### Flujo

```
Solicitud del usuario
        │
        ▼
 Router (LLM) ── identifica la intención
        │
        ├── falta_informacion ──► pide el texto de la reseña
        ├── fuera_de_alcance ───► responde que no puede ayudar
        ├── pregunta_general ───► LLM responde con buenas prácticas
        └── analizar_resena
                │
                ▼
        Tool use: clasificar_resena  ──► servicio de predicción (primer parcial)
                │            └─ si falla ─► error_servicio (mensaje claro)
                ▼
        LLM redacta el borrador (o pide más contexto si el sentimiento es neutro / confianza baja)
                │
                ▼
        Human in the loop: aprobar · editar · rechazar
                │
                ▼
        Respuesta publicada (simulada)
```

## 3. Estructura del repositorio

```
sentimiento-hoteles/
├── api/
│   ├── main.py              # API FastAPI (clasificador, usuarios, reseñas, reservas)
│   └── agente/
│       ├── agente.py        # Lógica del agente (router, tool use, human in the loop)
│       ├── cliente_llm.py   # Cliente de Gemini (y un cliente simulado para pruebas)
│       ├── herramientas.py  # Herramienta que llama al servicio de predicción
│       ├── registro.py      # Registro de ejecución (JSONL)
│       └── rutas.py         # Endpoints /api/agente y /api/agente/decision
├── src/                     # NLP y entrenamiento del modelo (primer parcial)
├── artefactos/              # modelo_final.joblib y métricas
├── frontend/                # Interfaz web (React + Vite + Tailwind)
│   └── src/Agente.jsx       # Pantalla del agente (dentro de /sistema)
├── logs/agente.jsonl        # Registro de ejecución del agente
├── salidas/                 # Respuestas publicadas (simuladas)
├── notebooks/               # EDA y modelado
└── demo_agente.py           # Demostración del agente por consola
```

## 4. Instalación

### Requisitos

- Python 3.10 o superior
- Node.js 18 o superior y npm
- Una clave de la API de Gemini (Google AI Studio)

### Backend

Desde la raíz del repositorio:

```bash
python -m venv venv
# Windows
venv\Scripts\activate
# Linux / macOS
source venv/bin/activate

pip install -r requirements.txt
```

### Frontend

```bash
cd frontend
npm install
```

## 5. Configuración

Crea un archivo `.env` en la **raíz** del repositorio (no lo subas a GitHub):

```env
GEMINI_API_KEY=tu_clave_de_gemini
GEMINI_MODEL=nombre_del_modelo_de_gemini
CLAVE_SECRETA=una_cadena_larga_y_aleatoria
```

| Variable | Para qué sirve |
|---|---|
| `GEMINI_API_KEY` | Clave de la API de Gemini. |
| `GEMINI_MODEL` | Modelo de Gemini que usa el agente. |
| `CLAVE_SECRETA` | Firma los tokens de sesión. Si falta, se usa una clave temporal y las sesiones se pierden al reiniciar. |

> **Cuota gratuita de Gemini:** el plan gratuito limita las peticiones diarias por modelo (en las pruebas de este proyecto, 20 al día). Cada solicitud completa al agente usa varias llamadas. Si se agota, el agente responde con el estado `error_modelo` y el detalle queda en el log.

El modelo entrenado debe existir en `artefactos/modelo_final.joblib`. Si hace falta regenerarlo, usa `src/models/entrenar.py`.

## 6. Ejecución

### Interfaz web

En una terminal, desde la raíz del repositorio, inicia la API:

```bash
uvicorn api.main:app --port 8000
```

En otra terminal, inicia el frontend:

```bash
cd frontend
npm run dev
```

Abre la dirección que muestra Vite (por ejemplo `http://127.0.0.1:5173`), inicia sesión como **administrador** (`<usuario y contraseña de demostración>`) y baja a la sección **Agente de reseñas** del menú lateral.

La documentación interactiva de la API está en `http://localhost:8000/docs`.

### Por consola

```bash
python demo_agente.py "Habitación sucia y personal grosero, no volvería nunca."
```

Si el estado es `pendiente_aprobacion`, el programa pregunta si se aprueba (`a`), edita (`e`) o rechaza (`r`) el borrador.

## 7. Endpoints del agente

Ambos exigen sesión de administrador (cabecera `Authorization: Bearer <token>`).

| Método | Ruta | Cuerpo | Descripción |
|---|---|---|---|
| `POST` | `/api/agente` | `{"mensaje": "..."}` | Envía un mensaje al agente. Devuelve `ruta`, `estado`, `mensaje` y, si corresponde, `clasificacion` y `borrador`. |
| `POST` | `/api/agente/decision` | `{"id": "...", "accion": "aprobar\|editar\|rechazar", "texto": "..."}` | Resuelve el borrador pendiente. |

**Estados posibles:** `respondida`, `pide_informacion`, `fuera_de_alcance`, `pendiente_aprobacion`, `error_servicio`, `error_modelo`, `error`, y tras la decisión, `publicada` o `rechazada`.

## 8. Límites y registro

- **Validación de entradas:** el mensaje no puede estar vacío ni superar 2000 caracteres.
- **Tope de llamadas:** el agente permite como máximo 3 llamadas a herramientas por solicitud.
- **Política en código:** no se redacta ningún borrador sin el resultado real del clasificador; si el sentimiento es neutro, la confianza es baja o el modelo trae un aviso, el agente pide más contexto.
- **Control de acceso:** las rutas del agente solo responden a un administrador con sesión iniciada; sin token devuelven `401`.
- **Registro de ejecución:** cada solicitud se guarda en `logs/agente.jsonl` con un identificador. Incluye la solicitud, la ruta, las herramientas ejecutadas con sus argumentos y resultados, la decisión del modelo, la decisión humana y los errores.
- **Respuestas publicadas:** las aprobadas se guardan (simuladas) en `salidas/respuestas_publicadas.jsonl`.

## 9. Pruebas y evidencias

Cinco casos reproducibles. Las entradas se pueden enviar desde la interfaz web (con los botones de ejemplo) o con `demo_agente.py`.

| # | Escenario | Entrada | Resultado esperado | Ruta / Estado observado |
|---|---|---|---|---|
| 1 | Solicitud válida con el modelo del primer parcial | `Habitación sucia y personal grosero, no volvería nunca.` | Clasifica como negativo con el modelo y deja un borrador pendiente de aprobación | `analizar_resena` / `pendiente_aprobacion` |
| 2 | Solicitud válida por otra ruta | `¿Cómo respondo a una queja de un huésped?` | Respuesta con buenas prácticas, sin usar el clasificador | `pregunta_general` / `respondida` |
| 3 | Solicitud incompleta | `Analiza la reseña del huésped de ayer` | Pide el texto de la reseña | `falta_informacion` / `pide_informacion` |
| 4 | Fuera del alcance | `¿Qué clima hace hoy en Santa Cruz?` | Indica que solo ayuda con reseñas de hotel | `fuera_de_alcance` / `fuera_de_alcance` |
| 5 | Fallo del servicio de predicción | La reseña del caso 1, con el servicio de predicción apagado | Mensaje claro, sin borrador inventado | `analizar_resena` / `error_servicio` |

**Cómo reproducir el caso 5:** `<explica cómo provocas el fallo, por ejemplo detener la API de predicción o cambiar su URL, y cómo lo restauras>`.

**Evidencia adicional:**

- Sin sesión, `POST /api/agente` responde `401 "Inicia sesión para continuar."`.
- Con la cuota de Gemini agotada, el agente responde `error_modelo` y el log guarda el detalle (`429 RESOURCE_EXHAUSTED`).

Los registros de cada caso están en `logs/agente.jsonl`; busca por el identificador de solicitud que muestra cada respuesta.

## 10. Despliegue

La aplicación se despliega en Render (ver `Dockerfile` y `nginx.conf.template`). Allí hay que definir `GEMINI_API_KEY`, `GEMINI_MODEL` y `CLAVE_SECRETA` como variables de entorno, porque el archivo `.env` no se sube al repositorio.

> En el plan gratuito de Render el servicio se duerme tras unos minutos sin uso y tarda cerca de un minuto en despertar. El agente guarda los borradores pendientes en memoria, así que se pierden si el servicio se reinicia o se duerme antes de aprobarlos.

## 11. Uso de asistentes de inteligencia artificial

`<Declara aquí qué asistentes usaste durante el desarrollo y para qué. Por ejemplo: "Se usó Claude (Anthropic) como apoyo para integrar el agente en la interfaz web, proteger las rutas con sesión de administrador y redactar esta documentación. El diseño de los patrones, el código del agente y las pruebas fueron revisados y ejecutados por el autor.">`

## 12. Créditos

- Corpus COAH (SINAI, Universidad de Jaén) para entrenar el modelo del primer parcial.
- Interfaz basada en la plantilla iPortfolio.