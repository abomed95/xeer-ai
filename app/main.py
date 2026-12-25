"""Xeer AI — API principale.

Assistant IA du Xeer Ciise (droit coutumier somali) avec comptes utilisateurs,
abonnements (Gratuit / Premium 10 $ / Organisation), paiements Waafi, CAC Bank
et cartes Visa/MasterCard, et tableau de bord administrateur.
"""
import logging
import os
import secrets
import threading
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from app import config, database
from app.database import get_db, init_db, utcnow
from app.logging_config import setup_logging
from app.routers import admin, auth, billing, chat, contracts, drafting, engines, library, orgs, public, sources, watch
from app.security import hash_password

FRONTEND_DIR = Path(__file__).resolve().parent.parent / "frontend"

setup_logging(os.getenv("XEER_LOG_LEVEL", "INFO"))
log = logging.getLogger("xeer")


@asynccontextmanager
async def lifespan(_: FastAPI):
    startup()
    yield
    database.close_pool()


app = FastAPI(
    title=f"{config.APP_NAME} API",
    description="API RAG pour interroger le livre Xeer Ciise — "
                "abonnements, paiements et administration.",
    version=config.APP_VERSION,
    lifespan=lifespan,
)

# Le frontend est servi par cette même application : aucune origine tierce n'a
# besoin d'appeler l'API. CORS n'est activé que si XEER_CORS_ORIGINS le demande.
if config.CORS_ORIGINS:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=config.CORS_ORIGINS,
        allow_credentials=False,
        allow_methods=["GET", "POST", "PUT", "DELETE"],
        allow_headers=["Authorization", "Content-Type"],
    )

# Politique de contenu. Les pages portent leurs scripts et styles en ligne :
# 'unsafe-inline' reste donc nécessaire (risque résiduel, voir SECURITY.md).
# Tout le reste est fermé : pas de script externe, pas d'encadrement, pas
# d'envoi de formulaire ailleurs.
CONTENT_SECURITY_POLICY = "; ".join([
    "default-src 'self'",
    "script-src 'self' 'unsafe-inline'",
    "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com",
    "font-src 'self' https://fonts.gstatic.com data:",
    "img-src 'self' data: blob:",
    "connect-src 'self'",
    "worker-src 'self'",
    "manifest-src 'self'",
    "object-src 'none'",
    "base-uri 'self'",
    "form-action 'self'",
    "frame-ancestors 'none'",
])


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    headers = response.headers
    headers.setdefault("X-Content-Type-Options", "nosniff")
    headers.setdefault("X-Frame-Options", "DENY")
    headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
    headers.setdefault("Content-Security-Policy", CONTENT_SECURITY_POLICY)
    # Ignoré par les navigateurs en HTTP : sans effet en développement local.
    headers.setdefault("Strict-Transport-Security", "max-age=63072000; includeSubDomains")
    # Les réponses de l'API portent des données personnelles : jamais en cache.
    path = request.url.path
    if path.startswith("/api/"):
        headers.setdefault("Cache-Control", "no-store")
    elif path.startswith("/assets/"):
        # Phase 17 : feuilles de style, scripts, logos. Une heure, puis revalidation
        # (ETag) : un déploiement est visible au plus tard une heure après.
        headers.setdefault("Cache-Control", "public, max-age=3600")
    else:
        # Pages HTML, sw.js, manifeste : toujours revalidées (304 si inchangées).
        headers.setdefault("Cache-Control", "no-cache")
    return response


class StaticGZipMiddleware:
    """Compression gzip des fichiers statiques seulement (phase 17).

    Pas de compression sur /api/ : une réponse compressée qui mêle un secret
    (jeton) et un texte choisi par l'attaquant se prête à l'attaque BREACH. Les
    formats déjà compressés (PNG, JPEG, PDF, DOCX) sont exclus.
    """

    EXCLUDED = ("text/event-stream", "image/png", "image/jpeg", "application/pdf",
                "application/zip", "application/octet-stream",
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document")

    def __init__(self, app) -> None:
        from starlette.middleware.gzip import GZipMiddleware

        self.app = app
        self.gzip = GZipMiddleware(app, minimum_size=1024, compresslevel=6,
                                   exclude_content_types=self.EXCLUDED)

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] == "http" and not scope.get("path", "").startswith("/api/"):
            await self.gzip(scope, receive, send)
        else:
            await self.app(scope, receive, send)


app.add_middleware(StaticGZipMiddleware)


app.include_router(auth.router)
app.include_router(chat.router)
app.include_router(engines.router)
app.include_router(billing.router)
app.include_router(admin.router)
app.include_router(library.router)
app.include_router(sources.router)
app.include_router(orgs.router)
app.include_router(contracts.router)
app.include_router(drafting.router)
app.include_router(watch.router)
app.include_router(public.router)


def seed_admin():
    """Crée le compte administrateur initial s'il n'existe pas encore."""
    with get_db() as db:
        existing = db.execute(
            "SELECT id FROM users WHERE role = 'admin' LIMIT 1"
        ).fetchone()
        if existing:
            return
        # Le mot de passe de démonstration est public : il ne sert que si la
        # démo est demandée explicitement. Un déploiement de production sans clé
        # OpenAI retombe en démo, mais reçoit un mot de passe aléatoire.
        if config.ADMIN_PASSWORD:
            password, genere = config.ADMIN_PASSWORD, False
        elif config.DEMO_MODE_EXPLICIT:
            password, genere = config.DEMO_ADMIN_PASSWORD, False
        else:
            password, genere = secrets.token_urlsafe(12), True

        db.execute(
            "INSERT INTO users (email, password_hash, full_name, role, plan, created_at) "
            "VALUES (?, ?, ?, 'admin', 'premium', ?)",
            (config.ADMIN_EMAIL, hash_password(password), "Administrateur", utcnow()),
        )

    # Un mot de passe généré n'existe nulle part ailleurs : il DOIT être affiché,
    # sinon le compte administrateur devient inaccessible. Il passe par la
    # sortie standard brute et non par le journal structuré : pour ne jamais
    # l'écrire dans les journaux, définir XEER_ADMIN_PASSWORD (voir DEPLOY.md).
    if genere:
        print(f"[Xeer AI] Compte admin créé : {config.ADMIN_EMAIL} / {password}")
        print("[Xeer AI] Définissez XEER_ADMIN_PASSWORD pour un mot de passe stable.")
        log.warning(
            "Mot de passe administrateur généré et affiché une fois sur la sortie "
            "standard. Changez-le, puis définissez XEER_ADMIN_PASSWORD."
        )


def startup():
    # Refuse de démarrer si la configuration de production n'est pas sûre
    # (secrets par défaut) ; signale les points d'attention restants.
    for warning in config.check_production_config():
        log.warning(warning)

    init_db()
    seed_admin()
    log.info("Base de données prête", extra={"backend": database.backend_name()})
    # Documents privés (phase 6) : la RLS ne protège rien si le rôle de base de
    # données de l'application est superutilisateur ou BYPASSRLS.
    from app.orgs import documents as org_documents

    rls_warning = org_documents.rls_warning()
    if rls_warning:
        log.warning(rls_warning)

    # Préchauffage du moteur RAG dans un fil séparé : le serveur répond
    # immédiatement (le health check ne doit pas attendre), et le premier client
    # ne paie pas le chargement du modèle d'embeddings.
    if not config.DEMO_MODE:
        from app.services import rag

        threading.Thread(target=rag.warm, name="rag-warmup", daemon=True).start()

    # Moteur Droit activé avec embeddings locaux (option A) : modèle chargé en
    # tâche de fond, pour que la première question ne paie pas ~10 s.
    if config.LAW_ENGINE_ENABLED and config.LAW_EMBEDDING_BACKEND == "local":
        threading.Thread(target=_warm_law_embedder, name="law-warmup", daemon=True).start()

    # Bibliothèque juridique avec le runner « thread » : reprendre les imports
    # restés en file (instance redémarrée entre le dépôt et le traitement).
    if (config.LAW_LIBRARY_ENABLED and config.LAW_INGEST_RUNNER == "thread"
            and database.IS_POSTGRES):
        from app.ingest import worker

        worker.kick()


def _warm_law_embedder() -> None:
    try:
        from app.rag.embeddings import get_embedder

        get_embedder().embed_query("préchauffage")
        log.info("Modèle d'embeddings du moteur Droit préchargé")
    except Exception:  # noqa: BLE001 — diagnostic, ne doit rien casser
        log.exception("Préchargement du modèle d'embeddings du moteur Droit impossible")


@app.get("/api/health")
def health():
    """État de l'API — sert aussi de health check DigitalOcean.

    `demo_mode: false` + `openai_key_set` + `rag_ready` tous vrais = mode
    complet réellement actif (vraie IA sur le corpus indexé).
    """
    from app.services import rag

    return {
        "status": "ok",
        "app": config.APP_NAME,
        "version": config.APP_VERSION,
        "demo_mode": config.DEMO_MODE,
        "payments_mode": config.PAYMENTS_MODE,
        "llm_model": config.OPENAI_MODEL,
        "openai_key_set": bool(config.OPENAI_API_KEY),
        "rag_ready": rag.index_ready(),
        "embed_model_cached": rag.model_cached(),
        "embed_model_loaded": rag.model_loaded(),
        "database": database.backend_name(),
        "persistent_storage": database.IS_POSTGRES,
    }


@app.get("/api/health/ready")
def health_ready():
    """Disponibilité RÉELLE : l'instance peut-elle répondre à une question ?

    Sert de sonde de démarrage sur Cloud Run. Celui-ci ne garantit le processeur
    pendant le démarrage que jusqu'à ce que cette sonde réponde : tant que le
    modèle d'embeddings n'est pas en mémoire, elle renvoie 503, ce qui laisse le
    préchauffage aller à son terme au lieu de le faire payer au premier client.

    Elle ne sert PAS de sonde de vivacité (`/api/health`) : une panne de base ne
    doit pas faire redémarrer les instances en boucle.
    """
    checks: dict[str, str] = {}

    try:
        with get_db() as db:
            db.execute("SELECT 1").fetchone()
        checks["database"] = "ok"
    except Exception:  # noqa: BLE001 — l'état suffit, le détail va au journal
        log.exception("Disponibilité : base injoignable")
        checks["database"] = "injoignable"

    if config.DEMO_MODE:
        checks["rag"] = "demo"
    else:
        from app.services import rag

        if rag.warm_error():
            checks["rag"] = "echec"
        elif not rag.index_ready():
            checks["rag"] = "index_absent"
        elif not rag.model_loaded():
            checks["rag"] = "chargement"
        else:
            checks["rag"] = "ok"

    ready = checks["database"] == "ok" and checks["rag"] in ("ok", "demo")
    return JSONResponse({"ready": ready, **checks}, status_code=200 if ready else 503)


# Le frontend (landing, app, admin, PWA) est servi à la racine.
app.mount("/", StaticFiles(directory=FRONTEND_DIR, html=True), name="frontend")
