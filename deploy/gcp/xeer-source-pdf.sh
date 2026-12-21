#!/usr/bin/env bash
# PDF source du Xeer Ciise monté dans Cloud Run (visionneuse de la phase 5).
#
#   ./deploy/gcp/xeer-source-pdf.sh                          # dry run, staging
#   ./deploy/gcp/xeer-source-pdf.sh --apply                  # staging
#   ./deploy/gcp/xeer-source-pdf.sh --production --apply     # production (révision SANS trafic)
#
# data/raw (78 Mo) est exclu de l'image Docker. Ce script :
#   1. crée un bucket PRIVÉ (accès uniforme, accès public interdit) ;
#   2. y copie data/raw/Xeer dhaqameed xeer ciise.pdf (vérifié par SHA-256) ;
#   3. donne roles/storage.objectViewer SUR CE BUCKET au compte de service ;
#   4. production : monte le bucket en LECTURE SEULE (volume Cloud Storage,
#      environnement d'exécution gen2) et pose XEER_SOURCE_PDF, dans une
#      nouvelle révision SANS trafic (tag « pdf ») à tester avant bascule.
#      Staging : staging-deploy.sh ajoute le montage quand
#      STAGING_XEER_SOURCE_PDF="1" (config.env).
#
# Sans montage, l'application garde son comportement actuel : page texte du
# corpus seulement. Rien n'est supprimé ; relancer le script est sans effet.
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh" "$@"
banner
TARGET="staging"
for arg in "$@"; do [[ "$arg" == "--production" ]] && TARGET="production"; done

BUCKET="${XEER_SOURCE_BUCKET:-$PROJECT_ID-xeer-sources}"
OBJECT="xeer-ciise.pdf"
LOCAL_PDF="$REPO_ROOT/data/raw/Xeer dhaqameed xeer ciise.pdf"
MOUNT="/mnt/xeer-sources"
if [[ "$TARGET" == "production" ]]; then
  TARGET_SERVICE="$SERVICE"; TARGET_SA="$SA_EMAIL"
else
  TARGET_SERVICE="${STAGING_SERVICE:-xeer-ai-staging}"
  TARGET_SA="${STAGING_SERVICE_ACCOUNT:-xeer-run-staging}@$PROJECT_ID.iam.gserviceaccount.com"
fi
[[ -f "$LOCAL_PDF" ]] || { echo "PDF absent : $LOCAL_PDF" >&2; exit 1; }
note "Cible : $TARGET ($TARGET_SERVICE), bucket gs://$BUCKET"

step "1. Bucket privé"
if exists gcloud storage buckets describe "gs://$BUCKET" --project="$PROJECT_ID"; then
  note "gs://$BUCKET existe déjà"
else
  run gcloud storage buckets create "gs://$BUCKET" --project="$PROJECT_ID" --location="$REGION" \
    --uniform-bucket-level-access --public-access-prevention
fi

step "2. Copie du PDF (si absent ou différent)"
LOCAL_MD5="$(python3 -c "import base64,hashlib,sys; print(base64.b64encode(hashlib.md5(open(sys.argv[1],'rb').read()).digest()).decode())" "$LOCAL_PDF")"
REMOTE_MD5=""
if (( APPLY )); then
  REMOTE_MD5="$(gcloud storage objects describe "gs://$BUCKET/$OBJECT" --format='value(md5_hash)' 2>/dev/null || true)"
fi
if [[ "$REMOTE_MD5" == "$LOCAL_MD5" ]]; then
  note "gs://$BUCKET/$OBJECT déjà à jour"
else
  run gcloud storage cp "$LOCAL_PDF" "gs://$BUCKET/$OBJECT"
fi

step "3. Lecture du bucket pour $TARGET_SA"
run gcloud storage buckets add-iam-policy-binding "gs://$BUCKET" \
  --member="serviceAccount:$TARGET_SA" --role=roles/storage.objectViewer --quiet

if [[ "$TARGET" == "staging" ]]; then
  step "4. Montage sur le staging"
  note "Mettre STAGING_XEER_SOURCE_PDF=\"1\" dans config.env, puis : ./deploy/gcp/staging-deploy.sh --apply"
  exit 0
fi

step "4. Montage en production : nouvelle révision SANS trafic (tag pdf)"
run gcloud run services update "$TARGET_SERVICE" --project="$PROJECT_ID" --region="$REGION" \
  --execution-environment=gen2 \
  --add-volume="name=xeer-sources,type=cloud-storage,bucket=$BUCKET,readonly=true" \
  --add-volume-mount="volume=xeer-sources,mount-path=$MOUNT" \
  --update-env-vars="XEER_SOURCE_PDF=$MOUNT/$OBJECT" \
  --no-traffic --tag=pdf
note "Tester : https://pdf---<url-du-service>/api/sources/xeer/pages/1.png (connecté)."
note "Bascule : gcloud run services update-traffic $TARGET_SERVICE --region=$REGION --to-tags=pdf=100"
note "Retour arrière : ./deploy/gcp/rollback.sh (révision précédente), puis au besoin"
note "  gcloud run services update $TARGET_SERVICE --region=$REGION --remove-volume-mount=$MOUNT --remove-volume=xeer-sources --remove-env-vars=XEER_SOURCE_PDF"
