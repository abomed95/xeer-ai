#!/usr/bin/env bash
# Mise en place UNIQUE de l'infrastructure Google Cloud de Xeer AI.
#
#   ./deploy/gcp/setup.sh            # dry run : affiche les commandes, ne crée rien
#   ./deploy/gcp/setup.sh --apply    # exécute (crée des ressources FACTURÉES)
#
# Idempotent : relancé, il saute ce qui existe déjà. Crée les API, le dépôt
# d'images, le compte de service de l'application, l'instance Cloud SQL, les
# secrets et les droits minimaux. Les secrets sont générés ou saisis au clavier,
# jamais passés en argument ni affichés.

source "$(dirname "${BASH_SOURCE[0]}")/lib.sh" "$@"
banner

step "1. API nécessaires"
run gcloud services enable run.googleapis.com artifactregistry.googleapis.com cloudbuild.googleapis.com \
  secretmanager.googleapis.com sqladmin.googleapis.com iam.googleapis.com --project="$PROJECT_ID"

step "2. Dépôt d'images Artifact Registry"
if exists gcloud artifacts repositories describe "$REPOSITORY" --location="$REGION" --project="$PROJECT_ID"; then
  note "déjà présent"
else
  run gcloud artifacts repositories create "$REPOSITORY" --repository-format=docker \
    --location="$REGION" --project="$PROJECT_ID" --description="Images Xeer AI"
fi

step "3. Compte de service de l'application (aucun rôle de projet par défaut)"
if exists gcloud iam service-accounts describe "$SA_EMAIL" --project="$PROJECT_ID"; then
  note "déjà présent"
else
  run gcloud iam service-accounts create "$SERVICE_ACCOUNT" --display-name="Xeer AI - Cloud Run" --project="$PROJECT_ID"
fi

step "4. Base PostgreSQL 16 (Cloud SQL)"
if exists gcloud sql instances describe "$SQL_INSTANCE" --project="$PROJECT_ID"; then
  note "instance déjà présente"
else
  note "création longue (5 à 10 minutes)"
  # --edition=enterprise : l'offre db-f1-micro n'existe que dans cette édition.
  run gcloud sql instances create "$SQL_INSTANCE" --project="$PROJECT_ID" --region="$REGION" \
    --database-version=POSTGRES_16 --edition=enterprise --tier="$SQL_TIER" \
    --storage-size=10GB --storage-auto-increase --availability-type=zonal \
    --backup-start-time=02:00 --deletion-protection
fi
if exists gcloud sql databases describe "$DB_NAME" --instance="$SQL_INSTANCE" --project="$PROJECT_ID"; then
  note "base $DB_NAME déjà présente"
else
  run gcloud sql databases create "$DB_NAME" --instance="$SQL_INSTANCE" --project="$PROJECT_ID"
fi

# Le mot de passe de la base est généré, posé sur l'utilisateur et rangé dans
# l'URL de connexion (secret). Personne n'a besoin de le connaître.
if secret_exists xeer-database-url; then
  note "secret xeer-database-url déjà présent : utilisateur et mot de passe inchangés"
else
  # Généré seulement en exécution réelle : le dry run n'affiche jamais de vrai mot de passe.
  if (( APPLY )); then DB_PASS="$(random_password)"; else DB_PASS="<mot-de-passe-genere>"; fi
  # Utilisateur déjà présent (secret perdu ou supprimé) : on lui donne un nouveau mot de passe.
  VERB=create
  if (( APPLY )) && [[ -n "$(gcloud sql users list --instance="$SQL_INSTANCE" --project="$PROJECT_ID" \
        --filter="name=$DB_USER" --format='value(name)' 2>/dev/null)" ]]; then
    VERB=set-password
  fi
  # Le mot de passe passe par un fichier temporaire, pas en argument (visible dans `ps`).
  printf '%s' "$DB_PASS" | python3 -c 'import json, sys; print(json.dumps({"--password": sys.stdin.read()}))' \
    | run_with_flags gcloud sql users "$VERB" "$DB_USER" --instance="$SQL_INSTANCE" --project="$PROJECT_ID"
  # Connexion par socket Unix : Cloud Run monte /cloudsql/<connexion> (--add-cloudsql-instances).
  printf 'postgresql://%s:%s@/%s?host=/cloudsql/%s' "$DB_USER" "$DB_PASS" "$DB_NAME" "$CONNECTION" | put_secret xeer-database-url
  unset DB_PASS
fi

step "5. Secrets applicatifs (Secret Manager)"
if secret_exists xeer-secret-key; then note "xeer-secret-key déjà présent"
else
  note "xeer-secret-key : générée aléatoirement (signature des jetons de session)."
  note "Pour garder les sessions actives lors d'une bascule depuis DigitalOcean, remplace-la ensuite par la clé actuelle :"
  note "  voir DEPLOY.md §3 (saisie masquée, sans retour à la ligne final)"
  random_secret | put_secret xeer-secret-key
fi
if secret_exists xeer-openai-api-key; then note "xeer-openai-api-key déjà présent"
else ask_secret "Clé OpenAI (sk-…)" | put_secret xeer-openai-api-key
fi
if secret_exists xeer-admin-password; then note "xeer-admin-password déjà présent"
else
  # Saisie invisible : une faute de frappe passerait inaperçue et le compte
  # administrateur serait inaccessible. On demande donc une confirmation.
  while :; do
    pass="$(ask_secret "Mot de passe du compte administrateur (16 caractères minimum)")"
    if (( APPLY )) && (( ${#pass} < 16 )); then echo "   Mot de passe trop court." >&2; continue; fi
    confirm="$(ask_secret "Confirme le mot de passe")"
    [[ "$pass" == "$confirm" ]] && break
    echo "   Les deux saisies diffèrent, recommence." >&2
  done
  unset confirm
  printf '%s' "$pass" | put_secret xeer-admin-password
  unset pass
fi

step "6. Droits minimaux"
note "L'application ne lit QUE ses quatre secrets et ne peut que se connecter à Cloud SQL."
for secret in xeer-database-url xeer-secret-key xeer-openai-api-key xeer-admin-password; do
  run gcloud secrets add-iam-policy-binding "$secret" --project="$PROJECT_ID" \
    --member="serviceAccount:$SA_EMAIL" --role=roles/secretmanager.secretAccessor --condition=None --quiet
done
run gcloud projects add-iam-policy-binding "$PROJECT_ID" \
  --member="serviceAccount:$SA_EMAIL" --role=roles/cloudsql.client --condition=None --quiet

# Compte utilisé par Cloud Build (selon l'âge du projet : compte Compute par défaut
# ou ancien compte Cloud Build) — on le demande plutôt que de le deviner.
if (( APPLY )); then
  BUILD_SA="$(gcloud builds get-default-service-account --project="$PROJECT_ID" --format=json \
    | grep -oE '[A-Za-z0-9._-]+@[A-Za-z0-9.-]+\.gserviceaccount\.com' | head -1)"
  if [[ -z "$BUILD_SA" ]]; then
    echo "   Compte de service Cloud Build introuvable : vérifie Cloud Build → Paramètres." >&2; exit 1
  fi
else
  BUILD_SA="<compte-cloud-build>"
fi
note "Cloud Build ($BUILD_SA) : publier les images, déployer des révisions, écrire ses journaux."
note "roles/run.developer suffit (déployer, basculer le trafic) : il ne peut pas modifier qui accède au service."
for role in roles/run.developer roles/artifactregistry.writer roles/logging.logWriter; do
  run gcloud projects add-iam-policy-binding "$PROJECT_ID" --member="serviceAccount:$BUILD_SA" --role="$role" --condition=None --quiet
done
run gcloud iam service-accounts add-iam-policy-binding "$SA_EMAIL" --project="$PROJECT_ID" \
  --member="serviceAccount:$BUILD_SA" --role=roles/iam.serviceAccountUser --quiet

step "Terminé"
note "Étape suivante : (facultatif) ./deploy/gcp/migrate-from-digitalocean.sh, puis ./deploy/gcp/first-deploy.sh"
