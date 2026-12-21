#!/usr/bin/env bash
# Mise en place UNIQUE de l'environnement de STAGING de Xeer AI.
#
#   ./deploy/gcp/staging-setup.sh            # dry run : affiche les étapes
#   ./deploy/gcp/staging-setup.sh --apply    # exécute
#
# Crée, sur la MÊME instance Cloud SQL que la production (aucune instance de
# plus à payer) :
#   - une base séparée (xeer_staging) possédée par un rôle ordinaire
#     (xeer_staging_rt), sans appartenance à cloudsqlsuperuser : il ne peut ni
#     se connecter à la base de production ni toucher aux autres bases ;
#   - un compte de service dédié (xeer-run-staging), qui ne lit QUE les secrets
#     de staging et la clé OpenAI : jamais ceux de la production ;
#   - des secrets propres au staging (URL de base, clé de signature, mot de
#     passe administrateur) : une session de staging ne vaut rien en production.
#
# Le service Cloud Run de staging est créé ensuite par staging-deploy.sh.
# Prérequis : psql (16+) et cloud-sql-proxy (présents dans Cloud Shell).

source "$(dirname "${BASH_SOURCE[0]}")/lib.sh" "$@"
banner
STAGING_SERVICE_ACCOUNT="${STAGING_SERVICE_ACCOUNT:-xeer-run-staging}"
STAGING_DB_NAME="${STAGING_DB_NAME:-xeer_staging}"
RT_USER="${STAGING_DB_RUNTIME_USER:-xeer_staging_rt}"
SETUP_USER="${STAGING_DB_SETUP_USER:-xeer_staging_setup}"
STAGING_SA_EMAIL="$STAGING_SERVICE_ACCOUNT@$PROJECT_ID.iam.gserviceaccount.com"
PORT=6545

if [[ "$STAGING_DB_NAME" == "$DB_NAME" ]]; then
  echo "STAGING_DB_NAME ne doit pas être la base de production ($DB_NAME)." >&2; exit 1
fi

step "1. Compte de service du staging"
if exists gcloud iam service-accounts describe "$STAGING_SA_EMAIL" --project="$PROJECT_ID"; then
  note "déjà présent"
else
  run gcloud iam service-accounts create "$STAGING_SERVICE_ACCOUNT" \
    --display-name="Xeer AI - staging" --project="$PROJECT_ID"
fi

step "2. Base $STAGING_DB_NAME sur l'instance $SQL_INSTANCE"
if exists gcloud sql databases describe "$STAGING_DB_NAME" --instance="$SQL_INSTANCE" --project="$PROJECT_ID"; then
  note "déjà présente"
else
  run gcloud sql databases create "$STAGING_DB_NAME" --instance="$SQL_INSTANCE" --project="$PROJECT_ID"
fi

step "3. Rôle d'exécution $RT_USER (ordinaire, propriétaire de la seule base de staging)"
if secret_exists xeer-staging-database-url; then
  note "secret xeer-staging-database-url déjà présent : rôle déjà configuré, étape sautée"
elif (( ! APPLY )); then
  note "+ gcloud sql users create $SETUP_USER  (mot de passe aléatoire, fichier temporaire)"
  note "+ cloud-sql-proxy $CONNECTION --port $PORT  (arrêté à la fin)"
  note "+ en tant que $SETUP_USER, en une transaction :"
  note "    CREATE ROLE $RT_USER LOGIN NOCREATEDB NOCREATEROLE CONNECTION LIMIT 10"
  note "    GRANT $RT_USER TO $SETUP_USER ; ALTER DATABASE $STAGING_DB_NAME OWNER TO $RT_USER"
  note "    REVOKE ALL ON DATABASE $STAGING_DB_NAME FROM PUBLIC ; GRANT CONNECT, TEMPORARY … TO $RT_USER"
  note "+ contrôle : $RT_USER se connecte à $STAGING_DB_NAME et ne peut pas se connecter à $DB_NAME"
  note "+ secret xeer-staging-database-url"
  note "+ gcloud sql users set-password $SETUP_USER  (mot de passe aléatoire, conservé nulle part)"
else
  for tool in psql cloud-sql-proxy; do
    command -v "$tool" >/dev/null || { echo "   $tool introuvable" >&2; exit 1; }
  done
  WORK="$(mktemp -d)"; chmod 700 "$WORK"
  cleanup() { [[ -n "${PROXY_PID:-}" ]] && kill "$PROXY_PID" 2>/dev/null; rm -rf "$WORK"; }
  trap cleanup EXIT

  SETUP_PASS="$(random_password)"
  VERB=create
  if [[ -n "$(gcloud sql users list --instance="$SQL_INSTANCE" --project="$PROJECT_ID" \
        --filter="name=$SETUP_USER" --format='value(name)' 2>/dev/null)" ]]; then
    VERB=set-password
  fi
  printf '%s' "$SETUP_PASS" | python3 -c 'import json, sys; print(json.dumps({"--password": sys.stdin.read()}))' \
    | run_with_flags gcloud sql users "$VERB" "$SETUP_USER" --instance="$SQL_INSTANCE" --project="$PROJECT_ID"

  cloud-sql-proxy "$CONNECTION" --port "$PORT" >"$WORK/proxy.log" 2>&1 &
  PROXY_PID=$!
  export PGHOST=127.0.0.1 PGPORT="$PORT" PGUSER="$SETUP_USER" PGPASSWORD="$SETUP_PASS" PGDATABASE="$STAGING_DB_NAME"
  for _ in $(seq 1 30); do psql -X -Atc 'select 1' >/dev/null 2>&1 && break; sleep 1; done
  psql -X -Atc 'select 1' >/dev/null || { cat "$WORK/proxy.log" >&2; echo "   Cloud SQL injoignable" >&2; exit 1; }

  RT_PASS="$(random_password)"
  psql -X -q -v ON_ERROR_STOP=1 -v rt="$RT_USER" -v setup="$SETUP_USER" -v db="$STAGING_DB_NAME" <<SQL
\set pw '$RT_PASS'
BEGIN;
SELECT NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = :'rt') AS creer \gset
\if :creer
CREATE ROLE :"rt" LOGIN NOCREATEDB NOCREATEROLE CONNECTION LIMIT 10 PASSWORD :'pw';
\else
ALTER ROLE :"rt" LOGIN NOCREATEDB NOCREATEROLE CONNECTION LIMIT 10 PASSWORD :'pw';
\endif
GRANT :"rt" TO :"setup" WITH INHERIT TRUE, SET TRUE;
ALTER DATABASE :"db" OWNER TO :"rt";
REVOKE ALL ON DATABASE :"db" FROM PUBLIC;
GRANT CONNECT, TEMPORARY ON DATABASE :"db" TO :"rt";
COMMIT;
SQL
  PGUSER="$RT_USER" PGPASSWORD="$RT_PASS" psql -X -Atc "select 1" >/dev/null \
    || { echo "   $RT_USER ne se connecte pas à $STAGING_DB_NAME : arrêt." >&2; exit 1; }
  note "$RT_USER se connecte à $STAGING_DB_NAME : OK"
  if PGUSER="$RT_USER" PGPASSWORD="$RT_PASS" PGDATABASE="$DB_NAME" psql -X -Atc "select 1" >/dev/null 2>&1; then
    note "ATTENTION : $RT_USER peut se connecter à la base de production $DB_NAME."
    note "Elle n'est pas fermée au public : lance ./deploy/gcp/harden-db.sh --apply."
  else
    note "$RT_USER ne peut pas se connecter à $DB_NAME (production) : OK"
  fi

  printf 'postgresql://%s:%s@/%s?host=/cloudsql/%s' "$RT_USER" "$RT_PASS" "$STAGING_DB_NAME" "$CONNECTION" \
    | put_secret xeer-staging-database-url
  unset RT_PASS PGPASSWORD

  # Le rôle d'installation, membre de cloudsqlsuperuser, n'a plus de raison de
  # servir : son mot de passe devient aléatoire et n'est conservé nulle part.
  random_password | python3 -c 'import json, sys; print(json.dumps({"--password": sys.stdin.read()}))' \
    | run_with_flags gcloud sql users set-password "$SETUP_USER" --instance="$SQL_INSTANCE" --project="$PROJECT_ID"
  unset SETUP_PASS
fi

step "4. Secrets propres au staging"
if secret_exists xeer-staging-secret-key; then note "xeer-staging-secret-key déjà présent"
else random_secret | put_secret xeer-staging-secret-key
fi
if secret_exists xeer-staging-admin-password; then note "xeer-staging-admin-password déjà présent"
else
  note "mot de passe administrateur du staging : généré, lisible ensuite par"
  note "  gcloud secrets versions access latest --secret=xeer-staging-admin-password"
  random_password | put_secret xeer-staging-admin-password
fi

step "5. Droits minimaux du compte de staging"
note "Secrets de staging + clé OpenAI (partagée avec la production : les appels du staging"
note "sont facturés sur le même compte OpenAI). Aucun secret de production."
for secret in xeer-staging-database-url xeer-staging-secret-key xeer-staging-admin-password xeer-openai-api-key; do
  run gcloud secrets add-iam-policy-binding "$secret" --project="$PROJECT_ID" \
    --member="serviceAccount:$STAGING_SA_EMAIL" --role=roles/secretmanager.secretAccessor --condition=None --quiet
done
run gcloud projects add-iam-policy-binding "$PROJECT_ID" \
  --member="serviceAccount:$STAGING_SA_EMAIL" --role=roles/cloudsql.client --condition=None --quiet

step "Terminé"
note "Étape suivante : ./deploy/gcp/staging-deploy.sh --apply"
