#!/usr/bin/env bash
# Clé maîtresse de chiffrement des documents privés d'organisation (phase 6).
#
#   ./deploy/gcp/org-docs-key.sh                          # dry run, staging
#   ./deploy/gcp/org-docs-key.sh --apply                  # staging
#   ./deploy/gcp/org-docs-key.sh --production --apply     # production (révision SANS trafic)
#
# 1. Crée le secret (32 octets aléatoires, base64 url-safe) S'IL N'EXISTE PAS.
#    Jamais de nouvelle version automatique : perdre ou remplacer cette clé rend
#    illisibles les documents déjà chiffrés. Rotation = procédure manuelle
#    (docs/MULTITENANT.md), avec ORG_DOCS_KEY_VERSION.
# 2. Donne roles/secretmanager.secretAccessor SUR CE SECRET au compte de service.
# 3. Production : nouvelle révision SANS trafic (tag « orgdocs ») qui reçoit
#    ORG_DOCS_ENCRYPTION_KEY. Staging : STAGING_ORG_DOCUMENTS="1" dans config.env,
#    puis staging-deploy.sh.
# La valeur n'est jamais affichée ni passée en argument.
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh" "$@"
banner
TARGET="staging"
for arg in "$@"; do [[ "$arg" == "--production" ]] && TARGET="production"; done
if [[ "$TARGET" == "production" ]]; then
  SECRET="xeer-org-docs-key"; TARGET_SERVICE="$SERVICE"; TARGET_SA="$SA_EMAIL"
else
  SECRET="xeer-staging-org-docs-key"
  TARGET_SERVICE="${STAGING_SERVICE:-xeer-ai-staging}"
  TARGET_SA="${STAGING_SERVICE_ACCOUNT:-xeer-run-staging}@$PROJECT_ID.iam.gserviceaccount.com"
fi
note "Cible : $TARGET ($TARGET_SERVICE), secret $SECRET"

step "1. Secret (créé une seule fois)"
if secret_exists "$SECRET"; then
  note "$SECRET existe déjà : conservé tel quel (aucune nouvelle version)"
else
  python3 -c "import base64, os; print(base64.urlsafe_b64encode(os.urandom(32)).decode().rstrip('='), end='')" \
    | put_secret "$SECRET"
fi

step "2. Accès au secret pour $TARGET_SA"
run gcloud secrets add-iam-policy-binding "$SECRET" --project="$PROJECT_ID" \
  --member="serviceAccount:$TARGET_SA" --role=roles/secretmanager.secretAccessor --quiet

if [[ "$TARGET" == "production" ]]; then
  step "3. Révision sans trafic (tag orgdocs)"
  run gcloud run services update "$TARGET_SERVICE" --project="$PROJECT_ID" --region="$REGION" \
    --update-secrets="ORG_DOCS_ENCRYPTION_KEY=$SECRET:latest" --no-traffic --tag=orgdocs
  note "Tester l'URL du tag « orgdocs », puis : gcloud run services update-traffic $TARGET_SERVICE --region=$REGION --to-tags=orgdocs=100"
  note "Retour arrière : rollback.sh (le secret reste ; les documents déjà chiffrés restent lisibles avec lui)"
else
  step "3. Staging"
  note "Mettre STAGING_ORG_DOCUMENTS=\"1\" dans deploy/gcp/config.env puis lancer staging-deploy.sh --apply"
fi
