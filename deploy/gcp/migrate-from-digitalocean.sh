#!/usr/bin/env bash
# Copie les données de production (comptes, paiements, conversations, devis) de la
# base DigitalOcean vers Cloud SQL. À lancer AVANT first-deploy.sh.
#
#   ./deploy/gcp/migrate-from-digitalocean.sh            # dry run
#   ./deploy/gcp/migrate-from-digitalocean.sh --apply
#   DO_DATABASE_URL=… ./deploy/gcp/migrate-from-digitalocean.sh --apply   # sans saisie
#
# Prérequis : setup.sh --apply terminé ; pg_dump, pg_restore et psql (version 16 ou
# plus) et cloud-sql-proxy installés (présents dans Cloud Shell).
# Refuse d'écrire dans une base Cloud SQL qui contient déjà des comptes.

source "$(dirname "${BASH_SOURCE[0]}")/lib.sh" "$@"
banner
TABLES=(users payments conversations messages questions_log org_leads)
PORT=6543

step "1. Outils"
for tool in pg_dump pg_restore psql cloud-sql-proxy; do
  if command -v "$tool" >/dev/null; then note "$tool : $(command -v "$tool")"
  elif (( APPLY )); then echo "   $tool introuvable" >&2; exit 1
  else note "$tool : absent ici (requis en mode --apply)"; fi
done

if (( ! APPLY )); then
  step "2. Étapes qui seront exécutées"
  note "+ lecture au clavier de l'URL PostgreSQL DigitalOcean (non affichée)"
  note "+ lecture du mot de passe Cloud SQL dans le secret xeer-database-url"
  note "+ cloud-sql-proxy $CONNECTION --port $PORT   (en arrière-plan, arrêté à la fin)"
  note "+ contrôle : la base Cloud SQL ne doit contenir aucun compte"
  note "+ pg_dump --format=custom --no-owner --no-privileges <DigitalOcean> > copie temporaire (droits 600)"
  note "+ pg_restore --no-owner --no-privileges --exit-on-error --dbname <Cloud SQL>"
  note "+ comparaison du nombre de lignes : ${TABLES[*]}"
  note "+ suppression de la copie temporaire (elle contient des données personnelles)"
  exit 0
fi

WORK="$(mktemp -d)"; chmod 700 "$WORK"
cleanup() { [[ -n "${PROXY_PID:-}" ]] && kill "$PROXY_PID" 2>/dev/null; rm -rf "$WORK"; }
trap cleanup EXIT

step "2. Connexions"
# Variable d'environnement acceptée (jamais un argument : visible dans `ps`), sinon saisie masquée.
SRC_URL="${DO_DATABASE_URL:-}"
if [[ -z "$SRC_URL" ]]; then
  read -rsp "   URL PostgreSQL DigitalOcean (postgresql://…?sslmode=require) : " SRC_URL </dev/tty; echo
fi
TARGET_URL="$(gcloud secrets versions access latest --secret=xeer-database-url --project="$PROJECT_ID" \
  | python3 -c "import sys, re; u=sys.stdin.read(); print(re.sub(r'@/([^?]+)\?host=.*$', r'@127.0.0.1:$PORT/\1', u), end='')")"
cloud-sql-proxy "$CONNECTION" --port "$PORT" >"$WORK/proxy.log" 2>&1 &
PROXY_PID=$!
for _ in $(seq 1 30); do psql "$TARGET_URL" -Atc 'select 1' >/dev/null 2>&1 && break; sleep 1; done
psql "$TARGET_URL" -Atc 'select 1' >/dev/null || { cat "$WORK/proxy.log" >&2; echo "   Cloud SQL injoignable" >&2; exit 1; }

step "3. La base cible doit être vide"
existing="$(psql "$TARGET_URL" -Atc "select count(*) from users" 2>/dev/null || echo 0)"
if [[ "$existing" != "0" ]]; then
  echo "   La base Cloud SQL contient déjà $existing compte(s) : migration refusée pour ne rien écraser." >&2
  exit 1
fi

step "4. Copie"
pg_dump "$SRC_URL" --format=custom --no-owner --no-privileges --file="$WORK/xeer.dump"
chmod 600 "$WORK/xeer.dump"
pg_restore --no-owner --no-privileges --exit-on-error --dbname="$TARGET_URL" "$WORK/xeer.dump"

step "5. Contrôle : mêmes volumes des deux côtés"
status=0
for table in "${TABLES[@]}"; do
  src="$(psql "$SRC_URL" -Atc "select count(*) from $table")"
  dst="$(psql "$TARGET_URL" -Atc "select count(*) from $table")"
  printf '   %-15s DigitalOcean %6s   Cloud SQL %6s %s\n' "$table" "$src" "$dst" "$([[ $src == "$dst" ]] && echo ✓ || echo '✗')"
  [[ "$src" == "$dst" ]] || status=1
done
(( status == 0 )) || { echo "   Écart détecté : ne bascule pas avant d'avoir compris pourquoi." >&2; exit 1; }
note "Migration terminée. Pense à couper les écritures côté DigitalOcean pendant la bascule."
