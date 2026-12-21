# AUDIT — XEER AI, phase 0 (plateforme à deux moteurs)

Date : 2026-12-21. Lecture seule : aucun fichier applicatif modifié.
Base auditée : `main` au commit `07d532e` (fusion de la PR #13).
Méthode : lecture du code, exécution de la suite de tests en local (mode démo),
comptage du corpus. **Le service Cloud Run réel n'a pas été interrogé** : les
paramètres de déploiement ci-dessous viennent des scripts du dépôt et doivent être
confirmés sur la console (voir questions bloquantes).

Le fichier `AUDIT.md` à la racine est l'audit de sécurité précédent (refonte GCP,
novembre 2026). La plupart de ses points critiques et importants ont été corrigés
depuis ; ils sont repris au §9 seulement s'ils restent ouverts.

---

## 1. Stack réelle

| Couche | Réalité | Fichiers |
|---|---|---|
| Langage | Python 3.12 (image `python:3.12-slim`) | `Dockerfile` |
| Backend | FastAPI 0.162.5 + Uvicorn 0.54.0, **un seul processus** | `app/main.py`, `requirements.txt` |
| Frontend | HTML/CSS/JS statique sans framework ni build, servi par FastAPI à la racine | `frontend/*.html`, `frontend/assets/` |
| PWA | `manifest.webmanifest` + service worker (cache du shell, `/api/*` jamais en cache) | `frontend/sw.js` |
| Android | APK = Trusted Web Activity (Bubblewrap / PWABuilder) qui ouvre le site : **aucun code natif**, mêmes routes que la PWA | `docs/MOBILE_APK.md` |
| Base | PostgreSQL 16 (Cloud SQL) si `DATABASE_URL`, sinon SQLite fichier | `app/database.py`, `deploy/gcp/setup.sh:41` |
| Accès données | **Pas d'ORM.** SQL brut écrit « style SQLite », traduit vers PostgreSQL par une couche maison (`_translate` : `?`→`%s`, `INSERT OR IGNORE`, `RETURNING id`) ; pool `psycopg_pool` | `app/database.py:96-170` |
| Migrations | **Aucune.** `SCHEMA` = `CREATE TABLE IF NOT EXISTS`, joué à chaque démarrage par `init_db()` | `app/database.py:22-88, 270` |
| Dépendances | `pip` + fichiers `requirements*.txt` aux versions figées, pas de fichier de verrouillage transitif | `requirements*.txt` |
| Tests | pytest 9.2.0, httpx | `requirements-dev.txt`, `tests/` |

Fichiers de dépendances : `requirements-demo.txt` (API sans IA), `requirements.txt`
(+ `openai==3.50.0`, `chromadb==1.5.9`, `sentence-transformers==6.3.0`, `psycopg`),
`requirements-dev.txt` (tests), `requirements-scripts.txt` (OCR hors ligne :
PyMuPDF 2.1, pytesseract, deep-translator).

## 2. Pipeline RAG Xeer actuel

| Étape | Réalité | Fichier:ligne |
|---|---|---|
| Source | PDF scanné `data/raw/Xeer dhaqameed xeer ciise.pdf` (75 Mo, versionné) | `scripts/extract_text.py:40` |
| Extraction | OCR Tesseract `eng` page par page (pas de modèle somali disponible), hors ligne | `scripts/extract_text.py` |
| Nettoyage | 131 pages → `data/pages/clean/page_NNN.txt` (somali) ; traductions `fr/` et `en/` présentes mais **non indexées** | `scripts/clean_text.py`, `scripts/translate_text.py` |
| Découpage | Paragraphes, filtre de bruit OCR par paragraphe, fusion jusqu'à 900 caractères, minimum 120 ; préfixe `Bogga NNN - Xeer Ciise` | `scripts/build_vector_store.py:23-140` |
| Volume | **173 chunks** indexés, 3 écartés (comptage local du 2026-12-21) | idem |
| Identifiants | Déterministes : `so_page_{page}_chunk_{idx:03}` | `scripts/build_vector_store.py:126` |
| Métadonnées | `lang`, `page`, `chunk_index`, `source_file` | `scripts/build_vector_store.py:128` |
| Embeddings | `sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2`, dimension 384, en local CPU | `app/config.py:74`, `scripts/build_vector_store.py:21` |
| Collection | ChromaDB `xeer_chunks` (et **non** `xeer_ciise`), métrique par défaut (L2), client `PersistentClient` embarqué | `app/config.py:73`, `scripts/build_vector_store.py:164-167` |
| Persistance Chroma | **Dans l'image Docker** : index reconstruit à chaque `docker build` (`delete_collection` puis `create_collection`), copié dans `/app/chroma_db`. Pas de volume ni de bucket ; en lecture seule de fait | `Dockerfile:33-35, 45` |
| Retriever | Requête vectorielle `n_results = max(min(top_k,10),8)`, filtre de bruit `is_bad_result`, tri par distance puis score mots-clés, **5 gardés** | `app/services/rag.py:119-158, 437-447` |
| Prompt système | Construit selon la langue détectée (`detect_language` : arabe par alphabet, sinon mots-outils so/fr/en) ; structure en 3 sections avec emojis 🔹/📌 ; question et extraits entre `<question>`/`<extraits>` avec consigne anti-injection | `app/services/rag.py:186-330` |
| LLM | OpenAI Chat Completions, `OPENAI_MODEL` (défaut `gpt-4o-mini`), `temperature=0.1`, `max_tokens=500`, timeout 30 s, 1 retry | `app/services/rag.py:112-116, 381-386` |
| Citations | Texte libre généré par le modèle (`📌 … bogga XXX`) + liste structurée `sources[]` (id, page, chunk_index, source_file, distance, score, extrait 500 car.) renvoyée et stockée en JSON dans `messages.sources` | `app/routers/chat.py:85-111` |
| Mémoire | 6 derniers messages de la conversation (`MAX_HISTORY_MESSAGES`) réinjectés comme historique | `app/config.py:79`, `app/services/conversations.py:83` |
| Mode démo | Sans clé OpenAI ou `XEER_DEMO_MODE=1` : réponse simulée, aucun appel RAG | `app/services/rag.py:415-447` |
| Préchauffage | Thread au démarrage ; sonde `/api/health/ready` = 503 tant que le modèle n'est pas en mémoire | `app/main.py:150-152, 184-215` |

Point d'attention pour la phase 1 : `search_xeer` est la frontière naturelle pour
l'adaptateur (elle renvoie `id`, `doc`, `meta`, `dist`, `score`) ;
`generate_openai_answer` porte le prompt et l'appel LLM. Les deux s'enveloppent sans
modification.

## 3. Routes API

| Méthode | Chemin | Auth | Remarque |
|---|---|---|---|
| GET | `/api/health` | publique | expose version, modèle, mode paiement, type de base |
| GET | `/api/health/ready` | publique | sonde de démarrage Cloud Run |
| POST | `/api/auth/register` | publique | limite 5/h/IP |
| POST | `/api/auth/login` | publique | limite 10/5 min/IP |
| GET | `/api/auth/me` | utilisateur | |
| PUT | `/api/auth/profile` | utilisateur | |
| PUT | `/api/auth/password` | utilisateur | invalide les jetons antérieurs |
| POST | `/api/chat/ask` | utilisateur | **route de chat utilisée par la PWA et l'APK** ; 20/min, quota mensuel, plafond journalier |
| GET | `/api/chat/conversations` | utilisateur | |
| GET | `/api/chat/conversations/{conv_id}` | utilisateur (propriétaire) | |
| DELETE | `/api/chat/conversations/{conv_id}` | utilisateur (propriétaire) | |
| POST | `/api/chat/messages/{message_id}/feedback` | utilisateur (propriétaire) | |
| GET | `/api/billing/plans` | publique | |
| POST | `/api/billing/checkout` | utilisateur | Premium seulement ; 10/10 min |
| POST | `/api/billing/confirm` | utilisateur | refusé hors démo explicite / `XEER_SANDBOX_CONFIRM` |
| POST | `/api/billing/webhook/{provider_id}` | publique + signature HMAC (Stripe pour la carte) | 120/min |
| GET | `/api/billing/history` | utilisateur | |
| POST | `/api/billing/org-lead` | publique | formulaire « Organisation », 5/h |
| GET | `/api/admin/stats` | admin | |
| GET | `/api/admin/users` | admin | |
| PUT | `/api/admin/users/{user_id}/plan` | admin | |
| GET | `/api/admin/payments` | admin | |
| GET | `/api/admin/leads` | admin | |
| PUT | `/api/admin/leads/{lead_id}/status` | admin | |
| GET | `/*` | publique | fichiers statiques `frontend/` |

Il n'existe **aucune route** `/api/engines`, `/api/xeer/*`, `/api/law/*`,
`/api/comparison/*`, ni de route organisations.

## 4. Schéma de données actuel

Source unique : `app/database.py:22-88`. Dates en `TEXT` ISO, montants en `REAL`.

| Table | Colonnes clés | Relations |
|---|---|---|
| `users` | id, email (unique), password_hash, full_name, **role** (`user`/`admin`), **plan** (`free`/`premium`/`organization`), plan_expires_at, **org_name** (texte libre), custom_quota, created_at | — |
| `questions_log` | id, user_id, question (500 car.), created_at | → users ; sert au quota (1 ligne = 1 question) |
| `payments` | id, user_id, provider, method, amount_usd, plan, status (`pending`/`completed`/`failed`), reference (unique), provider_reference, created_at, completed_at | → users |
| `conversations` | id (UUID texte), user_id, title, created_at, updated_at | → users ; **pas de colonne `engine`** |
| `messages` | id, conversation_id, role, content, sources (JSON), feedback, created_at | → conversations (CASCADE) |
| `org_leads` | id, name, email, organization, message, status, created_at | — (prospects, pas des organisations) |

Il n'y a **pas de table `subscriptions`** (l'abonnement = `users.plan` +
`plan_expires_at`) ni de table `organizations` / `organization_members`.
« L'espace organisations » actuel = un plan tarifaire `organization` attribué à la
main par l'admin, un nom libre et un quota négocié par utilisateur.

## 5. Authentification, rôles, sessions

- Mots de passe : PBKDF2-SHA256, 260 000 itérations (`app/security.py:11-28`).
- Jeton maison `base64(payload).HMAC-SHA256` signé avec `XEER_SECRET_KEY`, durée 72 h,
  contenant `uid`, `exp` et `pv` (empreinte du hash du mot de passe : changer de mot de
  passe révoque les jetons) — `app/security.py:47-84`, `app/deps.py:11-37`.
- Stockage côté client : `localStorage` (`frontend/assets/api.js`).
- Rôles : **deux** seulement, `user` et `admin`, vérifiés par `require_admin`
  (`app/deps.py:40-43`). Pas de table de permissions.
- Pas de session serveur, pas de refresh token, pas de 2FA.

## 6. Intégrations de paiement

| Fournisseur | Initiation | Webhook | Variables (noms seulement) |
|---|---|---|---|
| Waafi (mobile money) | `app/services/payments/waafi.py` | HMAC, `app/services/payments/webhooks.py` | `WAAFI_API_URL`, `WAAFI_MERCHANT_UID`, `WAAFI_API_USER_ID`, `WAAFI_API_KEY`, `WAAFI_WEBHOOK_SECRET` |
| CAC Bank | `app/services/payments/cacbank.py` | HMAC | `CACBANK_API_URL`, `CACBANK_MERCHANT_ID`, `CACBANK_API_KEY`, `CACBANK_WEBHOOK_SECRET` |
| Carte Visa/MasterCard (API compatible Stripe) | `app/services/payments/card.py` | signature `Stripe-Signature` | `CARD_GATEWAY_API_URL`, `CARD_GATEWAY_SECRET_KEY`, `CARD_WEBHOOK_SECRET` |

Commun : `XEER_PAYMENTS_MODE` (`sandbox` par défaut), `XEER_SANDBOX_CONFIRM`,
`XEER_WEBHOOK_TOLERANCE`. Routage : `app/routers/billing.py` ; activation idempotente
`_activate_premium` (prolonge l'abonnement en cours). Tarifs codés en dur dans
`app/config.py:97-115` (Premium 10 USD / 30 jours, Gratuit 3 questions/mois).
Les phases 1 à 6 n'ont **aucune raison** de toucher à ces fichiers.

## 7. Déploiement

- Image : `Dockerfile` multi-étapes, utilisateur non-root ; torch CPU ; modèle
  d'embeddings **et** index Chroma produits au build et embarqués ; `HF_HUB_OFFLINE=1`.
- CI/CD : `cloudbuild.yaml` = tests (mode démo, SQLite) → build → push Artifact
  Registry → `gcloud run deploy --no-traffic --tag=candidat` → contrôle `/api/health/ready`
  et `/api/health` (PostgreSQL + mode non démo) → bascule du trafic.
- Paramètres Cloud Run **d'après `deploy/gcp/first-deploy.sh:24-33` et
  `config.env.example`** (non vérifiés sur le service réel) : région `europe-west1`,
  1 vCPU, 2 Gio, `--cpu-boost`, concurrence 20, timeout 120 s, min-instances 0,
  **max-instances 1** (limitation de débit en mémoire), Cloud SQL `db-f1-micro`
  PostgreSQL 16 par socket, 4 secrets Secret Manager (`XEER_SECRET_KEY`,
  `OPENAI_API_KEY`, `DATABASE_URL`, `XEER_ADMIN_PASSWORD`).
- Retour arrière : `deploy/gcp/rollback.sh` (bascule de trafic vers une révision).
- Anciennes cibles encore présentes : `.do/app.yaml` (DigitalOcean), `render.yaml`
  (démo), `Procfile`.
- **Pas d'environnement de staging.** La révision « candidat » tourne sans trafic
  mais **sur la même base de production** : tout changement de schéma joué au démarrage
  s'applique à la base de prod avant la bascule (voir risque R2).

## 8. Tests existants

`python -m pytest -q` : **116 tests, tous verts** (le 2026-12-21, en local, mode démo,
SQLite). Fichiers : `test_securite.py`, `test_parcours_client.py`,
`test_durcissement.py`, `test_langue.py`, `test_paiements.py`, `test_garde_fous_ia.py`.

Couverture approximative (pas d'outil de couverture configuré) :
- bien couverts : auth, jetons, quotas, limitation de débit, signatures et statuts
  de webhook, en-têtes HTTP, détection de langue, construction du prompt ;
- **non couverts** : retrieval réel (Chroma + modèle jamais chargés en CI), appel
  OpenAI réel, couche PostgreSQL (`_translate`, pool), frontend.

Conséquence pour la phase 1 : le test de non-régression sur les identifiants de
passages a besoin du vrai modèle et du vrai index (~500 Mo, torch). Il ne peut pas
tourner dans l'étape `tests` actuelle de Cloud Build sans l'alourdir.

## 9. Risques identifiés

| # | Risque | Gravité | Détail |
|---|---|---|---|
| R1 | Pas d'outil de migration | Élevée pour la suite | Ajouter `conversations.engine` (phase 1) puis les tables juridiques (phase 3) sans outil versionné ni downgrade. `CREATE TABLE IF NOT EXISTS` ne sait pas ajouter une colonne. |
| R2 | Pas de staging, base partagée avec la révision candidate | Élevée | Une migration jouée au démarrage modifie la base de prod avant validation. Toute migration doit donc être **additive et rétrocompatible** (l'ancienne révision doit continuer à tourner sur le nouveau schéma), sinon le rollback par trafic ne suffit plus. |
| R3 | Mémoire Cloud Run 2 Gio | Élevée pour la phase 3 | MiniLM + torch occupent déjà environ 1 Go. Ajouter `bge-m3` (~568 M paramètres) et un reranker `bge-reranker-v2-m3` dans le même conteneur dépasserait 2 Gio et rallongerait fortement le démarrage à froid. À héberger ailleurs (service d'embeddings séparé, ou sur le service GPU de la phase 2). |
| R4 | pgvector | Moyenne | Cloud SQL PostgreSQL 16 propose l'extension `vector`, mais elle n'est pas activée aujourd'hui, et l'application garde un mode SQLite (local, tests, démo) où pgvector n'existe pas. Le moteur Droit sera donc PostgreSQL-only : il faut un PostgreSQL de test en CI. |
| R5 | Couche SQL maison | Moyenne | `_translate` remplace tous les `?` par `%s` : une requête pgvector/tsvector contenant un `?` littéral ou un opérateur `%`, ou les opérateurs `<=>`, `@@` mêlés à cette traduction, sera fragile. Prévoir un accès PostgreSQL direct (psycopg, déjà présent) pour le moteur Droit. |
| R6 | Index Chroma reconstruit à chaque build | Moyenne | Identifiants stables, mais l'index HNSW est approximatif : avec 173 chunks le résultat est en pratique exact, sans garantie formelle. Le test de non-régression doit tolérer ce point ou figer un index de référence. |
| R7 | Max-instances = 1, limitation de débit en mémoire | Moyenne | Le mode comparatif (3 appels LLM, ~3× la latence) et un moteur Droit plus lourd vont occuper plus longtemps l'unique instance (concurrence 20). |
| R8 | CVE ChromaDB 1.5.9 | Moyenne | Avis PYSEC listés dans l'ancien `AUDIT.md`, sans correctif publié à l'époque. Mode embarqué, pas de serveur exposé : exposition limitée. À re-vérifier avec `pip-audit`. |
| R9 | Prompt Xeer avec emojis | Faible | La charte de la phase 5 interdit les emojis, mais le prompt Xeer (qu'on ne doit pas modifier) en produit (🔹 📌). Arbitrage nécessaire (voir questions). |
| R10 | Jeton en `localStorage`, CSP `unsafe-inline` | Moyenne | Un XSS donnerait accès au jeton. Déjà documenté dans `SECURITY.md`. Plus sensible avec des documents d'organisation privés (phase 6). |
| R11 | PDF du livre versionné (75 Mo) | Juridique | `data/raw/` et `data/pages/` sont à la fois ignorés par `.gitignore` et suivis (525 fichiers). Droits de diffusion du PDF à confirmer. |
| R12 | Secrets | Faible | Aucun secret réel trouvé dans le code lors de cette lecture. `DEMO_ADMIN_PASSWORD` est en clair (`app/config.py:93`), bloqué en production par `check_production_config`. |
| R13 | Dates `TEXT`, montants `REAL` | Faible | Filtres par `LIKE 'YYYY-MM%'`. Sans incidence directe sur les moteurs, mais à ne pas reproduire dans les nouvelles tables (utiliser `timestamptz`, `numeric`, `date`). |

## 10. Plan d'adaptation des phases 1 à 6

Convention : `backend/` dans les prompts = `app/` dans ce dépôt.

### Phase 1 — socle moteurs
- Créer `app/engines/base.py`, `app/engines/xeer_engine.py`, `app/engines/orchestrator.py`.
- `xeer_engine.py` appelle `rag.search_xeer` (retrieve) et `rag.answer_question` /
  `rag.generate_openai_answer` (answer) **sans les modifier**. Il force la collection
  `config.COLLECTION_NAME` (`xeer_chunks`) ; le test d'isolation vérifie qu'un autre nom
  lève une exception.
- Routes : nouveau routeur `app/routers/engines.py` (`GET /api/engines`) et
  `app/routers/xeer.py` (`POST /api/xeer/chat`), même schéma `AskRequest`/`AskResponse`.
  `POST /api/chat/ask` reste en place et délègue au moteur `xeer` (la PWA et l'APK ne
  changent pas). La logique quota / conversation de `app/routers/chat.py:24-111` est à
  factoriser dans un service partagé plutôt que dupliquée.
- Migration `conversations.engine TEXT NOT NULL DEFAULT 'xeer'` : additive et
  rétrocompatible (R2). Outil à trancher (question Q1).
- Fixture `tests/fixtures/xeer_regression.json` (20 questions) + test marqué
  (`@pytest.mark.rag`) exécuté hors de l'étape CI démo (question Q4).

### Phase 2 — couche LLM
- `app/llm/provider.py`. `OpenAICompatibleProvider` réutilise le SDK `openai` déjà
  présent avec `base_url` : **aucune nouvelle dépendance**.
- `CurrentProvider` encapsule l'appel de `rag.py:381`. Attention : le moteur Xeer
  appelle aujourd'hui `_openai_client` directement ; pour respecter « ne pas réécrire
  Xeer », `LLM_PROVIDER_XEER` peut rester un simple drapeau en phase 2 sans toucher
  `rag.py`.
- `deploy/vllm/` (Dockerfile, script, README), à côté de `deploy/gcp/`.
  Disponibilité des GPU L4 Cloud Run en `europe-west1` et quotas GPU du projet à vérifier
  au moment du déploiement.

### Phase 3 — moteur Droit
- Activer l'extension `vector` sur Cloud SQL (opération manuelle ou script dans
  `deploy/gcp/`, avec ton accord).
- Code : `app/ingest/law.py` (CLI `python -m app.ingest.law`), `app/rag/hybrid_search.py`,
  `app/rag/reranker.py`, `app/rag/citations.py`, `app/rag/source_validator.py`,
  `app/engines/law_engine.py`, route `app/routers/law.py`.
- Réutiliser `rag.detect_language` pour la règle « pas de somali ».
- Dépendances d'ingestion (PyMuPDF, OCRmyPDF/Tesseract) : dans `requirements-scripts.txt`
  ou un nouveau `requirements-ingest.txt`, **pas** dans l'image de production.
- Embeddings / reranker : hors du conteneur API (R3).
- Tests : PostgreSQL + pgvector requis (service `pgvector/pgvector` en CI ou base de test
  dédiée) ; les tests actuels en SQLite restent inchangés.

### Phase 4 — bibliothèque juridique
- `frontend/admin.html` fait déjà 400 à 850 lignes : prévoir une page séparée
  (`frontend/library.html`) plutôt que de l'alourdir.
- Tâches de fond : aucune file existante. Avec max-instances = 1 et CPU alloué
  seulement pendant les requêtes, une `BackgroundTask` FastAPI n'est pas fiable pour un
  OCR de plusieurs minutes. À arbitrer : Cloud Run Job déclenché par l'API, ou
  ingestion CLI conservée (question Q6).
- `app/security/injection_filter.py` : attention, `app/security.py` existe déjà (module) ;
  un paquet `app/security/` entrerait en conflit de nom. Utiliser par exemple
  `app/safety/injection_filter.py`.

### Phase 5 — interface et comparatif
- `app/engines/comparison_engine.py`, route `POST /api/comparison/chat`.
- Quota : `questions_log` compte 1 ligne par question ; décompter 3 lignes (ou ajouter une
  colonne `cost_units`) pour le mode comparatif.
- Rendu dans `frontend/app.html` ; vérifier le service worker (`CACHE_NAME` à
  incrémenter pour forcer la mise à jour du shell sur les PWA et l'APK installés).

### Phase 6 — multi-tenant
- Rien à « faire évoluer » côté organisations : il faut **créer** `organizations`,
  `organization_members`, `invitations`, puis migrer les comptes `plan='organization'`
  (`org_name`, `custom_quota`) vers ces tables sans perte.
- Rôles : passer de `user`/`admin` à 5 rôles. `admin` → `super_admin`, `user` → `member`,
  par migration réversible ; `require_admin` à remplacer par un module de permissions.
- RLS : impose PostgreSQL (le mode SQLite ne peut pas l'offrir) et un rôle de base dédié
  non propriétaire des tables (aujourd'hui `xeer_app`, à vérifier dans
  `deploy/gcp/harden-db.sh`).

## Questions bloquantes

1. **Migrations (Q1).** Aucun outil n'existe et il n'y a pas de SQLAlchemy. Deux options :
   (a) Alembic + SQLAlchemy Core, uniquement pour les migrations (nouvelle dépendance,
   standard, downgrade natif) ; (b) un petit exécuteur maison de fichiers SQL versionnés
   `up`/`down` avec une table `schema_migrations` (aucune dépendance, mais à maintenir).
   Ma recommandation : (a), parce que les phases 3 et 6 (pgvector, RLS) vont multiplier
   les migrations. Laquelle choisis-tu ?
2. **Staging (Q2).** Acceptes-tu de créer une base Cloud SQL de staging (ou au moins une
   base `xeer_staging` sur la même instance) avant la phase 1 ? Sans elle, chaque
   migration est testée directement sur la base de prod (R2).
3. **Paramètres réels Cloud Run (Q3).** Peux-tu confirmer (console ou
   `gcloud run services describe xeer-ai --region europe-west1`) : mémoire, CPU,
   min/max instances, et le modèle OpenAI réellement configuré ? Je n'ai pas accès au
   service.
4. **Test de non-régression (Q4).** Où doit-il tourner : (a) une étape Cloud Build
   supplémentaire avec l'image complète (build plus long), (b) un test manuel documenté
   à lancer avant chaque PR qui touche aux moteurs ? Les 20 questions : je les rédige à
   partir du corpus, ou tu les fournis ?
5. **Emojis du moteur Xeer (Q5).** La charte de la phase 5 exclut les emojis, mais le
   prompt Xeer en produit. Faut-il les retirer à l'affichage (frontend), ou accepter
   qu'on modifie le prompt Xeer (exception à la règle « ne pas toucher Xeer ») ?
6. **Ingestion en tâche de fond (Q6).** Pour la phase 4 : Cloud Run Job (recommandé) ou
   ingestion uniquement en CLI par un administrateur ?
7. **Hébergement des embeddings / reranker du moteur Droit (Q7).** Sur le service GPU de
   la phase 2, sur un service CPU séparé, ou via une API externe ? Cela conditionne la
   compatibilité avec un futur déploiement on-premise pour les banques.
8. **Droits sur le PDF du livre (Q8)** versionné dans un dépôt : question déjà posée dans
   l'ancien audit, toujours ouverte.
9. **Branches (Q9).** Cette session impose la branche `claude/ecstatic-wright-xqjkg9` au
   lieu de `feat/phase0-audit`. Pour les phases suivantes, veux-tu une nouvelle session
   par phase avec sa branche `feat/...` ?
