"""Configuration centrale de Xeer AI (variables d'environnement)."""
import os
import secrets
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

# --- Cache des modèles d'embeddings ---
# Par défaut, sentence-transformers télécharge son modèle (~460 Mo) depuis
# HuggingFace au PREMIER usage. Sur un PaaS, cela signifie : première question
# très lente, et dépendance à la disponibilité de HuggingFace en production.
# On force donc le cache DANS le dossier de l'application, pour que le modèle
# téléchargé pendant le build soit embarqué dans l'image d'exécution.
#
# Chemin RELATIF au répertoire courant, résolu à l'exécution — et non calculé
# depuis l'emplacement de ce fichier : le préfixe absolu du dossier applicatif
# diffère entre le build et l'exécution sur App Platform, ce qui faisait manquer
# le cache et retéléchargeait le modèle. C'est la même mécanique que
# XEER_CHROMA_DIR, qui fonctionne pour cette raison.
MODEL_CACHE_DIR = str(Path(os.getenv("XEER_MODEL_CACHE", ".model_cache")).resolve())
os.environ.setdefault("HF_HOME", MODEL_CACHE_DIR)
os.environ.setdefault("SENTENCE_TRANSFORMERS_HOME", MODEL_CACHE_DIR)

# --- Général ---
APP_NAME = "Xeer AI"
APP_VERSION = "4.2.0"

# Clé de signature des jetons d'authentification. Avec la valeur par défaut,
# n'importe qui peut forger un jeton (y compris admin) : elle est donc refusée
# en production (voir check_production_config).
DEFAULT_SECRET_KEY = "change-me-in-production"
# .strip() : un secret créé par `echo … | gcloud secrets create` se termine par un
# retour à la ligne ; sans le retirer, la clé changerait et les sessions aussi.
SECRET_KEY = os.getenv("XEER_SECRET_KEY", DEFAULT_SECRET_KEY).strip() or DEFAULT_SECRET_KEY
TOKEN_TTL_HOURS = int(os.getenv("XEER_TOKEN_TTL_HOURS", "72"))

# Stockage : PostgreSQL si DATABASE_URL est fourni (base managée = données
# persistantes), sinon fichier SQLite local.
DATABASE_URL = os.getenv("DATABASE_URL", "").strip()
DATABASE_PATH = os.getenv("XEER_DATABASE_PATH", "xeer.db")
# Connexions PostgreSQL simultanées par instance. À multiplier par le nombre
# d'instances pour rester sous la limite de la base (25 sur la plus petite
# instance Cloud SQL).
DB_POOL_SIZE = max(1, int(os.getenv("XEER_DB_POOL_SIZE", "5")))
# Migrations de schéma (Alembic) appliquées au démarrage. À 0, elles se lancent
# à la main (`alembic upgrade head`) : utile pour les jouer sur la base de
# staging, puis de production, avant de déployer le code qui en dépend.
AUTO_MIGRATE = os.getenv("XEER_AUTO_MIGRATE", "1") == "1"

# Mode démo : /ask répond sans RAG ni OpenAI (utile pour tester l'app
# complète sans clé API ni index vectoriel). Auto-activé quand aucune clé
# OpenAI n'est configurée, pour qu'un déploiement de démonstration fonctionne
# toujours (chat simulé, aucune dépendance lourde requise).
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "").strip()
# Démo demandée explicitement, à distinguer du repli automatique ci-dessous :
# un déploiement de production sans clé OpenAI retombe en démo, mais ne doit
# pas pour autant hériter des identifiants de démonstration.
DEMO_MODE_EXPLICIT = os.getenv("XEER_DEMO_MODE", "0") == "1"
DEMO_MODE = DEMO_MODE_EXPLICIT or not OPENAI_API_KEY

# Repli en démo NON demandé (clé OpenAI absente ou mal collée) avec la clé de
# signature par défaut : cette clé est publique, donc n'importe qui pourrait
# forger un jeton administrateur. On la remplace par une clé aléatoire propre
# à ce processus : l'application démarre (pratique en local), les jetons sont
# simplement invalidés à chaque redémarrage — et personne ne peut en forger.
SECRET_KEY_EPHEMERAL = (
    SECRET_KEY == DEFAULT_SECRET_KEY and DEMO_MODE and not DEMO_MODE_EXPLICIT
)
if SECRET_KEY_EPHEMERAL:
    SECRET_KEY = secrets.token_urlsafe(48)


# --- RAG / LLM ---
DB_DIR = os.getenv("XEER_CHROMA_DIR", "chroma_db")
COLLECTION_NAME = "xeer_chunks"
# Pages du corpus Xeer affichables depuis une réponse (texte nettoyé, présent
# dans l'image Docker) et, si ce fichier existe, PDF source pour l'image de la
# page. data/raw est exclu de l'image (.dockerignore) : en production, sans ce
# fichier, seule la page texte est proposée.
XEER_PAGES_DIR = Path(os.getenv("XEER_PAGES_DIR", "data/pages/clean"))
XEER_SOURCE_PDF = Path(os.getenv("XEER_SOURCE_PDF", "data/raw/Xeer dhaqameed xeer ciise.pdf"))
EMBED_MODEL_NAME = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
# Modèle OpenAI réel utilisé par l'API (doit exister côté OpenAI).
# `gpt-4o-mini` est un bon défaut : multilingue (somali/arabe/français/anglais),
# économique et disponible. Passe à `gpt-4o` pour une qualité supérieure.
OPENAI_MODEL = os.getenv("OPENAI_MODEL", "gpt-4o-mini")
MAX_HISTORY_MESSAGES = 6  # 3 échanges user/assistant
# Délai maximal d'un appel OpenAI. Le défaut du SDK est de 10 minutes : un
# appel lent immobiliserait un fil du serveur pendant tout ce temps.
OPENAI_TIMEOUT_SECONDS = float(os.getenv("XEER_OPENAI_TIMEOUT", "30"))
# Plafond de questions par utilisateur et par jour, TOUS plans confondus.
# Le quota mensuel ne protège pas les comptes illimités : sans ce plafond, un
# compte Premium (ou volé) peut générer des dizaines de milliers d'appels payants.
DAILY_QUESTION_CAP = int(os.getenv("XEER_DAILY_QUESTION_CAP", "200"))

# --- Fournisseurs LLM par moteur (voir app/llm/) ---
# Noms : « current » (API OpenAI ci-dessus) ou « vllm » (serveur compatible
# OpenAI, Qwen). Le moteur Xeer reste sur « current » : son appel vit dans
# app/services/rag.py, que la règle du projet interdit de réécrire.
LLM_PROVIDER_XEER = os.getenv("LLM_PROVIDER_XEER", "current").strip()
LLM_PROVIDER_LAW = os.getenv("LLM_PROVIDER_LAW", "vllm").strip()
# Secours si le principal est indisponible. Vide = aucun : obligatoire pour un
# déploiement sur site (banques), où aucune donnée ne doit sortir du réseau.
LLM_FALLBACK_LAW = os.getenv("LLM_FALLBACK_LAW", "").strip()
# 3e appel du mode comparatif : même fournisseur que le droit par défaut.
LLM_PROVIDER_COMPARISON = os.getenv("LLM_PROVIDER_COMPARISON", LLM_PROVIDER_LAW).strip()
LLM_FALLBACK_COMPARISON = os.getenv("LLM_FALLBACK_COMPARISON", LLM_FALLBACK_LAW).strip()
# Mode « thinking » de Qwen : coupé pour les réponses RAG (coût et latence),
# activable pour la synthèse du mode comparatif.
LLM_THINKING_COMPARISON = os.getenv("LLM_THINKING_COMPARISON", "0") == "1"
# Analyse de contrats (phase 7) : documents CLIENTS. Qwen auto-hébergé par
# défaut et AUCUN secours par défaut (pas d'héritage de LLM_FALLBACK_LAW) :
# un contrat ne part jamais vers un service tiers sans décision explicite.
LLM_PROVIDER_CONTRACTS = os.getenv("LLM_PROVIDER_CONTRACTS", "vllm").strip()
LLM_FALLBACK_CONTRACTS = os.getenv("LLM_FALLBACK_CONTRACTS", "").strip()
# Découpage : sections de texte envoyées au LLM (une requête chacune), au plus N.
CONTRACT_SECTION_CHARS = int(os.getenv("CONTRACT_SECTION_CHARS", "12000"))
CONTRACT_MAX_SECTIONS = int(os.getenv("CONTRACT_MAX_SECTIONS", "8"))
# Génération documentaire (phase 8) : faits fournis par le client => même règle
# que les contrats (Qwen auto-hébergé, aucun secours par défaut).
LLM_PROVIDER_DRAFTING = os.getenv("LLM_PROVIDER_DRAFTING", "vllm").strip()
LLM_FALLBACK_DRAFTING = os.getenv("LLM_FALLBACK_DRAFTING", "").strip()
DRAFTING_TOP_K = int(os.getenv("DRAFTING_TOP_K", "8"))

# Serveur vLLM (compatible OpenAI). VLLM_BASE_URL se termine par /v1.
VLLM_BASE_URL = os.getenv("VLLM_BASE_URL", "").strip()
VLLM_MODEL = os.getenv("VLLM_MODEL", "Qwen/Qwen3-8B-FP8").strip()
VLLM_API_KEY = os.getenv("VLLM_API_KEY", "").strip()
VLLM_AUTH = os.getenv("VLLM_AUTH", "api_key").strip()  # api_key | google_id_token | none
VLLM_TIMEOUT_SECONDS = float(os.getenv("VLLM_TIMEOUT", "60"))
VLLM_MAX_TOKENS = int(os.getenv("VLLM_MAX_TOKENS", "1024"))
VLLM_TEMPERATURE = float(os.getenv("VLLM_TEMPERATURE", "0.1"))
# 0 pour un modèle sans gabarit Qwen3 (le paramètre enable_thinking n'est pas envoyé).
VLLM_THINKING_SUPPORTED = os.getenv("VLLM_THINKING_SUPPORTED", "1") == "1"

# --- Moteur Droit de Djibouti (corpus djibouti_law, PostgreSQL + pgvector) ---
# Désactivé par défaut : la production ne change pas tant qu'il n'est pas
# activé explicitement. Exige PostgreSQL avec l'extension « vector ».
LAW_ENGINE_ENABLED = os.getenv("LAW_ENGINE_ENABLED", "0") == "1"
# Embeddings du corpus de droit (JAMAIS ceux de la collection Xeer).
#   local             : sentence-transformers dans le processus (CLI, sur site)
#   openai_compatible : POST {LAW_EMBEDDING_BASE_URL}/embeddings (vLLM --runner pooling)
LAW_EMBEDDING_BACKEND = os.getenv("LAW_EMBEDDING_BACKEND", "local").strip()
LAW_EMBEDDING_MODEL = os.getenv("LAW_EMBEDDING_MODEL", "BAAI/bge-m3").strip()
LAW_EMBEDDING_BASE_URL = os.getenv("LAW_EMBEDDING_BASE_URL", "").strip()
LAW_EMBEDDING_API_KEY = os.getenv("LAW_EMBEDDING_API_KEY", "").strip()
LAW_EMBEDDING_AUTH = os.getenv("LAW_EMBEDDING_AUTH", "api_key").strip()  # api_key | google_id_token | none
# Préfixe ajouté aux QUESTIONS seulement (ex. consigne d'un Qwen3-Embedding) ;
# vide pour bge-m3, qui n'en demande pas.
LAW_EMBEDDING_QUERY_PREFIX = os.getenv("LAW_EMBEDDING_QUERY_PREFIX", "")
LAW_EMBEDDING_TIMEOUT = float(os.getenv("LAW_EMBEDDING_TIMEOUT", "30"))
# Reranker (cross-encoder) : none | local | http (POST {base}/rerank, API vLLM).
LAW_RERANKER_BACKEND = os.getenv("LAW_RERANKER_BACKEND", "none").strip()
LAW_RERANKER_MODEL = os.getenv("LAW_RERANKER_MODEL", "BAAI/bge-reranker-v2-m3").strip()
LAW_RERANKER_BASE_URL = os.getenv("LAW_RERANKER_BASE_URL", "").strip()
LAW_RERANKER_API_KEY = os.getenv("LAW_RERANKER_API_KEY", "").strip()
LAW_RERANKER_AUTH = os.getenv("LAW_RERANKER_AUTH", "api_key").strip()
# Seuils en dessous desquels le moteur répond « aucune base trouvée ». Valeurs
# de départ, À CALIBRER avec tests/eval/law_eval.jsonl (dépendent du modèle).
LAW_MIN_SIMILARITY = float(os.getenv("LAW_MIN_SIMILARITY", "0.45"))
LAW_MIN_RERANK_SCORE = float(os.getenv("LAW_MIN_RERANK_SCORE", "0.20"))
LAW_TOP_K = int(os.getenv("LAW_TOP_K", "6"))
LAW_CANDIDATES = int(os.getenv("LAW_CANDIDATES", "30"))
# Ingestion (CLI) : taille maximale d'un PDF, découpage des articles longs,
# dossier où le PDF original est conservé.
LAW_MAX_FILE_MB = int(os.getenv("LAW_MAX_FILE_MB", "50"))
LAW_MAX_ARTICLE_TOKENS = int(os.getenv("LAW_MAX_ARTICLE_TOKENS", "1500"))
# Garde-fous contre les fichiers piégés (phase 15) : nombre de pages d'un PDF
# importé (texte + OCR, page par page) et taille maximale, en pixels, du plus
# grand côté d'une image de page rendue (une page géante saturerait la mémoire).
LAW_MAX_PDF_PAGES = int(os.getenv("LAW_MAX_PDF_PAGES", "2000"))
PAGE_RENDER_MAX_PX = int(os.getenv("PAGE_RENDER_MAX_PX", "3000"))
# Suivi des appels LLM (phase 16) : une ligne par appel (jamais de texte), tableau
# de bord super_admin, coûts estimés à partir de tarifs SAISIS. Désactivé par défaut.
LLM_USAGE_ENABLED = os.getenv("LLM_USAGE_ENABLED", "0") == "1"
# Notifications par email (phase 18) : SMTP générique (tout fournisseur : Brevo,
# SendGrid, Mailgun, Amazon SES, Microsoft 365, Google Workspace…). Désactivé par
# défaut. SMTP_PASSWORD vient de Secret Manager, jamais du code. Sur Cloud Run, le
# port 25 sortant est bloqué : utiliser 587 (STARTTLS) ou 465 (SSL).
EMAIL_ENABLED = os.getenv("EMAIL_ENABLED", "0") == "1"
SMTP_HOST = os.getenv("SMTP_HOST", "").strip()
SMTP_PORT = int(os.getenv("SMTP_PORT", "587"))
SMTP_SECURITY = os.getenv("SMTP_SECURITY", "starttls").strip().lower()   # starttls | ssl
SMTP_USERNAME = os.getenv("SMTP_USERNAME", "").strip()
SMTP_PASSWORD = os.getenv("SMTP_PASSWORD", "")
SMTP_TIMEOUT_SECONDS = float(os.getenv("SMTP_TIMEOUT_SECONDS", "15"))
EMAIL_FROM = os.getenv("EMAIL_FROM", "").strip()            # ex. « Xeer AI <no-reply@…> »
EMAIL_REPLY_TO = os.getenv("EMAIL_REPLY_TO", "").strip()
EMAIL_MAX_ATTEMPTS = int(os.getenv("EMAIL_MAX_ATTEMPTS", "5"))
# Adresse publique de l'application, pour les liens des emails. Jamais déduite de
# l'en-tête Host d'une requête (falsifiable : lien piégé dans un email légitime).
PUBLIC_BASE_URL = os.getenv("PUBLIC_BASE_URL", "").strip().rstrip("/")
LAW_STORAGE_DIR = os.getenv("LAW_STORAGE_DIR", "data/law/originals")
LAW_OCR_LANG = os.getenv("LAW_OCR_LANG", "fra")
# Bibliothèque juridique (phase 4, écrans super_admin / legal_editor). Désactivée
# par défaut : avec le runner « thread », l'import charge bge-m3 dans l'API
# (≈ 2,1 Go), à n'activer que là où la mémoire est prévue (staging 4Gi).
LAW_LIBRARY_ENABLED = os.getenv("LAW_LIBRARY_ENABLED", "0") == "1"
# Veille réglementaire (phase 10) : articles suivis et alertes dans l'application.
REGULATORY_WATCH_ENABLED = os.getenv("REGULATORY_WATCH_ENABLED", "0") == "1"

# --- Élargissement du corpus (phase 12) : critères INFORMATIFS de préparation d'un
# domaine (aucun texte n'est masqué ni bloqué). Voir docs/CORPUS_DOMAINS.md.
LAW_CAMPAIGN_MIN_VALIDATED = int(os.getenv("LAW_CAMPAIGN_MIN_VALIDATED", "8"))
LAW_CAMPAIGN_MIN_REFUSALS = int(os.getenv("LAW_CAMPAIGN_MIN_REFUSALS", "2"))
LAW_CAMPAIGN_MIN_RECALL = float(os.getenv("LAW_CAMPAIGN_MIN_RECALL", "0.8"))
LAW_CAMPAIGN_MIN_CORRECT_REFUSAL = float(os.getenv("LAW_CAMPAIGN_MIN_CORRECT_REFUSAL", "0.8"))
LAW_CAMPAIGN_MAX_FALSE_REFUSAL = float(os.getenv("LAW_CAMPAIGN_MAX_FALSE_REFUSAL", "0.2"))
LAW_CAMPAIGN_MIN_DOMAIN_PRECISION = float(os.getenv("LAW_CAMPAIGN_MIN_DOMAIN_PRECISION", "0.8"))
# Où sont conservés les fichiers originaux : database (table legal_files,
# partagée entre l'API et le job d'ingestion) | local (LAW_STORAGE_DIR, sur site).
LAW_STORAGE_BACKEND = os.getenv("LAW_STORAGE_BACKEND", "database").strip()
# Exécution des imports déposés par l'interface (phase 4) :
#   thread        : fil de fond dans l'API (local, sur site, ou Cloud Run avec
#                   CPU toujours alloué) ;
#   cloud_run_job : l'API déclenche le Cloud Run Job LAW_INGEST_JOB, qui vide la file ;
#   external      : l'API met en file seulement (python -m app.ingest.worker --drain).
LAW_INGEST_RUNNER = os.getenv("LAW_INGEST_RUNNER", "thread").strip()
LAW_INGEST_JOB = os.getenv("LAW_INGEST_JOB", "").strip()          # nom du Cloud Run Job
GCP_PROJECT_ID = os.getenv("GCP_PROJECT_ID", "").strip()
GCP_REGION = os.getenv("GCP_REGION", "europe-west1").strip()
# Filtre anti-injection avant indexation : heuristic | http | none.
LAW_INJECTION_DETECTOR = os.getenv("LAW_INJECTION_DETECTOR", "heuristic").strip()
LAW_INJECTION_DETECTOR_URL = os.getenv("LAW_INJECTION_DETECTOR_URL", "").strip()
LAW_INJECTION_DETECTOR_API_KEY = os.getenv("LAW_INJECTION_DETECTOR_API_KEY", "").strip()

# --- Compte administrateur initial ---
ADMIN_EMAIL = os.getenv("XEER_ADMIN_EMAIL", "admin@xeer.ai")
ADMIN_PASSWORD = os.getenv("XEER_ADMIN_PASSWORD", "").strip()
# Mot de passe admin par défaut en mode démo (si XEER_ADMIN_PASSWORD non défini) :
# garantit une connexion admin stable et identique sur toutes les instances.
DEMO_ADMIN_PASSWORD = "xeer-demo-2026"

# --- Abonnements ---
# quota = nombre de questions par mois (None = illimité)
PLANS = {
    "free": {
        "name": "Gratuit",
        "price_usd": 0,
        "quota": 3,
    },
    "premium": {
        "name": "Premium",
        "price_usd": 10,
        "quota": None,
    },
    "organization": {
        "name": "Organisation",
        "price_usd": None,  # prix négociable, fixé par l'admin
        "quota": None,
    },
}
# Offres ORGANISATION (phase 6) : configuration seulement. Aucune n'a de prix
# ici (devis, fixé hors application) et aucune ne touche aux tarifs ni aux
# intégrations de paiement ci-dessus. `features` = drapeaux vérifiés côté
# serveur ; `monthly_quota` = quota mensuel PARTAGÉ par défaut de
# l'organisation (None = aucun plafond d'organisation ; le super_admin peut en
# fixer un par organisation). Surcharge possible par XEER_ORG_PLANS_JSON.
ORG_PLANS = {
    # Offre historique (comptes « organization ») : comportement inchangé.
    "organization": {
        "name": "Organisation",
        "features": {"law_engine": True, "comparison": True, "org_documents": True,
                     "audit_logs": True, "contract_analysis": True,
                     "document_generation": True},
        "monthly_quota": None,
    },
    "organization_research": {
        "name": "Organisation — recherche",
        "features": {"law_engine": True, "comparison": True, "org_documents": False,
                     "audit_logs": True, "contract_analysis": False,
                     "document_generation": False},
        "monthly_quota": None,
    },
}
if os.getenv("XEER_ORG_PLANS_JSON"):
    import json as _json

    ORG_PLANS = _json.loads(os.environ["XEER_ORG_PLANS_JSON"])
ORG_INVITATION_DAYS = int(os.getenv("XEER_ORG_INVITATION_DAYS", "7"))
# Clé maîtresse (Secret Manager) du chiffrement des documents privés : une clé
# AES-256 par organisation en est dérivée (HKDF). Vide = documents privés
# désactivés (503). Format : 32 octets en base64 url-safe.
ORG_DOCS_ENCRYPTION_KEY = os.getenv("ORG_DOCS_ENCRYPTION_KEY", "")
ORG_DOCS_KEY_VERSION = int(os.getenv("ORG_DOCS_KEY_VERSION", "1"))
# Passages de documents privés ajoutés au contexte du moteur Droit (au plus).
ORG_DOCS_TOP_K = int(os.getenv("ORG_DOCS_TOP_K", "3"))

PREMIUM_PRICE_USD = 10.0
SUBSCRIPTION_DAYS = 30

# --- Paiements ---
# Sandbox par défaut : les paiements sont simulés de bout en bout.
# Passer XEER_PAYMENTS_MODE=live avec les identifiants marchands pour la prod.
PAYMENTS_MODE = os.getenv("XEER_PAYMENTS_MODE", "sandbox")
# Confirmer soi-même un paiement simulé offre le Premium : réservé à la démo
# demandée explicitement (ou à XEER_SANDBOX_CONFIRM=1 pour une recette).
SANDBOX_CONFIRM_ALLOWED = (
    DEMO_MODE_EXPLICIT or os.getenv("XEER_SANDBOX_CONFIRM", "0") == "1"
)

# WaafiPay (Waafi / mobile money — Djibouti, Somalie)
WAAFI_API_URL = os.getenv("WAAFI_API_URL", "https://api.waafipay.net/asm")
WAAFI_MERCHANT_UID = os.getenv("WAAFI_MERCHANT_UID", "")
WAAFI_API_USER_ID = os.getenv("WAAFI_API_USER_ID", "")
WAAFI_API_KEY = os.getenv("WAAFI_API_KEY", "")

# CAC Bank (CAC Pay)
CACBANK_API_URL = os.getenv("CACBANK_API_URL", "")
CACBANK_MERCHANT_ID = os.getenv("CACBANK_MERCHANT_ID", "")
CACBANK_API_KEY = os.getenv("CACBANK_API_KEY", "")

# Cartes Visa / MasterCard (passerelle compatible Stripe)
CARD_GATEWAY_API_URL = os.getenv("CARD_GATEWAY_API_URL", "https://api.stripe.com/v1")
CARD_GATEWAY_SECRET_KEY = os.getenv("CARD_GATEWAY_SECRET_KEY", "")

# --- Secrets de signature des webhooks de paiement ---
# Un callback non signé permettrait d'activer un abonnement sans payer : il
# suffirait de poster la référence d'un paiement en attente. Chaque fournisseur
# signe donc ses callbacks avec un secret partagé, vérifié à la réception.
WAAFI_WEBHOOK_SECRET = os.getenv("WAAFI_WEBHOOK_SECRET", "")
CACBANK_WEBHOOK_SECRET = os.getenv("CACBANK_WEBHOOK_SECRET", "")
CARD_WEBHOOK_SECRET = os.getenv("CARD_WEBHOOK_SECRET", "")

# Tolérance de rejeu des webhooks horodatés (secondes).
WEBHOOK_TIMESTAMP_TOLERANCE = int(os.getenv("XEER_WEBHOOK_TOLERANCE", "300"))

# --- Limitation de débit ---
# Protège contre le bruteforce des mots de passe et l'abus de /ask (qui
# consomme des crédits OpenAI à chaque appel). Compteurs en mémoire, donc par
# instance : suffisant avec instance_count=1, à déporter vers Redis au-delà.
RATE_LIMIT_ENABLED = os.getenv("XEER_RATE_LIMIT_ENABLED", "1") == "1"
# Nombre de proxys de confiance devant l'application : 1 sur Cloud Run ou App
# Platform en direct, 2 derrière un équilibreur de charge HTTPS en plus.
TRUSTED_PROXY_HOPS = max(1, int(os.getenv("XEER_TRUSTED_PROXY_HOPS", "1")))

# --- CORS ---
# Le frontend est servi par la même origine que l'API : aucune origine tierce
# n'a besoin d'y accéder. Liste séparée par des virgules pour en autoriser
# (application mobile empaquetée, autre domaine), « * » pour tout ouvrir.
CORS_ORIGINS = [
    o.strip() for o in os.getenv("XEER_CORS_ORIGINS", "").split(",") if o.strip()
]

# --- Contrôles de sécurité au démarrage ---


def check_production_config() -> list[str]:
    """Vérifie la configuration de production. Lève si elle n'est pas sûre.

    Renvoie la liste des avertissements non bloquants. Ces contrôles évitent de
    mettre en ligne une plateforme facturant de vrais clients avec des secrets
    connus publiquement.
    """
    warnings: list[str] = []

    if DEMO_MODE:
        # Déploiement de démonstration : on informe sans bloquer.
        if SECRET_KEY_EPHEMERAL:
            warnings.append(
                "OPENAI_API_KEY absente et XEER_SECRET_KEY non définie : réponses "
                "simulées, et clé de signature aléatoire (les sessions sont "
                "perdues à chaque redémarrage). Définis les deux en production."
            )
        elif not DEMO_MODE_EXPLICIT:
            warnings.append(
                "OPENAI_API_KEY absente : les réponses sont simulées (mode démo "
                "par repli)."
            )
        if SECRET_KEY == DEFAULT_SECRET_KEY:
            warnings.append(
                "XEER_SECRET_KEY non définie (valeur par défaut) — acceptable "
                "en démo, jamais en production."
            )
        return warnings

    # --- Production (une clé OpenAI est configurée) ---
    if SECRET_KEY == DEFAULT_SECRET_KEY:
        raise RuntimeError(
            "XEER_SECRET_KEY utilise la valeur par défaut : les jetons "
            "d'authentification seraient forgeables par n'importe qui, y compris "
            "en tant qu'administrateur. Définis une longue chaîne aléatoire, "
            "p.ex. :  python -c \"import secrets; print(secrets.token_urlsafe(48))\""
        )
    if len(SECRET_KEY) < 32:
        raise RuntimeError(
            "XEER_SECRET_KEY trop courte (< 32 caractères) pour signer des "
            "jetons en production. Génère-en une longue et aléatoire."
        )
    if ADMIN_PASSWORD and ADMIN_PASSWORD == DEMO_ADMIN_PASSWORD:
        raise RuntimeError(
            f"XEER_ADMIN_PASSWORD vaut le mot de passe de démonstration "
            f"('{DEMO_ADMIN_PASSWORD}'), connu publiquement. Change-le avant "
            "d'ouvrir la plateforme à de vrais clients."
        )
    if not DATABASE_URL:
        warnings.append(
            "DATABASE_URL non définie : stockage SQLite local. Sur un PaaS, le "
            "disque est éphémère — comptes et paiements seront perdus au "
            "redéploiement. Branche une base PostgreSQL managée."
        )
    if PAYMENTS_MODE != "live":
        warnings.append(
            "XEER_PAYMENTS_MODE=sandbox : les paiements sont simulés, aucun "
            "encaissement réel."
        )
    return warnings
