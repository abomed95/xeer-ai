"""Conservation des fichiers originaux du corpus djibouti_law.

Clé de stockage : « <espace>/<document_id>/<sha256>.<ext> », espace = « public »
pour le corpus public (les documents privés des organisations auront leur
propre préfixe « org-<id> » en phase 6). Un fichier n'est jamais écrasé : la
clé contient son empreinte.

Deux implémentations :
  - DbStorage (défaut, LAW_STORAGE_BACKEND=database) : table legal_files
    (bytea). Partagée par l'API, la CLI et le Cloud Run Job d'import sans
    nouveau service ni bucket. Adaptée au pilote (quelques dizaines de textes
    de 50 Mo maximum) ; au-delà, un stockage objet (GCS) prendra le relais
    derrière la même interface.
  - LocalDirStorage (LAW_STORAGE_BACKEND=local) : répertoire LAW_STORAGE_DIR,
    pour une installation sur site. Inutilisable sur Cloud Run (disque éphémère,
    non partagé entre l'API et le job).
"""
import os
from abc import ABC, abstractmethod
from pathlib import Path

from app import config
from app.database import get_db


class StorageError(Exception):
    pass


def storage_key(document_id: str, checksum: str, ext: str, space: str = "public") -> str:
    return f"{space}/{document_id}/{checksum}{ext}"


class Storage(ABC):
    @abstractmethod
    def put(self, key: str, data: bytes, *, checksum: str, content_type: str,
            actor: str | None) -> str: ...

    @abstractmethod
    def get(self, key: str) -> bytes: ...

    @abstractmethod
    def exists(self, key: str) -> bool: ...


class DbStorage(Storage):
    def put(self, key, data, *, checksum, content_type, actor):
        with get_db() as db:
            db.execute(
                "INSERT OR IGNORE INTO legal_files (storage_key, checksum, content_type, size, "
                "data, created_by) VALUES (?, ?, ?, ?, ?, ?)",
                (key, checksum, content_type, len(data), data, actor))
        return key

    def get(self, key):
        with get_db() as db:
            row = db.execute("SELECT data FROM legal_files WHERE storage_key = ?",
                             (key,)).fetchone()
        if row is None:
            raise StorageError(f"Fichier introuvable : {key}")
        return bytes(dict(row)["data"])

    def exists(self, key):
        with get_db() as db:
            return db.execute("SELECT 1 AS ok FROM legal_files WHERE storage_key = ?",
                              (key,)).fetchone() is not None


class LocalDirStorage(Storage):
    def __init__(self, root: str) -> None:
        self.root = Path(root).resolve()

    def _path(self, key: str) -> Path:
        path = (self.root / key).resolve()
        if self.root not in path.parents:
            raise StorageError("Clé de stockage invalide.")
        return path

    def put(self, key, data, *, checksum, content_type, actor):
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.exists():
            path.write_bytes(data)
            os.chmod(path, 0o440)
        return key

    def get(self, key):
        path = self._path(key)
        if not path.is_file():
            raise StorageError(f"Fichier introuvable : {key}")
        return path.read_bytes()

    def exists(self, key):
        return self._path(key).is_file()


_override: Storage | None = None


def get_storage() -> Storage:
    if _override is not None:
        return _override
    backend = config.LAW_STORAGE_BACKEND
    if backend == "database":
        return DbStorage()
    if backend == "local":
        return LocalDirStorage(config.LAW_STORAGE_DIR)
    raise StorageError(f"LAW_STORAGE_BACKEND inconnu : « {backend} ».")


def set_storage(storage: Storage | None) -> None:
    global _override
    _override = storage
