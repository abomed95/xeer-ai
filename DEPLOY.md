# DEPLOY — Xeer AI sur Google Cloud

Rien n'a été exécuté sur Google Cloud : aucune ressource n'a été créée ni facturée. Le déploiement se fait par
quatre scripts, dans `deploy/gcp/`, que **tu** lances. Par défaut ils n'exécutent rien : ils **affichent** les
commandes (dry run). Ils n'agissent qu'avec `--apply`.

L'existant DigitalOcean (`.do/app.yaml`) et Render (`render.yaml`) reste en place jusqu'à la bascule.

## 1. Architecture retenue

| Besoin | Choix | Pourquoi |
|---|---|---|
| API + interface | **Cloud Run**, 1 service | Un seul processus FastAPI sert l'API et les pages |
| Base de données | **Cloud SQL pour PostgreSQL 16**, édition Enterprise | Comptes, paiements, historiques ; l'application parle déjà PostgreSQL |
| Index vectoriel + modèle d'embeddings | **Embarqués dans l'image** | Lecture seule, reconstruits à chaque build depuis `data/pages/clean` : pas de disque à gérer, pas d'appel à HuggingFace en production |
| Secrets | **Secret Manager** | Clé de signature, clé OpenAI, URL de la base, mot de passe administrateur |
| Journaux | **Cloud Logging** | Une ligne JSON par événement, lue sans configuration |

**Démarrage.** Le modèle (~460 Mo) se charge au démarrage d'une instance (environ 7 secondes mesurées en local,
davantage sur Cloud Run). La **sonde de démarrage** interroge `/api/health/ready`, qui ne répond « prêt »
qu'une fois le modèle en mémoire et la base joignable. Cloud Run n'envoie donc aucun client à une instance qui
n'est pas prête, et lui garde le processeur le temps de charger. La **sonde de vivacité** interroge
`/api/health`, sans dépendance : une panne de base ne fait pas redémarrer les instances en boucle.

**Une seule instance** (`MAX_INSTANCES=1`) tant que la limitation de débit est tenue en mémoire : au-delà, les
limites sont multipliées par le nombre d'instances (voir `SECURITY.md`).

## 2. Ce qu'il te faut

- Un projet Google Cloud **avec la facturation activée**, et le rôle Propriétaire (ou Éditeur + administrateur
  IAM) sur ce projet.
- **Cloud Shell** (recommandé : `gcloud`, `psql`, `pg_dump` et `cloud-sql-proxy` y sont déjà installés), ou un
  poste avec ces outils et `gcloud auth login`.
- Ta clé OpenAI. Si tu reprends les données de DigitalOcean : l'URL de la base de production
  (tableau de bord DigitalOcean → Databases → Connection details).

```bash
git clone https://github.com/abomed95/xeer-ai.git && cd xeer-ai
cp deploy/gcp/config.env.example deploy/gcp/config.env
nano deploy/gcp/config.env          # au minimum : PROJECT_ID
gcloud config set project "$(grep ^PROJECT_ID deploy/gcp/config.env | cut -d'"' -f2)"
```

`config.env` ne contient **aucun secret** et n'est pas suivi par git.

## 3. Mise en place (une seule fois) — `setup.sh`

```bash
./deploy/gcp/setup.sh            # lis les commandes affichées
./deploy/gcp/setup.sh --apply    # exécute (5 à 15 minutes, surtout Cloud SQL)
```

Le script est **idempotent** : relancé, il saute ce qui existe. Il crée :

1. les API nécessaires ;
2. le dépôt d'images Artifact Registry ;
3. le compte de service `xeer-run`, **sans aucun rôle de projet** ;
4. l'instance Cloud SQL (`db-f1-micro`, sauvegarde quotidienne à 2 h, protection contre la suppression), la base
   et son utilisateur. Le **mot de passe de la base est généré** et rangé directement dans le secret
   `xeer-database-url` : personne n'a besoin de le connaître ;
5. les secrets : `xeer-secret-key` (générée), `xeer-openai-api-key` et `xeer-admin-password` (saisis au clavier,
   rien ne s'affiche) ;
6. les droits minimaux :
   - l'application ne lit **que** ses quatre secrets et peut seulement se connecter à Cloud SQL ;
   - Cloud Build reçoit `run.developer` (déployer, basculer le trafic) et non `run.admin` : il ne peut pas
     changer qui a accès au service.

> Le mot de passe de la base passe une fois en argument de `gcloud sql users create` : il est visible un court
> instant dans la liste des processus de la machine. Sans conséquence dans Cloud Shell, qui t'est réservé.

**Garder les utilisateurs connectés lors de la bascule** : remplace la clé générée par celle de DigitalOcean
(`XEER_SECRET_KEY`), sinon chacun devra simplement se reconnecter :

```bash
# Saisie masquée, puis envoi SANS retour à la ligne final (il changerait la clé).
read -rsp "Clé XEER_SECRET_KEY de DigitalOcean : " CLE; echo
printf '%s' "$CLE" | gcloud secrets versions add xeer-secret-key --data-file=-; unset CLE
```

## 4. Reprise des données de DigitalOcean (facultatif) — `migrate-from-digitalocean.sh`

À lancer **après** `setup.sh` et **avant** le premier déploiement.

```bash
./deploy/gcp/migrate-from-digitalocean.sh            # décrit les étapes
./deploy/gcp/migrate-from-digitalocean.sh --apply    # l'URL DigitalOcean est demandée au clavier
```

Le script :
1. ouvre un tunnel vers Cloud SQL (`cloud-sql-proxy`) ;
2. **refuse d'écrire** si la base Cloud SQL contient déjà des comptes ;
3. copie la base avec `pg_dump` / `pg_restore` ;
4. **compare le nombre de lignes** des six tables (comptes, paiements, conversations, messages, questions, devis) ;
5. supprime la copie temporaire, qui contient des données personnelles, et ferme le tunnel, même en cas d'erreur.

**Pendant la bascule**, coupe les écritures côté DigitalOcean (mise en maintenance) entre la copie et le
changement d'adresse : sinon les inscriptions et paiements de l'intervalle restent sur l'ancienne base.

## 5. Premier déploiement — `first-deploy.sh`

```bash
./deploy/gcp/first-deploy.sh            # lis les commandes
./deploy/gcp/first-deploy.sh --apply    # 20 à 30 minutes au total
```

1. **Construction de l'image sur Cloud Build** (machine `e2-highcpu-8`, 15 à 25 minutes) : torch CPU,
   dépendances figées, téléchargement du modèle, construction de l'index vectoriel. Image d'environ 3,3 Go.
2. **Création du service Cloud Run** : 1 vCPU, 2 Gio, base reliée par socket, secrets montés depuis Secret
   Manager, sondes de démarrage et de vivacité.
3. **Vérification** : `/api/health/ready` doit répondre « prêt », et `/api/health` doit indiquer
   `demo_mode: false`, `rag_ready: true`, `embed_model_loaded: true`, `database: "postgresql"`.

Ensuite :
- connecte-toi sur `<URL>/admin.html` avec `admin@xeer.ai` et le mot de passe saisi à l'étape 3 ;
- mets à jour l'URL canonique et Open Graph de `frontend/index.html`, qui pointent encore sur DigitalOcean ;
- domaine personnalisé : `gcloud beta run domain-mappings create --service=xeer-ai --domain=…`, ou un
  équilibreur de charge (dans ce cas passe `XEER_TRUSTED_PROXY_HOPS=2`).

### Passer les paiements en réel

Tant que `PAYMENTS_MODE=sandbox`, personne ne peut passer Premium en ligne : c'est voulu, la confirmation d'un
paiement simulé n'active plus rien hors démonstration. Pour encaisser, crée les secrets du fournisseur, donne
au compte `xeer-run` le droit de les lire, puis :

```bash
gcloud run services update xeer-ai --region=europe-west1 \
  --update-env-vars=XEER_PAYMENTS_MODE=live \
  --update-secrets=WAAFI_MERCHANT_UID=xeer-waafi-merchant-uid:latest,WAAFI_API_USER_ID=xeer-waafi-api-user-id:latest,WAAFI_API_KEY=xeer-waafi-api-key:latest,WAAFI_WEBHOOK_SECRET=xeer-waafi-webhook-secret:latest
```

Adresses de rappel à déclarer chez chaque fournisseur : `<URL>/api/billing/webhook/waafi`, `/cacbank`,
`/card`. **Avant d'ouvrir aux clients**, fais un paiement réel de bout en bout avec chacun (voir §9).

## 6. Déploiements suivants — `cloudbuild.yaml`

```bash
gcloud builds submit --config cloudbuild.yaml
```

Tests → image → Artifact Registry → révision **sans trafic** → contrôle de `/api/health/ready` et de
`/api/health` (base PostgreSQL et mode complet exigés) → bascule. Si une étape échoue, l'ancienne révision
continue de servir. Si tu as changé les noms dans `config.env`, passe-les aussi :
`--substitutions=_REGION=…,_REPOSITORY=…,_SERVICE=…,_SERVICE_ACCOUNT=…`.

Le fichier `.gcloudignore` fixe ce qui part au build. **Ne le supprime pas** : sans lui, `gcloud` appliquerait le
`.gitignore`, qui exclut le corpus `data/pages/`, et le build échouerait.

## 7. Retour arrière — `rollback.sh`

```bash
./deploy/gcp/rollback.sh                              # liste les révisions
./deploy/gcp/rollback.sh xeer-ai-00012-abc --apply    # tout le trafic sur cette révision, en quelques secondes
```

**Base de données.** Les migrations sont additives et rétrocompatibles (voir §13) : une révision précédente
fonctionne sur le schéma migré, la bascule de trafic suffit. En dernier recours, restauration d'une sauvegarde (elle **écrase** les données postérieures) :

```bash
gcloud sql backups list --instance=xeer-pg
gcloud sql backups restore ID_DE_SAUVEGARDE --restore-instance=xeer-pg
```

**Revenir à DigitalOcean** : tant que l'application DigitalOcean n'est pas supprimée, il suffit de faire pointer
de nouveau le domaine vers elle. Les données écrites entre-temps dans Cloud SQL ne la rejoignent pas.

## 8. Estimation de coût mensuel

Ordres de grandeur pour `europe-west1`, à **vérifier avec le simulateur Google Cloud** : je n'ai pas interrogé
la grille tarifaire en vigueur.

| Poste | Hypothèse | Estimation |
|---|---|---|
| Cloud Run, `MIN_INSTANCES=0` | 1 vCPU, 2 Gio, quelques milliers de questions par mois | 0 à 5 $ |
| Cloud Run, `MIN_INSTANCES=1` | une instance toujours prête | 10 à 20 $ |
| Cloud SQL `db-f1-micro` | 10 Go SSD, sauvegardes | 10 à 12 $ |
| Artifact Registry | 3,3 Go par image ; supprime les anciennes versions | 0,5 à 3 $ |
| Cloud Build | chaque build prend 15 à 25 minutes sur `e2-highcpu-8` | quelques centimes par build |
| Secret Manager, Logging | usage courant | < 1 $ |
| **Total Google Cloud** | | **≈ 12 à 20 $** sans instance minimale, **≈ 25 à 35 $** avec |
| OpenAI (`gpt-4o-mini`) | ~3 000 jetons par question | de l'ordre de 0,001 $ par question |

Plafond du poste OpenAI : `XEER_DAILY_QUESTION_CAP` (200 par jour) × utilisateurs actifs × coût par question.
Avec `gpt-4o`, compte environ quinze fois plus. À comparer avec DigitalOcean : ≈ 25 $ (instance 2 Go) + 7 $ (base).

## 9. Points d'attention

- **Callbacks Waafi et CAC Bank** : leur format est une hypothèse (pas de documentation contractuelle). Un format
  différent n'active **rien** (sûr, mais le paiement reste « en attente ») : à valider par un paiement réel.
- **Connexions à la base** : `db-f1-micro` accepte environ 25 connexions ; `XEER_DB_POOL_SIZE` (5) × instances
  doit rester en dessous.
- **`db-f1-micro`** n'a ni engagement de disponibilité ni haute disponibilité : pour une activité commerciale
  sérieuse, passe à `db-custom-1-3840` (≈ 50 $) dans `config.env` avant `setup.sh`.
- **Démarrage à froid** avec `MIN_INSTANCES=0` : la première question après une période creuse attend le
  chargement du modèle (15 à 30 secondes estimées sur Cloud Run).
- **Image de démonstration** (`--build-arg FLAVOR=demo`) : sans pilote PostgreSQL, elle ne fonctionne que sur
  SQLite, comme le déploiement Render.

## 10. Ce qui a été vérifié

- **Fichiers envoyés au build** : `gcloud meta list-files-for-upload` (commande locale) liste 193 fichiers
  (1 Mo), dont les **131 pages du corpus**, qui manquaient sans `.gcloudignore`.
- **Options `gcloud`** : chacune existe dans `gcloud` 570, vérifiée dans l'aide locale.
- **Scripts** : syntaxe vérifiée, dry run relu. `migrate-from-digitalocean.sh` a été exécuté pour de vrai
  entre deux bases PostgreSQL 16 locales (doublures pour `gcloud` et `cloud-sql-proxy`). Résultat : copie
  conforme, second passage refusé, copie temporaire supprimée, et l'application retrouve clients,
  conversations et administrateur sur la base migrée.
- **Sonde de disponibilité** : 4 tests (démo, modèle en cours de chargement, index absent ou échec, base
  injoignable) ; suite complète : 116 tests.
- **Image complète** : construite et exécutée en local contre PostgreSQL 16, en mode réel (`XEER_DEMO_MODE=0`).
  `/api/health/ready` répond `503 {"database":"ok","rag":"chargement"}` au démarrage, puis `200` après
  **environ 5 s** (modèle d'embeddings et index chargés depuis l'image, sans téléchargement). `/api/health`
  confirme `database: postgresql`, `demo_mode: false`, `rag_ready: true` ; le processus tourne sous l'uid 10001
  (non root). Sur Cloud Run, avec un processeur moins rapide, compte 10 à 30 s : la sonde de démarrage en
  tolère 240.

Non vérifié : `setup.sh` et `first-deploy.sh` en mode `--apply` (aucun projet Google Cloud dans cette session),
et la génération par OpenAI (pas de clé).

## 11. Instance Cloud SQL partagée avec d'autres applications — `harden-db.sh`

Xeer peut utiliser une instance existante (par exemple celle d'une autre application du même projet) : il suffit
de mettre son nom dans `SQL_INSTANCE` et sa région dans `REGION`. `setup.sh` ne recrée pas l'instance ; il y
ajoute la base `xeer` et l'utilisateur `xeer_app`.

**Problème.** Tout utilisateur créé par `gcloud sql users create` est membre de `cloudsqlsuperuser`, comme ceux
des autres applications. Chacun peut alors se connecter aux bases des autres et **supprimer leur schéma
`public`** (le propriétaire d'une base créée par `gcloud` est `cloudsqlsuperuser`). Une faille dans une
application met donc les autres en danger.

**Correction**, une fois, après `first-deploy.sh` :

```bash
./deploy/gcp/harden-db.sh            # décrit les étapes
./deploy/gcp/harden-db.sh --apply
```

1. crée `xeer_rt`, rôle ordinaire : ni `cloudsqlsuperuser`, ni création de rôle ou de base, 15 connexions au plus ;
2. lui transfère la base `xeer`, son schéma et ses tables, et retire l'accès à cette base à tous les autres ;
3. met `xeer_rt` dans le secret `xeer-database-url` et crée une révision Cloud Run (sans coupure :
   `xeer_app` garde l'accès jusqu'à ce que la nouvelle révision soit prête) ;
4. donne à `xeer_app` un mot de passe aléatoire conservé nulle part, et désactive les anciennes versions du secret.

Les autres bases de l'instance ne sont **pas** modifiées. Relançable sans risque.

**Ce qui reste partagé** : les sauvegardes (une restauration remet toutes les applications en arrière), le
processeur, la mémoire et le nombre total de connexions de l'instance.

**Augmenter `MAX_INSTANCES`** : relève d'abord la limite de `xeer_rt` (5 connexions par instance, plus la marge
d'un changement de révision). `xeer_rt` ne peut pas la changer lui-même : connecte-toi en `postgres`
(`gcloud sql connect <instance> --user=postgres --database=postgres`) et exécute
`ALTER ROLE xeer_rt CONNECTION LIMIT 25;`.

**Vérifié** sur PostgreSQL 16 local reproduisant les rôles de Cloud SQL (`cloudsqlsuperuser`, base possédée par
lui), avec des doublures de `gcloud` et `cloud-sql-proxy` : après le script, un utilisateur d'une autre
application ne peut plus se connecter à `xeer` ; `xeer_rt` ne peut ni lire une table de l'autre application, ni
supprimer son schéma, ni créer de rôle ; l'ancien mot de passe de `xeer_app` est refusé ; l'application démarre,
crée ses tables, inscrit et connecte. **Non vérifié sur Cloud SQL réel.**

## 12. Mot de passe administrateur

Le compte administrateur est créé **une seule fois**, au premier démarrage, avec la valeur du secret
`xeer-admin-password`. Modifier le secret ensuite ne change **pas** le mot de passe : change-le depuis
l'application (`/app.html` → profil → mot de passe).

« Email ou mot de passe incorrect » alors que tu es sûr du mot de passe : la saisie de `setup.sh` étant
invisible, une faute de frappe est probable (`setup.sh` demande désormais une confirmation). Compare sans rien
afficher :

```bash
read -rsp "Mot de passe essayé : " P; echo
[ "$P" = "$(gcloud secrets versions access latest --secret=xeer-admin-password)" ] && echo IDENTIQUE || echo DIFFÉRENT; unset P
```

`DIFFÉRENT` : affiche la valeur réellement enregistrée, connecte-toi avec, puis change-la dans l'application :

```bash
gcloud secrets versions access latest --secret=xeer-admin-password; echo
```

## 13. Migrations de schéma — Alembic

Le schéma est versionné dans `app/migrations/versions/` (Alembic). SQLAlchemy ne sert qu'à Alembic : le code
métier garde son SQL brut. Au démarrage, l'application applique les migrations en attente
(`database.init_db`), sous verrou consultatif PostgreSQL et avec `lock_timeout = 10s` : une migration qui ne
peut pas prendre son verrou fait échouer le démarrage de la révision candidate, et le trafic reste sur
l'ancienne.

**Première fois sur la base existante.** La révision `0001_baseline` reprend à l'identique l'ancien
`CREATE TABLE IF NOT EXISTS` : elle ne recrée rien et ne touche à aucune donnée, elle marque seulement la
version. `0002_conversations_engine` ajoute `conversations.engine` (défaut `'xeer'`, instantané sur
PostgreSQL 16). `0003_law_corpus` crée les quatre tables du corpus `djibouti_law` (moteur Droit) et
**exige l'extension `vector`** : lancer `./deploy/gcp/enable-pgvector.sh --apply` (staging), puis
`--apply --target=prod`, AVANT de déployer cette version. Sans l'extension, la révision candidate échoue au
démarrage avec un message explicite et le trafic reste sur l'ancienne (voir `docs/LAW_ENGINE.md`).

**Règles pour toute nouvelle migration**, parce que la révision candidate migre la base AVANT la bascule :

1. additive et rétrocompatible : l'ancienne révision doit continuer à tourner sur le nouveau schéma ;
   une suppression ou un renommage se fait en deux déploiements (le code cesse d'utiliser, puis on supprime) ;
2. `downgrade()` écrit et testé (`tests/test_migrations.py`), sauf la référence `0001`, qui ne supprime
   jamais les tables de production ;
3. éprouvée sur le staging (§14) avant la production.

Commandes, depuis la racine du dépôt (la base visée est `DATABASE_URL`, sinon le SQLite local) :

```bash
alembic current                 # révision appliquée
alembic upgrade head            # appliquer
alembic downgrade -1            # annuler la dernière
alembic upgrade head --sql      # afficher le SQL sans l'exécuter
```

Sur Cloud SQL depuis Cloud Shell : `cloud-sql-proxy <connexion> --port 6543 &`, puis
`DATABASE_URL=postgresql://xeer_rt:…@127.0.0.1:6543/xeer alembic current`. Pour appliquer les migrations à la
main plutôt qu'au démarrage : `XEER_AUTO_MIGRATE=0` sur le service.

**Retour arrière d'une migration.** 1) bascule de trafic vers l'ancienne révision (`rollback.sh`), qui
fonctionne sur le nouveau schéma ; 2) seulement si nécessaire, `alembic downgrade <révision>` sur la base.
Avant toute migration destructive en production : sauvegarde à la demande
(`gcloud sql backups create --instance=xeer-pg`).

## 14. Staging — `staging-setup.sh`, `staging-deploy.sh`

Un service Cloud Run **privé** (`xeer-ai-staging`) et une base séparée (`xeer_staging`) sur la même instance
Cloud SQL : aucune instance de plus à payer, mais une isolation réelle.

| | Production | Staging |
|---|---|---|
| Base | `xeer` (rôle `xeer_rt`) | `xeer_staging` (rôle ordinaire `xeer_staging_rt`, sans accès à `xeer`) |
| Compte de service | `xeer-run` | `xeer-run-staging` (ne lit aucun secret de production) |
| Secrets | `xeer-*` | `xeer-staging-*`, sauf la clé OpenAI, partagée |
| Accès | public | privé (IAM Cloud Run) |
| Paiements | selon `config.env` | `sandbox`, confirmation simulée autorisée |
| Plafond | 200 questions/jour/compte | 50 |

```bash
./deploy/gcp/staging-setup.sh --apply      # une fois
./deploy/gcp/staging-deploy.sh --apply     # construit la branche courante et la déploie
IMAGE_TAG=latest ./deploy/gcp/staging-deploy.sh --apply   # redéploie une image existante
```

`staging-setup.sh` vérifie que le rôle de staging ne peut pas se connecter à la base de production ; si
c'est possible (base de production pas encore fermée au public), il le signale : lance alors `harden-db.sh`.

Accès au staging : les requêtes portent un jeton d'identité Google dans `X-Serverless-Authorization`, ce qui
laisse l'en-tête `Authorization` aux jetons de session de l'application :

```bash
URL=$(gcloud run services describe xeer-ai-staging --region=europe-west1 --format='value(status.url)')
curl -H "X-Serverless-Authorization: Bearer $(gcloud auth print-identity-token)" "$URL/api/engines"
```

Navigateur : `gcloud run services proxy xeer-ai-staging --region=europe-west1 --port=8081`, puis
http://localhost:8081. Compte administrateur du staging : `XEER_ADMIN_EMAIL`, mot de passe dans
`gcloud secrets versions access latest --secret=xeer-staging-admin-password`.

**Coût.** Base : rien de plus (même instance, quelques Mo). Service : instances à 0 hors utilisation ;
démarrage à froid de 15 à 30 s. Les questions posées au staging sont facturées sur le compte OpenAI.

### Bibliothèque juridique sur le staging (phase 4)

```bash
./deploy/gcp/law-ingest-job.sh --apply     # Cloud Run Job d'import (même image que le staging)
# config.env : STAGING_LAW_LIBRARY_ENABLED="1"
./deploy/gcp/staging-deploy.sh --apply     # LAW_LIBRARY_ENABLED=1, runner cloud_run_job
```

La migration 0004 (tables `legal_files`, `legal_ingestion_jobs`, `legal_amendments`, colonnes nouvelles)
est additive : l'ancienne révision fonctionne sur le nouveau schéma. Elle exige, comme 0003, l'extension
`vector`. Écran : `/library.html` via `gcloud run services proxy`. Le job ne coûte rien entre deux
imports (`--tasks=1`, 2 vCPU / 4 Gio pendant l'import). En production, la bibliothèque reste désactivée
(`LAW_LIBRARY_ENABLED` absent = 0) : aucun changement de mémoire ni de coût.


## 15. PDF source du Xeer (visionneuse) — `xeer-source-pdf.sh`

`data/raw` n'est pas dans l'image. Le PDF du Xeer est monté depuis un bucket privé, en lecture seule,
pour que la visionneuse affiche l'image de la page citée (sinon : page texte du corpus).

```bash
./deploy/gcp/xeer-source-pdf.sh --apply                 # bucket, copie, droits (staging)
# config.env : STAGING_XEER_SOURCE_PDF="1"
./deploy/gcp/staging-deploy.sh --apply                  # montage /mnt/xeer-sources + XEER_SOURCE_PDF
./deploy/gcp/xeer-source-pdf.sh --production --apply    # révision SANS trafic, tag « pdf »
gcloud run services update-traffic xeer-ai --region=europe-west1 --to-tags=pdf=100
```

Le montage impose l'environnement d'exécution **gen2** (volumes Cloud Storage). Retour arrière :
`rollback.sh`, puis `--remove-volume-mount`, `--remove-volume`, `--remove-env-vars=XEER_SOURCE_PDF`.

## 16. Documents privés d'organisation — `org-docs-key.sh`

Clé maîtresse AES des documents privés (phase 6), créée **une seule fois** dans Secret Manager :

```bash
./deploy/gcp/org-docs-key.sh --apply                  # staging, puis STAGING_ORG_DOCUMENTS="1"
./deploy/gcp/org-docs-key.sh --production --apply     # révision SANS trafic, tag « orgdocs »
```

Perdre ou remplacer ce secret rend illisibles les documents déjà importés : ne jamais le supprimer.
Au démarrage, un avertissement signale un rôle PostgreSQL SUPERUSER ou BYPASSRLS (RLS contournée).
Détails, limites et rollback : `docs/MULTITENANT.md`.

## 17. Mise en production des phases 0 à 12 — `docs/RELEASE_PLAN.md`

Ordre de fusion des PR, prérequis (pgvector avant la phase 3, `harden-db.sh` avant la phase 6),
procédure par palier, activation fonction par fonction et rollback à quatre niveaux. Après chaque
déploiement, sur le staging puis en production :

```bash
python -m app.ops.smoke --url "$URL" --expect law=off,regulatory_watch=off
# staging privé : ajouter --header "X-Serverless-Authorization: Bearer $(gcloud auth print-identity-token)"
```

Lecture seule : aucune écriture en base, aucun appel LLM, aucun quota consommé. Code de sortie 1
en cas d'échec.
