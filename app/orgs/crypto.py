"""Chiffrement au repos des documents privés d'organisation.

AES-256-GCM (bibliothèque `cryptography`). Une clé par organisation est
dérivée de la clé maîtresse ORG_DOCS_ENCRYPTION_KEY (Secret Manager) par HKDF-SHA256,
avec l'identifiant de l'organisation et la version de clé : la clé d'une
organisation ne déchiffre pas les fichiers d'une autre. La clé de stockage
(préfixée par l'organisation) est liée au chiffré comme donnée associée (AAD) :
un fichier recopié sous la clé d'une autre organisation ne se déchiffre pas.

Format : b"XO1" | version de clé (2 octets) | nonce (12 octets) | chiffré+tag.

Limites : la clé maîtresse est lue depuis l'environnement du service (pas de
KMS/HSM) ; quiconque obtient à la fois la base et ce secret peut déchiffrer.
Le texte EXTRAIT des documents (document_chunks.text) n'est pas chiffré
applicativement : il doit rester interrogeable (plein texte). Il est protégé
par la RLS et par le chiffrement disque de Cloud SQL.
"""
import base64
import binascii
import os
import struct

from app import config

MAGIC = b"XO1"


class OrgCryptoError(Exception):
    pass


def _master_key() -> bytes:
    raw = config.ORG_DOCS_ENCRYPTION_KEY
    if not raw:
        raise OrgCryptoError("ORG_DOCS_ENCRYPTION_KEY non configurée : documents privés désactivés.")
    try:
        key = base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4))
    except (binascii.Error, ValueError) as exc:
        raise OrgCryptoError("ORG_DOCS_ENCRYPTION_KEY invalide (base64 attendu).") from exc
    if len(key) < 32:
        raise OrgCryptoError("ORG_DOCS_ENCRYPTION_KEY trop courte (32 octets minimum).")
    return key


def enabled() -> bool:
    try:
        _master_key()
        return True
    except OrgCryptoError:
        return False


def org_key(organization_id: int, version: int) -> bytes:
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF

    return HKDF(algorithm=hashes.SHA256(), length=32, salt=None,
                info=f"xeer-org-docs:{int(organization_id)}:v{int(version)}".encode()
                ).derive(_master_key())


def encrypt(organization_id: int, storage_key: str, data: bytes,
            version: int | None = None) -> tuple[bytes, int]:
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    version = version or config.ORG_DOCS_KEY_VERSION
    nonce = os.urandom(12)
    ct = AESGCM(org_key(organization_id, version)).encrypt(nonce, data, storage_key.encode())
    return MAGIC + struct.pack(">H", version) + nonce + ct, version


def decrypt(organization_id: int, storage_key: str, blob: bytes) -> bytes:
    from cryptography.exceptions import InvalidTag
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    if blob[:3] != MAGIC or len(blob) < 3 + 2 + 12 + 16:
        raise OrgCryptoError("Format de fichier chiffré inconnu.")
    (version,) = struct.unpack(">H", blob[3:5])
    nonce, ct = blob[5:17], blob[17:]
    try:
        return AESGCM(org_key(organization_id, version)).decrypt(nonce, ct, storage_key.encode())
    except InvalidTag as exc:
        raise OrgCryptoError("Déchiffrement impossible (clé ou organisation incorrecte).") from exc
