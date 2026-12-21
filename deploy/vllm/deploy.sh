#!/usr/bin/env bash
# Déploie le serveur LLM (vLLM + Qwen) sur un service Cloud Run PRIVÉ avec GPU L4.
#
#   ./deploy/vllm/deploy.sh            # dry run : affiche les commandes
#   ./deploy/vllm/deploy.sh --apply    # exécute (ressources FACTURÉES, GPU compris)
#
# Ordre : ce script crée le bucket ; lancer upload-model.sh --apply quand il le
# demande, puis relancer ce script. Il ne modifie PAS le service de l'application :
# il affiche la configuration à lui appliquer (staging d'abord).
#
# Sécurité : service sans accès public (IAM). Seuls les comptes de service de
# l'application (production et staging) reçoivent roles/run.invoker. Une clé
# d'API vLLM s'y ajoute (défense en profondeur), rangée dans Secret Manager.
# vLLM ne journalise pas le contenu des requêtes par défaut (--enable-log-requests
# désactivé dans la version figée).

source "$(dirname "${BASH_SOURCE[0]}")/../gcp/lib.sh" "$@"
banner
LLM_SERVICE="${LLM_SERVICE:-xeer-llm}"
LLM_SERVICE_ACCOUNT="${LLM_SERVICE_ACCOUNT:-xeer-llm}"
MODEL_ID="${LLM_MODEL_ID:-Qwen/Qwen3-8B-FP8}"
BUCKET="${LLM_BUCKET:-$PROJECT_ID-xeer-models}"
MAX_MODEL_LEN="${LLM_MAX_MODEL_LEN:-16384}"
LLM_MIN_INSTANCES="${LLM_MIN_INSTANCES:-0}"
LLM_SA_EMAIL="$LLM_SERVICE_ACCOUNT@$PROJECT_ID.iam.gserviceaccount.com"
STAGING_SA_EMAIL="${STAGING_SERVICE_ACCOUNT:-xeer-run-staging}@$PROJECT_ID.iam.gserviceaccount.com"
VLLM_TAG="v0.35.0"
IMAGE="$REGION-docker.pkg.dev/$PROJECT_ID/$REPOSITORY/vllm:$VLLM_TAG"

step "1. API"
run gcloud services enable run.googleapis.com cloudbuild.googleapis.com artifactregistry.googleapis.com \
  storage.googleapis.com secretmanager.googleapis.com --project="$PROJECT_ID"

step "2. Compte de service du serveur LLM (lecture du bucket des modèles, rien d'autre)"
if exists gcloud iam service-accounts describe "$LLM_SA_EMAIL" --project="$PROJECT_ID"; then
  note "déjà présent"
else
  run gcloud iam service-accounts create "$LLM_SERVICE_ACCOUNT" --display-name="Xeer AI - serveur LLM" --project="$PROJECT_ID"
fi

step "3. Bucket des modèles gs://$BUCKET ($REGION, accès public interdit)"
if exists gcloud storage buckets describe "gs://$BUCKET" --project="$PROJECT_ID"; then
  note "déjà présent"
else
  run gcloud storage buckets create "gs://$BUCKET" --project="$PROJECT_ID" --location="$REGION" \
    --uniform-bucket-level-access --public-access-prevention
fi
run gcloud storage buckets add-iam-policy-binding "gs://$BUCKET" \
  --member="serviceAccount:$LLM_SA_EMAIL" --role=roles/storage.objectViewer --quiet

if (( APPLY )) && ! gcloud storage ls "gs://$BUCKET/$MODEL_ID/config.json" >/dev/null 2>&1; then
  echo "   Modèle absent du bucket : lance ./deploy/vllm/upload-model.sh --apply, puis relance ce script." >&2
  exit 1
fi

step "4. Clé d'API vLLM (Secret Manager)"
if secret_exists xeer-llm-api-key; then note "xeer-llm-api-key déjà présent"
else random_secret | put_secret xeer-llm-api-key
fi
for member in "$LLM_SA_EMAIL" "$SA_EMAIL" "$STAGING_SA_EMAIL"; do
  if [[ "$member" == "$STAGING_SA_EMAIL" ]] && ! exists gcloud iam service-accounts describe "$member" --project="$PROJECT_ID" && (( APPLY )); then
    note "compte de staging absent : ignoré"; continue
  fi
  run gcloud secrets add-iam-policy-binding xeer-llm-api-key --project="$PROJECT_ID" \
    --member="serviceAccount:$member" --role=roles/secretmanager.secretAccessor --condition=None --quiet
done

step "5. Image $IMAGE (base vLLM figée par empreinte)"
note "L'image de base pèse plusieurs Go : machine et disque de build élargis."
run gcloud builds submit "$REPO_ROOT/deploy/vllm" --project="$PROJECT_ID" --region="$REGION" \
  --tag="$IMAGE" --machine-type=e2-highcpu-8 --disk-size=200 --timeout=3600s

step "6. Service Cloud Run $LLM_SERVICE (privé, GPU L4)"
note "GPU : 1 × nvidia-l4 (24 Go de VRAM), 8 vCPU, 32 Gio (minimum exigé : 4 vCPU, 16 Gio)."
note "CPU toujours alloué (exigé avec un GPU). Sans redondance zonale : quota GPU plus accessible,"
note "mais pas de reprise garantie si la zone tombe (le secours du moteur Droit prend le relais)."
note "Disponibilité des L4 en $REGION et quota GPU du projet : à vérifier avant (voir README)."
run gcloud run deploy "$LLM_SERVICE" --project="$PROJECT_ID" --region="$REGION" \
  --image="$IMAGE" \
  --service-account="$LLM_SA_EMAIL" \
  --no-allow-unauthenticated \
  --gpu=1 --gpu-type=nvidia-l4 --no-gpu-zonal-redundancy \
  --cpu=8 --memory=32Gi --no-cpu-throttling \
  --min-instances="$LLM_MIN_INSTANCES" --max-instances=1 \
  --concurrency=16 --timeout=600 --port=8080 \
  --add-volume="name=models,type=cloud-storage,bucket=$BUCKET,readonly=true" \
  --add-volume-mount="volume=models,mount-path=/models" \
  --set-env-vars="MODEL_ID=$MODEL_ID,MODEL_PATH=/models/$MODEL_ID,MAX_MODEL_LEN=$MAX_MODEL_LEN,GPU_MEMORY_UTILIZATION=0.90" \
  --set-secrets="VLLM_API_KEY=xeer-llm-api-key:latest" \
  --startup-probe="httpGet.path=/health,initialDelaySeconds=60,periodSeconds=10,timeoutSeconds=5,failureThreshold=42"

step "7. Droit d'appel : comptes de service de l'application uniquement"
run gcloud run services add-iam-policy-binding "$LLM_SERVICE" --project="$PROJECT_ID" --region="$REGION" \
  --member="serviceAccount:$SA_EMAIL" --role=roles/run.invoker --quiet
if (( ! APPLY )) || exists gcloud iam service-accounts describe "$STAGING_SA_EMAIL" --project="$PROJECT_ID"; then
  run gcloud run services add-iam-policy-binding "$LLM_SERVICE" --project="$PROJECT_ID" --region="$REGION" \
    --member="serviceAccount:$STAGING_SA_EMAIL" --role=roles/run.invoker --quiet
fi

step "8. Configuration à appliquer à l'application (NON appliquée par ce script)"
if (( APPLY )); then
  URL="$(gcloud run services describe "$LLM_SERVICE" --project="$PROJECT_ID" --region="$REGION" --format='value(status.url)')"
else
  URL="https://<url-du-service-$LLM_SERVICE>"
fi
note "Staging d'abord. Sans effet visible tant que le moteur Droit (phase 3) n'existe pas."
note "  gcloud run services update ${STAGING_SERVICE:-xeer-ai-staging} --region=$REGION \\"
note "    --update-env-vars=LLM_PROVIDER_LAW=vllm,VLLM_BASE_URL=$URL/v1,VLLM_AUTH=google_id_token,VLLM_MODEL=$MODEL_ID,LLM_FALLBACK_LAW=current \\"
note "    --update-secrets=VLLM_API_KEY=xeer-llm-api-key:latest"
note "Essai direct (compte personnel avec roles/run.invoker) :"
note "  curl -H \"X-Serverless-Authorization: Bearer \$(gcloud auth print-identity-token)\" \\"
note "       -H \"Authorization: Bearer \$(gcloud secrets versions access latest --secret=xeer-llm-api-key)\" $URL/v1/models"
