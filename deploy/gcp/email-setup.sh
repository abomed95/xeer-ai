#!/usr/bin/env bash
# Notifications par email (phase 18), STAGING : secret SMTP, job d'envoi, planification.
#
#   ./deploy/gcp/email-setup.sh            # dry run
#   ./deploy/gcp/email-setup.sh --apply
#
# Prérequis : un compte SMTP chez le fournisseur choisi par AMD Digital (aucun n'est
# imposé : Brevo, SendGrid, Mailgun, Amazon SES, Microsoft 365, Google Workspace…),
# domaine d'envoi authentifié chez lui (SPF, DKIM, DMARC), et dans config.env :
#   STAGING_SMTP_HOST, STAGING_SMTP_PORT (587 ou 465), STAGING_SMTP_SECURITY
#   (starttls ou ssl), STAGING_SMTP_USERNAME, STAGING_EMAIL_FROM, STAGING_PUBLIC_BASE_URL.
# Sur Cloud Run, le port 25 sortant est bloqué : utiliser 587 ou 465.
#
# 1. Secret xeer-staging-smtp-password : saisi au clavier (masqué), créé s'il manque.
# 2. Accès au secret pour le compte de service du staging (ce secret seulement).
# 3. Cloud Run Job xeer-email-staging : `python -m app.notify.send` (même image que
#    le service), vide la file puis s'arrête.
# 4. Cloud Scheduler : exécute le job toutes les 5 minutes (compte de service du
#    staging, roles/run.invoker SUR CE JOB seulement).
# Activer ensuite : STAGING_EMAIL="1" dans config.env, puis staging-deploy.sh --apply.
# La production n'est pas concernée par ce script.
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh" "$@"
banner
STAGING_SERVICE="${STAGING_SERVICE:-xeer-ai-staging}"
STAGING_SA_EMAIL="${STAGING_SERVICE_ACCOUNT:-xeer-run-staging}@$PROJECT_ID.iam.gserviceaccount.com"
SECRET="xeer-staging-smtp-password"
JOB="${STAGING_EMAIL_JOB:-xeer-email-staging}"
for v in STAGING_SMTP_HOST STAGING_EMAIL_FROM STAGING_PUBLIC_BASE_URL; do
  [[ -n "${!v:-}" ]] || { echo "   $v manquant dans deploy/gcp/config.env" >&2; (( APPLY )) && exit 1; }
done
EMAIL_ENV="EMAIL_ENABLED=1,SMTP_HOST=${STAGING_SMTP_HOST:-<hôte>},SMTP_PORT=${STAGING_SMTP_PORT:-587}"
EMAIL_ENV+=",SMTP_SECURITY=${STAGING_SMTP_SECURITY:-starttls},SMTP_USERNAME=${STAGING_SMTP_USERNAME:-}"
EMAIL_ENV+=",PUBLIC_BASE_URL=${STAGING_PUBLIC_BASE_URL:-<url>},EMAIL_FROM=${STAGING_EMAIL_FROM:-<expéditeur>}"
# EMAIL_FROM peut contenir espaces et chevrons, jamais de virgule (séparateur gcloud).
[[ "${STAGING_EMAIL_FROM:-}" != *,* ]] || { echo "   STAGING_EMAIL_FROM ne doit pas contenir de virgule" >&2; exit 1; }

step "1. Secret $SECRET (mot de passe ou clé SMTP)"
if secret_exists "$SECRET"; then
  note "$SECRET existe déjà : conservé (nouvelle valeur : gcloud secrets versions add)"
else
  ask_secret "Mot de passe / clé SMTP du fournisseur" | put_secret "$SECRET"
fi

step "2. Accès au secret pour $STAGING_SA_EMAIL"
run gcloud secrets add-iam-policy-binding "$SECRET" --project="$PROJECT_ID" \
  --member="serviceAccount:$STAGING_SA_EMAIL" --role=roles/secretmanager.secretAccessor --quiet

if (( APPLY )); then
  IMAGE="$(gcloud run services describe "$STAGING_SERVICE" --project="$PROJECT_ID" \
    --region="$REGION" --format='value(spec.template.spec.containers[0].image)')"
  [[ -n "$IMAGE" ]] || { echo "   Service $STAGING_SERVICE introuvable : staging-deploy.sh --apply d'abord" >&2; exit 1; }
else
  IMAGE="<image du service $STAGING_SERVICE>"
fi

step "3. Job $JOB"
run gcloud run jobs deploy "$JOB" --project="$PROJECT_ID" --region="$REGION" \
  --image="$IMAGE" --service-account="$STAGING_SA_EMAIL" \
  --command=python --args="-m,app.notify.send" \
  --tasks=1 --max-retries=0 --task-timeout=600s --cpu=1 --memory=1Gi \
  --set-cloudsql-instances="$CONNECTION" \
  --set-env-vars="XEER_DEMO_MODE=0,$EMAIL_ENV" \
  --set-secrets="DATABASE_URL=xeer-staging-database-url:latest,XEER_SECRET_KEY=xeer-staging-secret-key:latest,SMTP_PASSWORD=$SECRET:latest"
run gcloud run jobs add-iam-policy-binding "$JOB" --project="$PROJECT_ID" --region="$REGION" \
  --member="serviceAccount:$STAGING_SA_EMAIL" --role=roles/run.invoker

step "4. Planification toutes les 5 minutes"
run gcloud services enable cloudscheduler.googleapis.com --project="$PROJECT_ID"
run gcloud scheduler jobs create http "$JOB-schedule" --project="$PROJECT_ID" \
  --location="$REGION" --schedule="*/5 * * * *" --http-method=POST \
  --uri="https://run.googleapis.com/v2/projects/$PROJECT_ID/locations/$REGION/jobs/$JOB:run" \
  --oauth-service-account-email="$STAGING_SA_EMAIL"
note "Déjà créée ? gcloud scheduler jobs update http $JOB-schedule --location=$REGION ..."

step "5. Suite"
note "STAGING_EMAIL=\"1\" dans config.env, puis ./deploy/gcp/staging-deploy.sh --apply"
note "Puis /admin.html, section Emails : « M'envoyer un email de test »"
note "Couper : STAGING_EMAIL=\"0\" et gcloud scheduler jobs pause $JOB-schedule --location=$REGION"
