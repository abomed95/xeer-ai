# syntax=docker/dockerfile:1
# Xeer AI — image de production pour Cloud Run.
#   docker build -t xeer-ai .                       # complète (RAG + OpenAI)
#   docker build -t xeer-ai --build-arg FLAVOR=demo .   # démo légère, sans RAG

ARG PYTHON_VERSION=3.12

# ---- Construction : dépendances, modèle d'embeddings et index vectoriel.
FROM python:${PYTHON_VERSION}-slim AS builder
ARG FLAVOR=full
ENV PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /app
RUN python -m venv /opt/venv
ENV PATH=/opt/venv/bin:$PATH

COPY requirements.txt requirements-demo.txt ./
# Torch en version CPU d'abord : environ cinq fois plus léger que la version
# CUDA que pip choisirait par défaut, et Cloud Run n'a pas de GPU.
RUN if [ "$FLAVOR" = "full" ]; then \
      pip install torch --index-url https://download.pytorch.org/whl/cpu \
      && pip install -r requirements.txt ; \
    else \
      pip install -r requirements-demo.txt ; \
    fi

COPY app ./app
COPY scripts/build_vector_store.py ./scripts/build_vector_store.py
COPY data/pages/clean ./data/pages/clean
# L'index et le modèle (~460 Mo) sont produits ICI et embarqués dans l'image :
# aucune dépendance à HuggingFace au démarrage, pas de téléchargement à la
# première question. Les dossiers existent même en démo (COPY plus bas).
RUN mkdir -p chroma_db .model_cache \
    && if [ "$FLAVOR" = "full" ]; then python scripts/build_vector_store.py ; fi
# Modèle d'embeddings du moteur Droit (option A : calcul dans l'API, sans
# service externe). Embarqué pour la même raison que celui du Xeer : aucun
# téléchargement à l'exécution (HF_HUB_OFFLINE=1). ~2,3 Go de plus dans l'image ;
# chargé en mémoire (~2,1 Go) SEULEMENT si LAW_ENGINE_ENABLED=1.
# --build-arg LAW_EMBEDDING_MODEL= (vide) pour ne pas l'embarquer.
ARG LAW_EMBEDDING_MODEL=BAAI/bge-m3
RUN if [ "$FLAVOR" = "full" ] && [ -n "$LAW_EMBEDDING_MODEL" ]; then \
      HF_HOME=/app/.model_cache python -c "import sys; from huggingface_hub import snapshot_download; \
snapshot_download(sys.argv[1], allow_patterns=['*.json', '*.safetensors', 'pytorch_model.bin', \
'sentencepiece.bpe.model', 'tokenizer*', '1_Pooling/*'], ignore_patterns=['onnx/*'])" "$LAW_EMBEDDING_MODEL" ; \
    fi

# ---- Exécution : ni compilateur, ni scripts de build, ni corpus source.
FROM python:${PYTHON_VERSION}-slim AS runtime
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 \
    PATH=/opt/venv/bin:$PATH \
    PORT=8080 \
    XEER_CHROMA_DIR=/app/chroma_db \
    XEER_MODEL_CACHE=/app/.model_cache \
    # Le modèle est dans l'image : interdire tout appel réseau à HuggingFace.
    HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1
ARG FLAVOR=full
# OCR des PDF scannés déposés dans la Bibliothèque juridique (phase 4) :
# Tesseract et le modèle français, image complète seulement (~30 Mo).
RUN if [ "$FLAVOR" = "full" ]; then \
      apt-get update \
      && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-fra \
      && rm -rf /var/lib/apt/lists/* ; \
    fi
RUN useradd --system --uid 10001 --home-dir /app --shell /usr/sbin/nologin xeer
WORKDIR /app
COPY --from=builder /opt/venv /opt/venv
COPY --from=builder --chown=xeer:xeer /app/chroma_db ./chroma_db
COPY --from=builder --chown=xeer:xeer /app/.model_cache ./.model_cache
COPY --chown=xeer:xeer app ./app
COPY --chown=xeer:xeer frontend ./frontend
USER xeer
EXPOSE 8080
# Un seul processus : les compteurs de limitation de débit sont en mémoire, et
# le modèle d'embeddings serait chargé une fois par processus (~1 Go chacun).
# --proxy-headers : l'adresse et le schéma viennent du proxy de Cloud Run.
CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT} --proxy-headers --forwarded-allow-ips='*' --no-access-log"]
