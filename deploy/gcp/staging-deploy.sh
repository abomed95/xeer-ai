#!/usr/bin/env bash
# Construit la branche courante et la déploie sur le service de STAGING.
#
#   ./deploy/gcp/staging-deploy.sh                       # dry run
#   ./deploy/gcp/staging-deploy.sh --apply               # build + déploiement
#   IMAGE_TAG=latest ./deploy/gcp/staging-deploy.sh --apply   # image existante, sans build
#
# Le service est PRIVÉ (--no-allow-unauthenticated) : paiements simulés et
# confirmation de paiement sandbox activée, il ne doit pas être public. Les
# migrations Alembic s'appliquent au démarrage sur la base de staging : c'est
# ici qu'on les éprouve avant la production.
#
# Accès : les requêtes portent un jeton d'identité Google dans l'en-tête
# X-Serverless-Authorization (vérifié par Cloud Run), ce qui laisse l'en-tête
# Authorization aux jetons de session de l'application.
# Prérequis : staging-setup.sh --apply terminé.

source "$(dirname "${BASH_SOURCE[0]}")/lib.sh" "$@"
banner
STAGING_SERVICE="${STAGING_SERVICE:-xeer-ai-staging}"
STAGING_SERVICE_ACCOUNT="${STAGING_SERVICE_ACCOUNT:-xeer-run-staging}"
STAGING_SA_EMAIL="$STAGING_SERVICE_ACCOUNT@$PROJECT_ID.iam.gserviceaccount.com"

if [[ "$STAGING_SERVICE" == "$SERVICE" ]]; then
  echo "STAGING_SERVICE ne doit pas être le service de production ($SERVICE)." >&2; exit 1
fi

if [[ -n "${IMAGE_TAG:-}" ]]; then
  IMAGE="$IMAGE_BASE:$IMAGE_TAG"
  step "1. Image existante : $IMAGE (pas de build)"
else
  SHA="$(git -C "$REPO_ROOT" rev-parse --short HEAD)"
  if [[ -n "$(git -C "$REPO_ROOT" status --porcelain)" ]]; then
    SHA="$SHA-modifie"
    note "ATTENTION : modifications non committées incluses dans l'image."
  fi
  IMAGE="$IMAGE_BASE:staging-$SHA"
  step "1. Construction de la branche courante ($SHA) sur Cloud Build (15 à 25 minutes)"
  run gcloud builds submit "$REPO_ROOT" --project="$PROJECT_ID" \
    --tag="$IMAGE" --machine-type=e2-highcpu-8 --timeout=3000s
fi

step "2. Déploiement sur $STAGING_SERVICE (privé)"
run gcloud run deploy "$STAGING_SERVICE" --project="$PROJECT_ID" --region="$REGION" \
  --image="$IMAGE" \
  --service-account="$STAGING_SA_EMAIL" \
  --no-allow-unauthenticated \
  --port=8080 --cpu=1 --memory=2Gi --cpu-boost \
  --min-instances=0 --max-instances=1 \
  --concurrency=20 --timeout=120 \
  --add-cloudsql-instances="$CONNECTION" \
  --set-env-vars="XEER_DEMO_MODE=0,XEER_PAYMENTS_MODE=sandbox,XEER_SANDBOX_CONFIRM=1,OPENAI_MODEL=$OPENAI_MODEL,XEER_ADMIN_EMAIL=$ADMIN_EMAIL,XEER_TRUSTED_PROXY_HOPS=1,XEER_DB_POOL_SIZE=3,XEER_DAILY_QUESTION_CAP=50" \
  --set-secrets="XEER_SECRET_KEY=xeer-staging-secret-key:latest,OPENAI_API_KEY=xeer-openai-api-key:latest,DATABASE_URL=xeer-staging-database-url:latest,XEER_ADMIN_PASSWORD=xeer-staging-admin-password:latest" \
  --startup-probe="httpGet.path=/api/health/ready,initialDelaySeconds=0,periodSeconds=5,timeoutSeconds=5,failureThreshold=48" \
  --liveness-probe="httpGet.path=/api/health,periodSeconds=30,timeoutSeconds=5,failureThreshold=3"

step "3. Vérification"
if (( APPLY )); then
  URL="$(gcloud run services describe "$STAGING_SERVICE" --project="$PROJECT_ID" --region="$REGION" --format='value(status.url)')"
  ID_TOKEN="$(gcloud auth print-identity-token)"
  get() { curl --fail --silent --show-error --max-time 60 -H "X-Serverless-Authorization: Bearer $ID_TOKEN" "$URL$1"; }
  note "URL : $URL"
  get /api/health/ready; echo
  HEALTH="$(get /api/health)"; echo "   $HEALTH"
  for expected in '"demo_mode":false' '"database":"postgresql"' '"payments_mode":"sandbox"'; do
    grep -q "$expected" <<<"$HEALTH" || { echo "   ATTENTION : $expected attendu dans /api/health" >&2; exit 1; }
  done
  get /api/engines; echo
  note "Staging prêt. Navigateur : gcloud run services proxy $STAGING_SERVICE --region=$REGION --port=8081"
else
  note "+ curl -H 'X-Serverless-Authorization: Bearer <jeton>' <URL>/api/health/ready, /api/health, /api/engines"
fi
