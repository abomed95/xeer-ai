#!/usr/bin/env bash
# Cloud Run Job d'import de la Bibliothèque juridique (phase 4), STAGING.
#
#   ./deploy/gcp/law-ingest-job.sh            # dry run
#   ./deploy/gcp/law-ingest-job.sh --apply
#
# Le job exécute `python -m app.ingest.worker --drain` avec la MÊME image que
# le service de staging : il vide la file legal_ingestion_jobs (extraction,
# OCR, découpage, filtre anti-injection, embeddings bge-m3) puis s'arrête. Il
# ne coûte rien entre deux imports. Le service le déclenche à chaque dépôt
# (LAW_INGEST_RUNNER=cloud_run_job), via l'API Cloud Run et le jeton du
# compte de service de l'instance.
#
# Pourquoi un job et pas un fil dans l'API : sur Cloud Run, le CPU d'une
# instance est fortement réduit dès la réponse envoyée ; un import de
# plusieurs minutes (OCR d'un PDF scanné) n'y est pas fiable.
#
# Droits : le compte de service du staging reçoit roles/run.invoker SUR CE JOB
# uniquement (permission run.jobs.run), rien de plus.
# Prérequis : staging-deploy.sh --apply (service et image existants),
# enable-pgvector.sh --apply (migration 0003/0004 appliquée).
# La production n'est pas concernée tant que la bibliothèque n'y est pas activée.
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh" "$@"
banner
STAGING_SERVICE="${STAGING_SERVICE:-xeer-ai-staging}"
STAGING_SERVICE_ACCOUNT="${STAGING_SERVICE_ACCOUNT:-xeer-run-staging}"
STAGING_SA_EMAIL="$STAGING_SERVICE_ACCOUNT@$PROJECT_ID.iam.gserviceaccount.com"
JOB="${STAGING_LAW_INGEST_JOB:-xeer-law-ingest-staging}"

if (( APPLY )); then
  IMAGE="$(gcloud run services describe "$STAGING_SERVICE" --project="$PROJECT_ID" \
    --region="$REGION" --format='value(spec.template.spec.containers[0].image)')"
  [[ -n "$IMAGE" ]] || { echo "   Service $STAGING_SERVICE introuvable : staging-deploy.sh --apply d'abord" >&2; exit 1; }
else
  IMAGE="<image du service $STAGING_SERVICE>"
fi

step "1. Job $JOB (image : $IMAGE)"
run gcloud run jobs deploy "$JOB" --project="$PROJECT_ID" --region="$REGION" \
  --image="$IMAGE" \
  --service-account="$STAGING_SA_EMAIL" \
  --command=python --args="-m,app.ingest.worker,--drain" \
  --tasks=1 --max-retries=0 --task-timeout=3600s \
  --cpu=2 --memory=4Gi \
  --set-cloudsql-instances="$CONNECTION" \
  --set-env-vars="XEER_DEMO_MODE=0,LAW_EMBEDDING_BACKEND=local,LAW_EMBEDDING_MODEL=BAAI/bge-m3,LAW_STORAGE_BACKEND=database,LAW_INJECTION_DETECTOR=heuristic,LAW_OCR_LANG=fra" \
  --set-secrets="DATABASE_URL=xeer-staging-database-url:latest,XEER_SECRET_KEY=xeer-staging-secret-key:latest"

step "2. Droit de déclenchement pour le service de staging (ce job seulement)"
run gcloud run jobs add-iam-policy-binding "$JOB" --project="$PROJECT_ID" --region="$REGION" \
  --member="serviceAccount:$STAGING_SA_EMAIL" --role=roles/run.invoker

step "3. Suite"
note "Activer la bibliothèque sur le staging :"
note "  STAGING_LAW_LIBRARY_ENABLED="1" dans config.env, puis ./deploy/gcp/staging-deploy.sh --apply"
note "Vider la file à la main : gcloud run jobs execute $JOB --region=$REGION --wait"
note "Mesurer une campagne de domaine (phase 12, même image et même base) :"
note "  gcloud run jobs execute $JOB --region=$REGION --wait \\"
note "    --args=-m,app.corpus.evaluate,--campaign,fiscal,--only-validated,--record,--actor,EMAIL"
