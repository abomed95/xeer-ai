#!/bin/sh
# Lance `vllm serve` à partir de variables d'environnement.
#
#   MODEL_PATH              dossier local du modèle (volume Cloud Storage, disque
#                           sur site). Prioritaire : aucun téléchargement.
#   MODEL_ID                identifiant Hugging Face (ex. Qwen/Qwen3-8B-FP8),
#                           téléchargé au démarrage si MODEL_PATH est absent.
#   SERVED_MODEL_NAME       nom exposé par l'API (défaut : MODEL_ID)
#   MAX_MODEL_LEN           contexte maximal en tokens (défaut : 16384)
#   GPU_MEMORY_UTILIZATION  part de la VRAM pour vLLM (défaut : 0.90)
#   VLLM_API_KEY            clé exigée sur /v1 : lue par vLLM dans l'environnement,
#                           jamais passée en argument (visible dans `ps`)
#   VLLM_EXTRA_ARGS         options supplémentaires de `vllm serve`
#
# Les arguments du conteneur sont ajoutés à la fin de la commande.
set -eu

if [ -n "${MODEL_PATH:-}" ]; then
  if [ ! -f "$MODEL_PATH/config.json" ]; then
    echo "MODEL_PATH=$MODEL_PATH ne contient pas de config.json : modèle absent ou volume non monté." >&2
    exit 1
  fi
  MODEL="$MODEL_PATH"
  # Modèle local : interdire tout appel à Hugging Face.
  export HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1
else
  MODEL="${MODEL_ID:?MODEL_ID ou MODEL_PATH est requis}"
fi

set -- vllm serve "$MODEL" \
  --host 0.0.0.0 \
  --port "${PORT:-8080}" \
  --served-model-name "${SERVED_MODEL_NAME:-${MODEL_ID:-$MODEL}}" \
  --max-model-len "${MAX_MODEL_LEN:-16384}" \
  --gpu-memory-utilization "${GPU_MEMORY_UTILIZATION:-0.90}" \
  "$@"

# shellcheck disable=SC2086 # découpage voulu de VLLM_EXTRA_ARGS
exec "$@" ${VLLM_EXTRA_ARGS:-}
