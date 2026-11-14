"""Journalisation structurée : une ligne JSON par événement.

`severity`, `message` et `time` sont les champs que Google Cloud Logging lit
sans configuration : on peut alors filtrer par gravité ou par utilisateur, ce
qu'une ligne de texte libre ne permet pas.
"""
import json
import logging
import sys
from datetime import datetime, timezone

# Attributs standard d'un LogRecord : tout le reste vient de `extra=`.
_STANDARD = set(logging.LogRecord("", 0, "", 0, "", (), None).__dict__) | {
    "message", "asctime", "taskName",
}

_SEVERITY = {"WARNING": "WARNING", "ERROR": "ERROR", "CRITICAL": "CRITICAL",
             "INFO": "INFO", "DEBUG": "DEBUG"}


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry = {
            key: value for key, value in record.__dict__.items()
            if key not in _STANDARD and not key.startswith("_")
        }
        entry.update({
            "severity": _SEVERITY.get(record.levelname, "DEFAULT"),
            "message": record.getMessage(),
            "time": datetime.fromtimestamp(record.created, timezone.utc).isoformat(),
            "logger": record.name,
        })
        if record.exc_info:
            entry["exception"] = self.formatException(record.exc_info)
        # default=str : un objet non sérialisable ne doit jamais faire perdre la ligne.
        return json.dumps(entry, ensure_ascii=False, default=str)


def setup_logging(level: str = "INFO") -> None:
    """Installe le format JSON sur la sortie standard (idempotent)."""
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(level.upper())
    # Uvicorn a ses propres gestionnaires : on les aligne sur le même format.
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        logger = logging.getLogger(name)
        logger.handlers = []
        logger.propagate = True
