# AUDIT — Xeer AI

Phase 1, lecture seule. Branche `refonte-gcp`. Aucun fichier existant n'a été modifié.

## 1. Stack et architecture

| Couche | Technologie |
|---|---|
| API | FastAPI (Python 3.12 visé), Uvicorn, un processus |
| Données | SQLite en local, PostgreSQL si `DATABASE_URL` — SQL brut + couche de traduction maison (`app/database.py`) |
| Auth | PBKDF2-SHA256 (260 000 itérations) + jeton HMAC maison, 72 h, stocké dans `localStorage` |
| RAG | ChromaDB persistant sur disque + `sentence-transformers` (MiniLM multilingue, ~460 Mo) |
| LLM | OpenAI Chat Completions (`gpt-4o-mini` par défaut) |
| Paiements | Waafi, CAC Bank, carte (passerelle type Stripe) ; mode `sandbox` par défaut |
| Frontend | HTML/CSS/JS statique servi par FastAPI (`frontend/`), PWA avec service worker |
| Déploiement actuel | DigitalOcean App Platform (`.do/app.yaml`), Render en démo (`render.yaml`) |

Flux d'une question : `POST /api/chat/ask` → quota → embedding → Chroma (8 voisins, 5 gardés) → OpenAI → enregistrement.

## 2. Points d'entrée

- `app/main.py` : application, `GET /api/health`, fichiers statiques montés sur `/`
- `app/routers/auth.py` (5 routes), `chat.py` (5), `billing.py` (6 dont le webhook public), `admin.py` (6)
- `scripts/` : pipeline hors ligne OCR → nettoyage → traduction → index vectoriel
- `Procfile`, `.do/app.yaml`, `render.yaml`

## 3. Dépendances

`requirements.txt` ne fixe **aucune version** (`fastapi`, `openai`, `chromadb`…) : deux builds à une semaine
d'écart n'installent pas la même chose. Résultat de `pip-audit` sur les versions résolues aujourd'hui :

| Paquet | Version résolue | Avis |
|---|---|---|
| chromadb | 1.5.9 | PYSEC-2026-311, -3813, -3814, -3815 (aucun correctif publié) |
| deep-translator | 1.11.4 | PYSEC-2022-252 (script hors ligne uniquement) |

Chroma tourne ici en mode embarqué (pas de serveur exposé), ce qui limite l'exposition ; à qualifier avis
par avis en phase 4.

## 4. Tests existants

79 tests `pytest`, **tous verts** (`test_securite.py`, `test_parcours_client.py`, `test_langue.py`).
Bonne couverture de l'auth, des quotas, des signatures de webhook. Non couverts : statut du paiement dans le
webhook, concurrence sur le quota, moteur RAG réel (toujours en mode démo), couche PostgreSQL.

## 5. Problèmes

### Critique

| # | Fichier:ligne | Problème |
|---|---|---|
| C1 | `app/routers/billing.py:196-214` | Le webhook active Premium dès que la signature est valide, **sans lire le statut de l'événement ni le montant**. Un événement signé « paiement échoué » ou « paiement créé » active l'abonnement. |
| C2 | `app/routers/billing.py:196-199` | La référence est cherchée dans `payload.metadata` ; un événement Stripe la place dans `data.object.metadata`. Les paiements par carte ne seraient **jamais** confirmés en mode live (400 « Référence manquante »). |
| C3 | `app/config.py:50,140-147` + `app/deps.py:25-26` | Sans clé OpenAI, l'API bascule seule en mode démo et **n'exige plus de `XEER_SECRET_KEY`**. Avec la clé par défaut (publique), n'importe qui forge un jeton pour l'utilisateur n° 1 (l'administrateur) et lit comptes, paiements et demandes de devis. Une clé OpenAI oubliée ou mal collée suffit à ouvrir l'admin. |

### Important

| # | Fichier:ligne | Problème |
|---|---|---|
| I1 | `app/routers/billing.py:136-158` + `config.py:94` | En `sandbox` (défaut, y compris dans `.do/app.yaml:91`), `/confirm` offre Premium à tout compte : quota illimité, donc facture OpenAI ouverte. Seul un avertissement le signale. |
| I2 | `app/ratelimit.py:26-32` | L'IP vient du **premier** élément de `X-Forwarded-For`, que le client contrôle : la limitation par IP (connexion, inscription, webhook) se contourne avec un en-tête. |
| I3 | `app/routers/chat.py:19` | Seul plafond par utilisateur : 20 questions/minute, soit 28 800/jour pour un compte Premium. Aucun plafond de coût journalier ou mensuel. |
| I4 | `app/schemas.py:45-48` | `question` sans longueur maximale, `top_k` sans borne : un message de plusieurs Mo part vers l'embedding puis OpenAI. |
| I5 | `app/routers/chat.py:48-51`, `services/rag.py:350-369` | `detail=str(exc)` renvoie au client les erreurs internes, dont des consignes de déploiement (« vérifie OPENAI_API_KEY… »). |
| I6 | `app/main.py:70` | Le mot de passe administrateur généré est écrit en clair dans les logs. |
| I7 | `app/database.py:187` | Une connexion PostgreSQL ouverte par appel à `get_db()` (aucun pool). Une seule question en ouvre environ huit ; `GET /api/admin/users` en ouvre une par utilisateur listé (`services/accounts.py:85-88`, jusqu'à 500). |
| I8 | `app/routers/billing.py:91-94` | Seul `RuntimeError` est intercepté : une erreur HTTP ou un délai dépassé chez Waafi/CAC/carte remonte en 500 brute. |
| I9 | `app/routers/chat.py:25-70` | Quota vérifié puis consommé sans verrou : des requêtes simultanées dépassent le quota gratuit. |
| I10 | `app/routers/auth.py:78-86`, `security.py:44-67` | Changer de mot de passe n'invalide pas les jetons existants (72 h, aucune révocation). |
| I11 | `app/main.py:29-35` | CORS `*` ; aucun en-tête de sécurité (CSP, HSTS, `X-Frame-Options`, `nosniff`). |
| I12 | `app/services/rag.py:324-335` | La question est insérée telle quelle dans le prompt, la sortie n'est pas filtrée. Impact limité (pas d'outils, corpus public) mais la consigne système est extractible. |
| I13 | `app/services/rag.py:90` | Client OpenAI sans délai explicite (600 s par défaut) : un appel lent immobilise un fil du serveur. |
| I14 | `requirements.txt` | Aucune version fixée, aucun fichier de verrouillage. |

### Mineur

| # | Fichier:ligne | Problème |
|---|---|---|
| M1 | `app/routers/billing.py:121-133` | Un renouvellement repart de « maintenant + 30 j » : les jours restants sont perdus. |
| M2 | `app/database.py:47` | Montants en `REAL` (flottant) ; dates en `TEXT` filtrées par `LIKE '2026-11%'` (`admin.py:23`), sans index utilisable. |
| M3 | `app/database.py:122` | `sql.replace("?", "%s")` : casse toute requête contenant un `?` ou un `%` littéral. |
| M4 | `app/ratelimit.py:22` | Les clés du compteur ne sont jamais purgées : fuite mémoire lente. Compteurs par instance. |
| M5 | `app/routers/admin.py:117,152` | `limit` négatif accepté (`LIMIT -1` = tout renvoyer sous SQLite) ; `days` et `custom_quota` sans borne (`schemas.py:94-98`). |
| M6 | `app/routers/auth.py:27-38` | Inscription concurrente sur le même e-mail → erreur 500 au lieu de 409. |
| M7 | `app/services/payments/webhooks.py:58-63` | Horodatage facultatif pour Waafi/CAC : rejeu possible (sans effet aujourd'hui, l'activation étant idempotente). |
| M8 | `app/main.py:74` | `@app.on_event("startup")` déprécié. Logs par `print`, non structurés. |
| M9 | `app/main.py:94-116` | `/api/health` public expose modèle, mode de paiement, type de base. |
| M10 | `app/services/rag.py:62-90` | Chargement paresseux non protégé contre la concurrence (fil de préchauffage + première requête). |
| M11 | `app/services/rag.py:359` | Priorité `or`/`and` ambiguë dans la détection d'erreur. |
| M12 | `frontend/index.html:9,15-16` | URL DigitalOcean codée en dur (canonical, Open Graph). |
| M13 | `frontend/assets/api.js:6` | Jeton en `localStorage` : lisible par tout script injecté. L'échappement HTML est correct partout où je l'ai vérifié (`admin.html`, `app.html`). |
| M14 | `.gitignore` | `data/pages/` et `data/raw/` sont ignorés **et** suivis (524 fichiers + un PDF du livre). Vérifier les droits de diffusion du PDF. |

## 6. Secrets

Code et historique complet : **aucun secret réel trouvé** (seuls des mots de passe de test). L'historique
contient un ancien `chroma_db/chroma.sqlite3` (données, pas de secret). `DEMO_ADMIN_PASSWORD` est en clair
(`config.py:67`, `render.yaml:28`) — voulu pour la démo, bloqué en production par `check_production_config`.

## 7. Dette technique

- Couche d'accès aux données maison (traduction SQLite → PostgreSQL par expressions régulières), sans migrations.
- Logique métier dans les routeurs (`billing.py`, `admin.py`).
- Trois fichiers HTML de 400 à 850 lignes mêlant structure, style et JavaScript.
- Index vectoriel et modèle d'embeddings construits au build et stockés sur le disque de l'instance.

## 8. Plan priorisé proposé

1. **Paiements** (C1, C2, I8) : lire statut et montant par fournisseur, extraire la référence au bon endroit, tests.
2. **Mode démo** (C3, I1) : exiger `XEER_SECRET_KEY` dès qu'une base PostgreSQL ou le mode `live` est configuré ; refuser `/confirm` hors démo explicite.
3. **Coût LLM** (I3, I4, I12, I13) : bornes d'entrée, plafond journalier par utilisateur, délai OpenAI, délimitation de la question dans le prompt.
4. **Base** (I7, I9, M2) : pool de connexions, une transaction par requête, quota atomique.
5. **Durcissement** (I2, I5, I6, I10, I11) : IP fiable derrière proxy, erreurs génériques, en-têtes, révocation au changement de mot de passe.
6. Versions fixées, logs JSON, `lifespan`.

## 9. Doutes

- **Cible GCP** : le modèle d'embeddings impose ~2 Go de mémoire et un démarrage à froid lent. Cloud Run reste
  possible (image avec modèle et index embarqués, instance minimale à 1), mais c'est le poste de coût principal.
  Alternative à trancher en phase 5 : embeddings par API, ce qui ramène l'instance à 512 Mo.
- Les API réelles de Waafi et de CAC Bank : je n'ai pas leur documentation contractuelle. Le correctif C1 pour
  ces deux fournisseurs reposera sur des hypothèses que tu devras valider avec eux.
- Le PDF du livre versionné (`data/raw/`) : as-tu les droits de le publier dans un dépôt ?
