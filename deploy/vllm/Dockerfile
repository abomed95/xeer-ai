# syntax=docker/dockerfile:1
# Serveur LLM de Xeer AI : vLLM (API compatible OpenAI) servant un modèle Qwen.
# Même image pour Cloud Run GPU (L4) et pour un déploiement sur site (banques).
#
#   docker build -t xeer-vllm deploy/vllm
#
# Image de base FIGÉE par version et empreinte (publiée le 2026-12-09). Pour
# monter de version : changer les deux, relire les notes de version de vLLM,
# rejouer tests/test_llm_provider.py et un essai sur le staging.
ARG VLLM_IMAGE=vllm/vllm-openai:v0.35.0@sha256:626d4b152473e627bf5e90e91e4e37a654e9e3701c27926e89acec55a6cc3c56
FROM ${VLLM_IMAGE}

# Aucune statistique d'usage envoyée à des tiers, ni par vLLM ni par Hugging Face.
ENV PORT=8080 \
    VLLM_NO_USAGE_STATS=1 \
    VLLM_DO_NOT_TRACK=1 \
    HF_HUB_DISABLE_TELEMETRY=1

COPY entrypoint.sh /usr/local/bin/xeer-vllm-entrypoint
RUN chmod 0755 /usr/local/bin/xeer-vllm-entrypoint

EXPOSE 8080
ENTRYPOINT ["/usr/local/bin/xeer-vllm-entrypoint"]
