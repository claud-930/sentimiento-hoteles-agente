"""Demostración por consola del agente (sin frontend). Uso: python demo_agente.py "reseña o pregunta" """
import sys

from api.agente.agente import Agente, ErrorEntrada
from api.agente.cliente_llm import ClienteGemini
from api.agente.herramientas import predecir_http
from api.agente.registro import Registro

if len(sys.argv) < 2:
    sys.exit('Uso: python demo_agente.py "texto de la reseña o pregunta"')
agente = Agente(ClienteGemini(), predecir_http, Registro("logs/agente.jsonl"))
try:
    r = agente.atender(sys.argv[1])
except ErrorEntrada as e:
    sys.exit(f"Entrada no válida: {e}")
print(f"Ruta: {r['ruta']} | Estado: {r['estado']}\n{r['mensaje']}")
if r.get("clasificacion"):
    print("Clasificación:", r["clasificacion"])
if r["estado"] == "pendiente_aprobacion":
    print("\nBORRADOR:\n" + r["borrador"])
    op = input("\n¿Aprobar (a), editar (e) o rechazar (r)? ").strip().lower()
    if op == "a":
        print(agente.decidir(r["id"], "aprobar"))
    elif op == "e":
        print(agente.decidir(r["id"], "editar", input("Texto corregido: ")))
    else:
        print(agente.decidir(r["id"], "rechazar"))
