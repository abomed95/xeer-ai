#!/usr/bin/env bash
# Installe l'extension PostgreSQL « vector » (pgvector) dans la base de Xeer AI,
# préalable au moteur Droit de Djibouti (migration 0003_law_corpus).
#
#   ./deploy/gcp/enable-pgvector.sh                          # dry run, staging
#   ./deploy/gcp/enable-pgvector.sh --apply                  # staging
#   ./deploy/gcp/enable-pgvector.sh --apply --target=prod    # production, APRÈS le staging
#
# Pourquoi un script à part : pgvector n'est pas une extension « trusted ».
# Sur Cloud SQL, seul un membre de cloudsqlsuperuser peut la créer ; le rôle
# d'exécution de l'application (xeer_rt, ordinaire depuis harden-db.sh) ne le
# peut pas. Sans l'extension, la révision candidate échoue au démarrage sur la
# migration 0003 (le trafic reste sur l'ancienne révision, rien n'est cassé).
#
# Comment : le mot de passe de l'utilisateur d'administration de la base
# (production : DB_USER, staging : xeer_staging_setup) reçoit une valeur
# aléatoire temporaire, l'extension est créée, puis le mot de passe redevient
# aléatoire et n'est conservé nulle part (comme dans harden-db.sh).
# Seule l'instruction CREATE EXTENSION IF NOT EXISTS vector est exécutée :
# aucune table, aucune donnée n'est modifiée. Relançable sans effet.
#
# Prérequis : psql et cloud-sql-proxy (présents dans Cloud Shell).
source "$(dirname "${BASH_SOURCE[0]}")/lib.sh" "$@"
banner

TARGET=staging
for arg in "$@"; do
  case "$arg" in --target=*) TARGET="${arg#--target=}" ;; esac
done
case "$TARGET" in
  prod)    TARGET_DB="$DB_NAME"; ADMIN_USER="$DB_USER" ;;
  staging) TARGET_DB="${STAGING_DB_NAME:-xeer_staging}"; ADMIN_USER="${STAGING_DB_SETUP_USER:-xeer_staging_setup}" ;;
  *) echo "--target=staging ou --target=prod" >&2; exit 1 ;;
esac
PORT=6545

step "Cible : $TARGET (base $TARGET_DB, instance $SQL_INSTANCE)"
if (( ! APPLY )); then
  note "+ gcloud sql users set-password $ADMIN_USER   (mot de passe aléatoire temporaire, jamais affiché)"
  note "+ cloud-sql-proxy $CONNECTION --port $PORT   (arrêté à la fin)"
  note "+ en tant que $ADMIN_USER, dans $TARGET_DB :"
  note "    contrôle : 'vector' figure dans pg_available_extensions"
  note "    CREATE EXTENSION IF NOT EXISTS vector ; SELECT extversion"
  note "+ gcloud sql users set-password $ADMIN_USER   (nouveau mot de passe aléatoire, conservé nulle part)"
  note "Aucune table ni donnée modifiée. Ordre conseillé : staging, test, puis --target=prod."
  exit 0
fi

for tool in psql cloud-sql-proxy python3; do
  command -v "$tool" >/dev/null || { echo "   $tool introuvable" >&2; exit 1; }
done
WORK="$(mktemp -d)"; chmod 700 "$WORK"
set_random_password() {
  random_password | python3 -c 'import json, sys; print(json.dumps({"--password": sys.stdin.read()}))' \
    | run_with_flags gcloud sql users set-password "$ADMIN_USER" --instance="$SQL_INSTANCE" --project="$PROJECT_ID"
}
cleanup() {
  [[ -n "${PROXY_PID:-}" ]] && kill "$PROXY_PID" 2>/dev/null
  # Toujours, même en cas d'échec : le mot de passe temporaire ne survit pas.
  if [[ -n "${ADMIN_PASS:-}" ]]; then set_random_password || echo "   ATTENTION : relancer le script pour invalider le mot de passe de $ADMIN_USER" >&2; fi
  rm -rf "$WORK"
}
trap cleanup EXIT

ADMIN_PASS="$(random_password)"
printf '%s' "$ADMIN_PASS" | python3 -c 'import json, sys; print(json.dumps({"--password": sys.stdin.read()}))' \
  | run_with_flags gcloud sql users set-password "$ADMIN_USER" --instance="$SQL_INSTANCE" --project="$PROJECT_ID"

cloud-sql-proxy "$CONNECTION" --port "$PORT" >"$WORK/proxy.log" 2>&1 &
PROXY_PID=$!
export PGHOST=127.0.0.1 PGPORT="$PORT" PGUSER="$ADMIN_USER" PGPASSWORD="$ADMIN_PASS" PGDATABASE="$TARGET_DB"
for _ in $(seq 1 30); do psql -X -Atc 'select 1' >/dev/null 2>&1 && break; sleep 1; done
psql -X -Atc 'select 1' >/dev/null || { cat "$WORK/proxy.log" >&2; echo "   Cloud SQL injoignable" >&2; exit 1; }

available="$(psql -X -Atc "select default_version from pg_available_extensions where name = 'vector'")"
if [[ -z "$available" ]]; then
  echo "   pgvector n'est pas proposé par cette instance (version de PostgreSQL ou maintenance à vérifier)." >&2
  exit 1
fi
note "pgvector disponible (version par défaut $available)"
psql -X -q -v ON_ERROR_STOP=1 -c "CREATE EXTENSION IF NOT EXISTS vector"
note "extension installée : version $(psql -X -Atc "select extversion from pg_extension where extname = 'vector'")"
unset PGPASSWORD
step "Terminé. Le mot de passe de $ADMIN_USER redevient aléatoire."
