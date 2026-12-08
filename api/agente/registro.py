"""Registro de cada ejecución (JSON por línea) para reproducir la demostración."""
import json
from datetime import datetime, timezone
from pathlib import Path


class Registro:
    def __init__(self, ruta="logs/agente.jsonl"):
        self.ruta = Path(ruta)
        self.ruta.parent.mkdir(parents=True, exist_ok=True)

    def evento(self, solicitud_id: str, tipo: str, **datos):
        linea = {"ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                 "solicitud": solicitud_id, "tipo": tipo, **datos}
        with self.ruta.open("a", encoding="utf-8") as f:
            f.write(json.dumps(linea, ensure_ascii=False) + "\n")

    def leer(self) -> list:
        if not self.ruta.exists():
            return []
        return [json.loads(l) for l in self.ruta.read_text(encoding="utf-8").splitlines() if l.strip()]
