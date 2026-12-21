#!/usr/bin/env bash
# Copie les poids d'un modèle Hugging Face dans le bucket Cloud Storage des modèles.
#
#   ./deploy/vllm/upload-model.sh            # dry run
#   ./deploy/vllm/upload-model.sh --apply    # exécute (Cloud Build : rien ne transite par ton poste)
#
# Le téléchargement tourne dans Cloud Build, qui a la bande passante et le disque
# nécessaires. Les modèles Qwen retenus sont publics (Apache-2.0) : aucun jeton
# Hugging Face n'est requis. Le service vLLM lit ensuite le bucket en lecture
# seule, sans jamais appeler Hugging Face.

source "$(dirname "${BASH_SOURCE[0]}")/../gcp/lib.sh" "$@"
banner
MODEL_ID="${LLM_MODEL_ID:-Qwen/Qwen3-8B-FP8}"
BUCKET="${LLM_BUCKET:-$PROJECT_ID-xeer-models}"
DEST="gs://$BUCKET/$MODEL_ID"

step "1. Droit d'écriture de Cloud Build sur CE bucket seulement"
if (( APPLY )); then
  BUILD_SA="$(gcloud builds get-default-service-account --project="$PROJECT_ID" --format=json \
    | grep -oE '[A-Za-z0-9._-]+@[A-Za-z0-9.-]+\.gserviceaccount\.com' | head -1)"
  [[ -n "$BUILD_SA" ]] || { echo "   Compte de service Cloud Build introuvable." >&2; exit 1; }
  gcloud storage buckets describe "gs://$BUCKET" --project="$PROJECT_ID" >/dev/null 2>&1 \
    || { echo "   Bucket gs://$BUCKET absent : lance d'abord ./deploy/vllm/deploy.sh --apply." >&2; exit 1; }
else
  BUILD_SA="<compte-cloud-build>"
fi
run gcloud storage buckets add-iam-policy-binding "gs://$BUCKET" \
  --member="serviceAccount:$BUILD_SA" --role=roles/storage.objectAdmin --quiet

step "2. Copie de $MODEL_ID vers $DEST"
WORK="$(mktemp -d)"; trap 'rm -rf "$WORK"' EXIT
cat >"$WORK/cloudbuild.yaml" <<YAML
steps:
  - id: telechargement
    name: python:3.12-slim
    entrypoint: bash
    args:
      - -ceu
      - |
        pip install --quiet --no-cache-dir huggingface_hub==2.8.0
        python -c "from huggingface_hub import snapshot_download; snapshot_download('$MODEL_ID', local_dir='/workspace/model', allow_patterns=['*.json', '*.safetensors', '*.txt', '*.model', '*.tiktoken', '*.jinja', 'LICENSE'])"
        test -f /workspace/model/config.json
        du -sh /workspace/model
  - id: copie
    name: gcr.io/google.com/cloudsdktool/cloud-sdk:slim
    entrypoint: gcloud
    # .cache : fichiers de suivi locaux de huggingface_hub, inutiles au service.
    args: [storage, rsync, --recursive, '--exclude=^\\.cache/', /workspace/model, '$DEST']
options:
  logging: CLOUD_LOGGING_ONLY
  diskSizeGb: 100
timeout: 3600s
YAML
note "Configuration Cloud Build générée (téléchargement Hugging Face puis copie dans le bucket)."
run gcloud builds submit --no-source --project="$PROJECT_ID" --region="$REGION" --config="$WORK/cloudbuild.yaml"
note "Ensuite : ./deploy/vllm/deploy.sh --apply"
