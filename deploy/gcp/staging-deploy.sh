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

# Moteur Droit (option A : embeddings bge-m3 calculés dans l'API, d'où 4Gi).
# Tout est passé ici : --set-env-vars REMPLACE les variables existantes, une
# configuration ajoutée à la main par `services update` serait perdue au
# déploiement suivant.
LAW_ENV=""
LAW_SECRETS=""
if [[ "${STAGING_LAW_ENGINE_ENABLED:-0}" == "1" ]]; then
  if (( APPLY )); then
    LLM_URL="$(gcloud run services describe "${LLM_SERVICE:-xeer-llm}" --project="$PROJECT_ID" \
      --region="$REGION" --format='value(status.url)')"
    [[ -n "$LLM_URL" ]] || { echo "   Service ${LLM_SERVICE:-xeer-llm} introuvable : lancer deploy/vllm/deploy.sh" >&2; exit 1; }
  else
    LLM_URL="https://<url-de-${LLM_SERVICE:-xeer-llm}>"
  fi
  LAW_ENV=",LAW_ENGINE_ENABLED=1,LAW_EMBEDDING_BACKEND=local,LAW_EMBEDDING_MODEL=BAAI/bge-m3"
  LAW_ENV+=",LLM_PROVIDER_LAW=vllm,VLLM_BASE_URL=$LLM_URL/v1,VLLM_AUTH=google_id_token"
  LAW_ENV+=",VLLM_MODEL=${LLM_MODEL_ID:-Qwen/Qwen3-8B-FP8},LLM_FALLBACK_LAW="
  LAW_SECRETS=",VLLM_API_KEY=xeer-llm-api-key:latest"
  note "Moteur Droit activé sur le staging (LLM : $LLM_URL, secours OpenAI coupé pour l'évaluation)"
fi

# Documents privés d'organisation (phase 6) : clé de chiffrement depuis Secret
# Manager (créée par org-docs-key.sh, jamais régénérée ici).
if [[ "${STAGING_ORG_DOCUMENTS:-0}" == "1" ]]; then
  LAW_SECRETS+=",ORG_DOCS_ENCRYPTION_KEY=xeer-staging-org-docs-key:latest"
  note "Documents privés d'organisation activés sur le staging"
fi

# Bibliothèque juridique (phase 4) : imports exécutés par le Cloud Run Job
# (law-ingest-job.sh), corrections et métadonnées réindexées dans l'API (bge-m3).
if [[ "${STAGING_LAW_LIBRARY_ENABLED:-0}" == "1" ]]; then
  LAW_ENV+=",LAW_LIBRARY_ENABLED=1,LAW_INGEST_RUNNER=cloud_run_job"
  LAW_ENV+=",LAW_INGEST_JOB=${STAGING_LAW_INGEST_JOB:-xeer-law-ingest-staging}"
  LAW_ENV+=",GCP_PROJECT_ID=$PROJECT_ID,GCP_REGION=$REGION,LAW_STORAGE_BACKEND=database"
  note "Bibliothèque juridique activée sur le staging (job ${STAGING_LAW_INGEST_JOB:-xeer-law-ingest-staging})"
fi

# Veille réglementaire (phase 10) : articles suivis et alertes (migration 0010).
if [[ "${STAGING_REGULATORY_WATCH:-0}" == "1" ]]; then
  LAW_ENV+=",REGULATORY_WATCH_ENABLED=1"
  note "Veille réglementaire activée sur le staging"
fi

# Suivi des appels LLM (phase 16) : une ligne par appel, sans texte (migration 0012).
if [[ "${STAGING_LLM_USAGE:-0}" == "1" ]]; then
  LAW_ENV+=",LLM_USAGE_ENABLED=1"
  note "Suivi des appels LLM activé sur le staging"
fi

# Notifications par email (phase 18) : SMTP générique, prérequis email-setup.sh --apply.
# EMAIL_FROM peut contenir espaces et chevrons, jamais de virgule (séparateur gcloud).
if [[ "${STAGING_EMAIL:-0}" == "1" ]]; then
  [[ "$STAGING_EMAIL_FROM" != *,* ]] || { echo "   STAGING_EMAIL_FROM ne doit pas contenir de virgule" >&2; exit 1; }
  LAW_ENV+=",EMAIL_ENABLED=1,SMTP_HOST=$STAGING_SMTP_HOST,SMTP_PORT=${STAGING_SMTP_PORT:-587}"
  LAW_ENV+=",SMTP_SECURITY=${STAGING_SMTP_SECURITY:-starttls},SMTP_USERNAME=${STAGING_SMTP_USERNAME:-}"
  LAW_ENV+=",PUBLIC_BASE_URL=$STAGING_PUBLIC_BASE_URL,EMAIL_FROM=$STAGING_EMAIL_FROM"
  LAW_SECRETS+=",SMTP_PASSWORD=xeer-staging-smtp-password:latest"
  note "Emails activés sur le staging ($STAGING_SMTP_HOST)"
fi

# PDF source du Xeer (visionneuse, phase 5) : bucket privé monté en lecture
# seule. Prérequis : xeer-source-pdf.sh --apply. Les volumes sont remis à zéro
# puis ajoutés : le déploiement reste rejouable.
PDF_FLAGS=()
if [[ "${STAGING_XEER_SOURCE_PDF:-0}" == "1" ]]; then
  PDF_BUCKET="${XEER_SOURCE_BUCKET:-$PROJECT_ID-xeer-sources}"
  PDF_FLAGS=(--execution-environment=gen2 --clear-volume-mounts --clear-volumes
    --add-volume="name=xeer-sources,type=cloud-storage,bucket=$PDF_BUCKET,readonly=true"
    --add-volume-mount="volume=xeer-sources,mount-path=/mnt/xeer-sources")
  LAW_ENV+=",XEER_SOURCE_PDF=/mnt/xeer-sources/xeer-ciise.pdf"
  note "PDF source du Xeer monté depuis gs://$PDF_BUCKET (lecture seule)"
fi

step "2. Déploiement sur $STAGING_SERVICE (privé)"
run gcloud run deploy "$STAGING_SERVICE" --project="$PROJECT_ID" --region="$REGION" \
  --image="$IMAGE" \
  --service-account="$STAGING_SA_EMAIL" \
  --no-allow-unauthenticated \
  --port=8080 --cpu=1 --memory="${STAGING_MEMORY:-4Gi}" --cpu-boost \
  --min-instances=0 --max-instances=1 \
  --concurrency=20 --timeout=120 \
  --add-cloudsql-instances="$CONNECTION" \
  ${PDF_FLAGS[@]+"${PDF_FLAGS[@]}"} \
  --set-env-vars="XEER_DEMO_MODE=0,XEER_PAYMENTS_MODE=sandbox,XEER_SANDBOX_CONFIRM=1,OPENAI_MODEL=$OPENAI_MODEL,XEER_ADMIN_EMAIL=$ADMIN_EMAIL,XEER_TRUSTED_PROXY_HOPS=1,XEER_DB_POOL_SIZE=3,XEER_DAILY_QUESTION_CAP=50$LAW_ENV" \
  --set-secrets="XEER_SECRET_KEY=xeer-staging-secret-key:latest,OPENAI_API_KEY=xeer-openai-api-key:latest,DATABASE_URL=xeer-staging-database-url:latest,XEER_ADMIN_PASSWORD=xeer-staging-admin-password:latest$LAW_SECRETS" \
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
