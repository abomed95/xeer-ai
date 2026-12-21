#!/usr/bin/env bash
# PREMIER déploiement de Xeer AI sur Cloud Run (les suivants passent par cloudbuild.yaml).
#
#   ./deploy/gcp/first-deploy.sh            # dry run
#   ./deploy/gcp/first-deploy.sh --apply    # construit l'image et crée le service
#
# Prérequis : setup.sh --apply terminé ; si tu reprends les données de
# DigitalOcean, lance migrate-from-digitalocean.sh AVANT ce script.

source "$(dirname "${BASH_SOURCE[0]}")/lib.sh" "$@"
banner
IMAGE="$IMAGE_BASE:initial"

step "1. Construction de l'image sur Cloud Build (15 à 25 minutes)"
note "Torch CPU, dépendances, téléchargement du modèle d'embeddings et construction de"
note "l'index vectoriel : tout est embarqué dans l'image (environ 3,3 Go)."
note "Fichiers envoyés : voir .gcloudignore (le corpus data/pages/clean est inclus)."
run gcloud builds submit "$REPO_ROOT" --project="$PROJECT_ID" \
  --tag="$IMAGE" --machine-type=e2-highcpu-8 --timeout=3000s

step "2. Création du service Cloud Run"
note "Sonde de démarrage : /api/health/ready, « prêt » seulement une fois le modèle en mémoire"
note "et la base joignable (jusqu'à 4 minutes). Sonde de vivacité : /api/health, sans dépendance."
run gcloud run deploy "$SERVICE" --project="$PROJECT_ID" --region="$REGION" \
  --image="$IMAGE" \
  --service-account="$SA_EMAIL" \
  --allow-unauthenticated \
  --port=8080 --cpu=1 --memory="${SERVICE_MEMORY:-2Gi}" --cpu-boost \
  --min-instances="$MIN_INSTANCES" --max-instances="$MAX_INSTANCES" \
  --concurrency=20 --timeout=120 \
  --add-cloudsql-instances="$CONNECTION" \
  --set-env-vars="XEER_DEMO_MODE=0,XEER_PAYMENTS_MODE=$PAYMENTS_MODE,OPENAI_MODEL=$OPENAI_MODEL,XEER_ADMIN_EMAIL=$ADMIN_EMAIL,XEER_TRUSTED_PROXY_HOPS=1,XEER_DB_POOL_SIZE=5" \
  --set-secrets="XEER_SECRET_KEY=xeer-secret-key:latest,OPENAI_API_KEY=xeer-openai-api-key:latest,DATABASE_URL=xeer-database-url:latest,XEER_ADMIN_PASSWORD=xeer-admin-password:latest" \
  --startup-probe="httpGet.path=/api/health/ready,initialDelaySeconds=0,periodSeconds=5,timeoutSeconds=5,failureThreshold=48" \
  --liveness-probe="httpGet.path=/api/health,periodSeconds=30,timeoutSeconds=5,failureThreshold=3"

step "3. Vérification"
if (( APPLY )); then
  URL="$(gcloud run services describe "$SERVICE" --project="$PROJECT_ID" --region="$REGION" --format='value(status.url)')"
  note "URL : $URL"
  curl --fail --silent --show-error --max-time 60 "$URL/api/health/ready"; echo
  HEALTH="$(curl --fail --silent --max-time 30 "$URL/api/health")"
  echo "   $HEALTH"
  for expected in '"demo_mode":false' '"rag_ready":true' '"embed_model_loaded":true' '"database":"postgresql"'; do
    grep -q "$expected" <<<"$HEALTH" || { echo "   ATTENTION : $expected attendu dans /api/health" >&2; exit 1; }
  done
  note "Tout est en place. Connecte-toi sur $URL/admin.html avec $ADMIN_EMAIL."
else
  note "+ curl <URL>/api/health/ready  et  <URL>/api/health  (demo_mode:false, rag_ready:true, database:postgresql)"
fi

step "Ensuite"
note "Déploiements suivants : gcloud builds submit --config cloudbuild.yaml --project=$PROJECT_ID"
note "Retour arrière : ./deploy/gcp/rollback.sh"
