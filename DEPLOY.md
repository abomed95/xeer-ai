# DEPLOY — Xeer AI sur Google Cloud

Rien de ce document n'a été exécuté : aucune ressource n'a été créée ni facturée. Les commandes sont à
lancer par toi. L'existant DigitalOcean (`.do/app.yaml`) et Render (`render.yaml`) reste en place et fonctionnel.

**Testé en local** : build de l'image en variante démo et son exécution (utilisateur non-root, `/api/health`,
inscription, question, en-têtes) ; suite de tests complète sur SQLite **et** sur PostgreSQL 16 avec le pool de
connexions. Le build de la variante complète est décrit dans la section « État des tests » en fin de document.

## 1. Architecture retenue

| Besoin | Choix | Pourquoi |
|---|---|---|
| API + frontend | **Cloud Run**, 1 service | Un seul processus FastAPI sert l'API et les pages statiques |
| Base de données | **Cloud SQL pour PostgreSQL 16** | Comptes, paiements, historiques : l'application parle déjà PostgreSQL |
| Index vectoriel + modèle d'embeddings | **Embarqués dans l'image** | Lecture seule, reconstruits à chaque build depuis `data/pages/clean` : aucun disque persistant à gérer |
| Secrets | **Secret Manager** | |
| Journaux | **Cloud Logging** | L'application écrit une ligne JSON par événement |

**Pourquoi Cloud Run convient malgré le modèle d'embeddings.** Le modèle (~460 Mo) est chargé en mémoire au
démarrage : il faut **2 Gio de mémoire** et le démarrage à froid dure 15 à 30 secondes. La sonde de santé
répond tout de suite (le chargement se fait en arrière-plan), mais la première question après un démarrage à
froid attend. Deux réglages possibles :

- `--min-instances=1` : plus de démarrage à froid, mais une instance de 2 Gio facturée en continu (poste de
  coût principal, voir §8) ;
- `--min-instances=0` : presque gratuit à faible trafic, première question lente après une période creuse.

**Alternative à garder en tête** : remplacer le modèle local par des embeddings d'API (OpenAI). L'instance
tomberait à 512 Mio et le démarrage à froid à 2 secondes. C'est un changement de code et de qualité de
recherche (à réévaluer sur le somali) : je ne l'ai pas fait.

**Une seule instance.** La limitation de débit est en mémoire : `--max-instances=1` garde les limites exactes.
Au-delà, elles sont multipliées par le nombre d'instances (voir `SECURITY.md`).

## 2. Variables à renseigner

```bash
export PROJECT_ID="ton-projet-gcp"
export REGION="europe-west1"
export SERVICE="xeer-ai"
export SA="xeer-run"
export REPO="xeer-ai"
export SQL_INSTANCE="xeer-pg"
export DB_NAME="xeer"
export DB_USER="xeer_app"
```

Secrets (valeurs saisies par toi, jamais versionnées) :

| Secret | Contenu |
|---|---|
| `xeer-secret-key` | `python -c "import secrets; print(secrets.token_urlsafe(48))"` |
| `xeer-openai-api-key` | Clé OpenAI |
| `xeer-database-url` | `postgresql://xeer_app:MOT_DE_PASSE@/xeer?host=/cloudsql/PROJET:REGION:xeer-pg` |
| `xeer-admin-password` | Mot de passe du compte administrateur initial (≥ 16 caractères) |
| `xeer-waafi-*`, `xeer-cacbank-*`, `xeer-card-*` | Identifiants marchands **et** secrets de signature des webhooks, seulement en mode `live` |

Définir `xeer-admin-password` évite que l'application génère un mot de passe et l'affiche dans les journaux.

## 3. Mise en place (une seule fois)

```bash
gcloud config set project "$PROJECT_ID"
gcloud services enable run.googleapis.com artifactregistry.googleapis.com cloudbuild.googleapis.com \
  secretmanager.googleapis.com sqladmin.googleapis.com

gcloud artifacts repositories create "$REPO" --repository-format=docker --location="$REGION"
gcloud iam service-accounts create "$SA" --display-name="Xeer AI — Cloud Run"

# Base de données (la plus petite instance ; sauvegardes quotidiennes activées)
gcloud sql instances create "$SQL_INSTANCE" --database-version=POSTGRES_16 \
  --region="$REGION" --tier=db-f1-micro --storage-size=10GB --storage-auto-increase \
  --backup-start-time=02:00 --availability-type=zonal
gcloud sql databases create "$DB_NAME" --instance="$SQL_INSTANCE"
echo "Mot de passe de $DB_USER :"; read -rs DB_PASS
gcloud sql users create "$DB_USER" --instance="$SQL_INSTANCE" --password="$DB_PASS"

# Secrets : valeurs lues sur l'entrée standard
CONN="$PROJECT_ID:$REGION:$SQL_INSTANCE"
printf 'postgresql://%s:%s@/%s?host=/cloudsql/%s' "$DB_USER" "$DB_PASS" "$DB_NAME" "$CONN" \
  | gcloud secrets create xeer-database-url --replication-policy=automatic --data-file=-
unset DB_PASS
for s in xeer-secret-key xeer-openai-api-key xeer-admin-password; do
  echo "Valeur de $s :"; read -rs v
  printf '%s' "$v" | gcloud secrets create "$s" --replication-policy=automatic --data-file=-
done; unset v

# Privilèges minimaux du compte de service : ses secrets + la connexion Cloud SQL, rien d'autre
for s in xeer-database-url xeer-secret-key xeer-openai-api-key xeer-admin-password; do
  gcloud secrets add-iam-policy-binding "$s" \
    --member="serviceAccount:$SA@$PROJECT_ID.iam.gserviceaccount.com" \
    --role=roles/secretmanager.secretAccessor
done
gcloud projects add-iam-policy-binding "$PROJECT_ID" \
  --member="serviceAccount:$SA@$PROJECT_ID.iam.gserviceaccount.com" --role=roles/cloudsql.client

# Cloud Build : publier l'image, déployer, agir au nom du compte de service
PROJECT_NUMBER=$(gcloud projects describe "$PROJECT_ID" --format='value(projectNumber)')
CB="serviceAccount:$PROJECT_NUMBER@cloudbuild.gserviceaccount.com"
gcloud projects add-iam-policy-binding "$PROJECT_ID" --member="$CB" --role=roles/run.admin
gcloud projects add-iam-policy-binding "$PROJECT_ID" --member="$CB" --role=roles/artifactregistry.writer
gcloud iam service-accounts add-iam-policy-binding "$SA@$PROJECT_ID.iam.gserviceaccount.com" \
  --member="$CB" --role=roles/iam.serviceAccountUser
```

> Un mot de passe de base contenant `@`, `/`, `:` ou `?` doit être encodé (URL) dans `xeer-database-url`.
> Le plus simple : n'utiliser que des lettres et des chiffres, en nombre suffisant.
>
> Selon la date de création du projet, Cloud Build utilise le compte `…@cloudbuild.gserviceaccount.com` ou le
> compte Compute par défaut : vérifie dans **Cloud Build → Paramètres** et adapte `CB`.

## 4. Migration des données depuis DigitalOcean

Le schéma est créé par l'application à son premier démarrage (`CREATE TABLE IF NOT EXISTS`). Pour reprendre les
comptes et paiements existants, importe les données **avant** le premier démarrage :

```bash
# 1. Export depuis DigitalOcean (URL dans le tableau de bord de la base)
pg_dump "$DO_DATABASE_URL" --no-owner --no-privileges --format=custom --file=xeer.dump

# 2. Import dans Cloud SQL via le proxy d'authentification
cloud-sql-proxy "$PROJECT_ID:$REGION:$SQL_INSTANCE" --port 5433 &
pg_restore --no-owner --no-privileges --dbname="postgresql://$DB_USER:MOT_DE_PASSE@127.0.0.1:5433/$DB_NAME" xeer.dump

# 3. Contrôle : mêmes nombres des deux côtés
psql "$DO_DATABASE_URL" -c "select count(*) from users" -c "select count(*) from payments"
psql "postgresql://$DB_USER:MOT_DE_PASSE@127.0.0.1:5433/$DB_NAME" -c "select count(*) from users" -c "select count(*) from payments"
```

Pendant la bascule, coupe l'ancienne application (ou mets-la en maintenance) entre l'export et le changement
de DNS, sinon les inscriptions et paiements de l'intervalle seront perdus.

**Important :** garde la **même** `XEER_SECRET_KEY` que sur DigitalOcean si tu veux que les utilisateurs
restent connectés ; sinon tous les jetons deviennent invalides (ils devront se reconnecter, rien d'autre).

## 5. Premier déploiement

```bash
gcloud builds submit --tag "$REGION-docker.pkg.dev/$PROJECT_ID/$REPO/api:initial" \
  --machine-type=e2-highcpu-8 --timeout=3000

gcloud run deploy "$SERVICE" \
  --image="$REGION-docker.pkg.dev/$PROJECT_ID/$REPO/api:initial" \
  --region="$REGION" \
  --service-account="$SA@$PROJECT_ID.iam.gserviceaccount.com" \
  --allow-unauthenticated \
  --port=8080 --cpu=1 --memory=2Gi --cpu-boost \
  --min-instances=0 --max-instances=1 --concurrency=40 --timeout=120 \
  --add-cloudsql-instances="$PROJECT_ID:$REGION:$SQL_INSTANCE" \
  --set-env-vars="XEER_DEMO_MODE=0,XEER_PAYMENTS_MODE=sandbox,OPENAI_MODEL=gpt-4o-mini,XEER_ADMIN_EMAIL=admin@xeer.ai,XEER_TRUSTED_PROXY_HOPS=1,XEER_DB_POOL_SIZE=5" \
  --set-secrets="XEER_SECRET_KEY=xeer-secret-key:latest,OPENAI_API_KEY=xeer-openai-api-key:latest,DATABASE_URL=xeer-database-url:latest,XEER_ADMIN_PASSWORD=xeer-admin-password:latest"

gcloud run services update "$SERVICE" --region="$REGION" \
  --startup-probe=httpGet.path=/api/health,initialDelaySeconds=0,periodSeconds=3,failureThreshold=20 \
  --liveness-probe=httpGet.path=/api/health,periodSeconds=30

URL=$(gcloud run services describe "$SERVICE" --region="$REGION" --format='value(status.url)')
curl "$URL/api/health"
```

Attendu : `"demo_mode": false`, `"openai_key_set": true`, `"rag_ready": true`, `"embed_model_cached": true`,
`"database": "postgresql"`, `"persistent_storage": true`. `embed_model_loaded` passe à `true` après 15 à 30 s.

Ensuite : connecte-toi à `/admin.html`, puis mets à jour l'URL canonique et Open Graph de
`frontend/index.html` (elles pointent encore sur l'adresse DigitalOcean).

### Passer les paiements en réel

Tant que `XEER_PAYMENTS_MODE=sandbox`, personne ne peut passer Premium en ligne (c'est voulu : auparavant,
n'importe qui pouvait se l'offrir). Pour encaisser :

```bash
gcloud run services update "$SERVICE" --region="$REGION" \
  --update-env-vars="XEER_PAYMENTS_MODE=live" \
  --update-secrets="WAAFI_MERCHANT_UID=xeer-waafi-merchant-uid:latest,WAAFI_API_USER_ID=xeer-waafi-api-user-id:latest,WAAFI_API_KEY=xeer-waafi-api-key:latest,WAAFI_WEBHOOK_SECRET=xeer-waafi-webhook-secret:latest"
```

URL de callback à déclarer chez chaque fournisseur : `$URL/api/billing/webhook/waafi`, `/cacbank`, `/card`.
**Avant d'ouvrir aux clients**, fais un paiement réel de bout en bout avec chacun : le format exact des
callbacks Waafi et CAC Bank est une hypothèse de ma part (voir « Points d'attention »).

## 6. Déploiements suivants

```bash
gcloud builds submit --config cloudbuild.yaml
```

Tests → image → Artifact Registry → révision sans trafic → contrôle de `/api/health` (base PostgreSQL et mode
complet exigés) → bascule. En cas d'échec, l'ancienne révision continue de servir.

## 7. Retour arrière

```bash
gcloud run revisions list --service="$SERVICE" --region="$REGION"
gcloud run services update-traffic "$SERVICE" --region="$REGION" --to-revisions=NOM-DE-LA-REVISION=100
```

**Base de données.** Aucune migration destructive dans cette refonte : l'ancienne version du code fonctionne
sur la même base. En dernier recours, restauration d'une sauvegarde Cloud SQL :

```bash
gcloud sql backups list --instance="$SQL_INSTANCE"
gcloud sql backups restore ID_DE_SAUVEGARDE --restore-instance="$SQL_INSTANCE"
```

Une restauration écrase les données postérieures à la sauvegarde (inscriptions et paiements compris).

## 8. Estimation de coût mensuel

Ordres de grandeur pour `europe-west1`, à **vérifier avec le simulateur Google Cloud** : je n'ai pas interrogé
la grille tarifaire en vigueur.

| Poste | Hypothèse | Estimation |
|---|---|---|
| Cloud Run, `min-instances=0` | 1 vCPU, 2 Gio, quelques milliers de questions/mois | 0 à 5 $ |
| Cloud Run, `min-instances=1` | même instance toujours allumée (facturation à la requête) | 10 à 20 $ ; 45 à 60 $ si le CPU est alloué en permanence |
| Cloud SQL `db-f1-micro` | 10 Go SSD, sauvegardes | 10 à 12 $ |
| Artifact Registry | image d'environ 2 Go, quelques versions | 1 $ |
| Secret Manager, Cloud Build, Logging | usage courant | < 1 $ |
| **Total Google Cloud** | | **≈ 12 à 20 $** sans instance minimale, **≈ 25 à 75 $** avec |
| OpenAI (`gpt-4o-mini`) | ~3 000 jetons par question | de l'ordre de 0,001 $ par question |

Plafond théorique du poste OpenAI : `XEER_DAILY_QUESTION_CAP` (200) × nombre d'utilisateurs actifs × coût par
question. Avec `gpt-4o`, compte environ quinze fois plus.

À comparer avec l'existant : DigitalOcean ≈ 25 $ (instance 2 Go) + 7 $ (base de développement).

## 9. Points d'attention

- **Callbacks Waafi et CAC Bank.** Je n'ai pas leur documentation contractuelle. Le code accepte les formes
  usuelles (statut `approved`/`success`/`completed`, code WaafiPay `2001`, montant, référence) et **ignore** ce
  qu'il ne reconnaît pas — donc un format différent n'activerait aucun abonnement, sans rien offrir. À valider.
- **Signature Waafi/CAC.** Le schéma HMAC implémenté (en-têtes `x-waafi-signature`, `x-cac-signature`) est
  celui du dépôt d'origine ; vérifie qu'il correspond à ce que ces fournisseurs envoient réellement.
- **Connexions à la base.** `db-f1-micro` accepte environ 25 connexions. `XEER_DB_POOL_SIZE` × nombre
  d'instances doit rester en dessous.
- **Démo.** L'image de démonstration (`--build-arg FLAVOR=demo`) n'embarque pas le pilote PostgreSQL : elle
  ne fonctionne que sur SQLite, comme le déploiement Render actuel.
- **Domaine personnalisé.** À ajouter par `gcloud beta run domain-mappings create` ou un équilibreur de
  charge ; dans ce second cas, passe `XEER_TRUSTED_PROXY_HOPS=2`.

## 10. État des tests

Vérifié en local, sur l'image **complète** construite à partir de ce `Dockerfile` (seule différence : l'autorité
de certification du proxy de mon bac à sable, injectée dans une copie temporaire du fichier) :

- build réussi : torch CPU, dépendances figées, téléchargement du modèle, construction de l'index vectoriel ;
- exécution en utilisateur non privilégié (uid 10001) contre PostgreSQL 16 ;
- `/api/health` : `rag_ready`, `embed_model_cached` et `embed_model_loaded` à `true`, `database: postgresql` ;
- le modèle se charge **sans accès réseau** (`HF_HUB_OFFLINE=1`), en 7 secondes environ ;
- la recherche sémantique renvoie des passages du corpus ;
- mémoire utilisée au repos : environ 700 Mio (d'où la recommandation de 2 Gio) ;
- taille de l'image : **3,3 Go**. C'est beaucoup ; torch en est la cause principale.

Non vérifié : la génération par OpenAI (pas de clé). Avec une clé factice, `/api/chat/ask` renvoie bien un 503
générique, sans détail technique, et la question n'est pas décomptée.
