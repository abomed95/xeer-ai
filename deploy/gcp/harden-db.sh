#!/usr/bin/env bash
# Isole la base de Xeer AI sur une instance Cloud SQL PARTAGÉE avec d'autres
# applications. À lancer une fois, après first-deploy.sh.
#
#   ./deploy/gcp/harden-db.sh            # dry run : décrit les étapes
#   ./deploy/gcp/harden-db.sh --apply    # exécute
#
# Pourquoi : un utilisateur créé par `gcloud sql users create` (ici xeer_app) est
# membre de cloudsqlsuperuser, comme les utilisateurs des autres applications.
# Tous peuvent alors se connecter aux bases des autres et supprimer leur schéma
# public. Le script crée un rôle d'exécution ordinaire (xeer_rt), sans ce rôle,
# lui donne la base de Xeer, ferme cette base aux autres utilisateurs, bascule
# l'application dessus, puis rend inutilisable le mot de passe de xeer_app.
#
# Sans coupure : xeer_app garde l'accès (par appartenance à xeer_rt) jusqu'à ce
# que la nouvelle révision Cloud Run soit prête. Relançable : il reprend où il
# s'est arrêté, et ne fait rien si l'application utilise déjà xeer_rt.
#
# Prérequis : psql (16 ou plus) et cloud-sql-proxy (présents dans Cloud Shell).

source "$(dirname "${BASH_SOURCE[0]}")/lib.sh" "$@"
banner
RT_USER="${DB_RUNTIME_USER:-xeer_rt}"
# Connexions maximales du rôle : XEER_DB_POOL_SIZE (5) × instances, plus la marge
# d'un changement de révision (deux révisions actives quelques instants).
RT_CONN_LIMIT="${DB_RUNTIME_CONN_LIMIT:-15}"
PORT=6544

step "1. Outils"
for tool in psql cloud-sql-proxy python3 curl; do
  if command -v "$tool" >/dev/null; then note "$tool : $(command -v "$tool")"
  elif (( APPLY )); then echo "   $tool introuvable" >&2; exit 1
  else note "$tool : absent ici (requis en mode --apply)"; fi
done

if (( ! APPLY )); then
  step "2. Étapes qui seront exécutées"
  note "+ lecture de l'URL de connexion actuelle dans le secret xeer-database-url (jamais affichée)"
  note "+ cloud-sql-proxy $CONNECTION --port $PORT   (en arrière-plan, arrêté à la fin)"
  note "+ en tant que $DB_USER, dans la base $DB_NAME, en une transaction :"
  note "    CREATE ROLE $RT_USER LOGIN NOCREATEDB NOCREATEROLE CONNECTION LIMIT $RT_CONN_LIMIT  (mot de passe généré)"
  note "    GRANT $RT_USER TO $DB_USER                  (l'application actuelle continue de marcher)"
  note "    ALTER DATABASE $DB_NAME OWNER TO $RT_USER ; ALTER SCHEMA public OWNER TO $RT_USER"
  note "    REASSIGN OWNED BY $DB_USER TO $RT_USER      (tables et séquences de Xeer)"
  note "    REVOKE ALL ON DATABASE $DB_NAME FROM PUBLIC ; GRANT CONNECT, TEMPORARY … TO $RT_USER"
  note "+ nouvelle version du secret xeer-database-url avec $RT_USER"
  note "+ gcloud run services update $SERVICE --update-secrets=DATABASE_URL=xeer-database-url:latest"
  note "+ contrôle de /api/health/ready et /api/health"
  note "+ gcloud sql users set-password $DB_USER  (mot de passe aléatoire, conservé nulle part)"
  note "+ désactivation des anciennes versions du secret xeer-database-url"
  note "Aucune autre base de l'instance $SQL_INSTANCE n'est modifiée."
  exit 0
fi

WORK="$(mktemp -d)"; chmod 700 "$WORK"
cleanup() { [[ -n "${PROXY_PID:-}" ]] && kill "$PROXY_PID" 2>/dev/null; rm -rf "$WORK"; }
trap cleanup EXIT

# Décompose une URL postgresql://user:pass@/db?host=… en trois lignes.
parse_url() {
  python3 -c '
import sys, urllib.parse as u
p = u.urlsplit(sys.stdin.read().strip())
print(u.unquote(p.username or "")); print(u.unquote(p.password or "")); print(p.path.lstrip("/"))'
}

step "2. Connexion actuelle de l'application"
{ read -r CUR_USER; read -r CUR_PASS; read -r CUR_DB; } < <(
  gcloud secrets versions access latest --secret=xeer-database-url --project="$PROJECT_ID" | parse_url)
note "utilisateur : $CUR_USER, base : $CUR_DB"
if [[ "$CUR_DB" != "$DB_NAME" ]]; then
  echo "   Le secret vise la base « $CUR_DB », config.env dit « $DB_NAME » : arrêt." >&2; exit 1
fi
ALREADY=0
if [[ "$CUR_USER" == "$RT_USER" ]]; then
  ALREADY=1
  note "L'application utilise déjà $RT_USER : base déjà isolée, on passe au nettoyage."
elif [[ "$CUR_USER" != "$DB_USER" ]]; then
  echo "   Utilisateur inattendu « $CUR_USER » (attendu : $DB_USER) : arrêt." >&2; exit 1
fi

if (( ! ALREADY )); then
  cloud-sql-proxy "$CONNECTION" --port "$PORT" >"$WORK/proxy.log" 2>&1 &
  PROXY_PID=$!
  # Identifiants par variables d'environnement : rien dans `ps`.
  export PGHOST=127.0.0.1 PGPORT="$PORT" PGUSER="$CUR_USER" PGPASSWORD="$CUR_PASS" PGDATABASE="$DB_NAME"
  for _ in $(seq 1 30); do psql -X -Atc 'select 1' >/dev/null 2>&1 && break; sleep 1; done
  psql -X -Atc 'select 1' >/dev/null || { cat "$WORK/proxy.log" >&2; echo "   Cloud SQL injoignable" >&2; exit 1; }

  step "3. Contrôles avant modification"
  owner_ok="$(psql -X -Atc "select pg_has_role(current_user, datdba, 'USAGE') from pg_database where datname = current_database()")"
  if [[ "$owner_ok" != "t" ]]; then
    echo "   $CUR_USER n'agit pas en propriétaire de la base $DB_NAME : arrêt, rien n'a été modifié." >&2; exit 1
  fi
  note "$CUR_USER peut transférer la base $DB_NAME : OK"

  step "4. Rôle $RT_USER et transfert de la base (une seule transaction)"
  RT_PASS="$(random_password)"
  # Le mot de passe passe par l'entrée standard de psql, jamais en argument.
  psql -X -q -v ON_ERROR_STOP=1 -v rt="$RT_USER" -v app="$DB_USER" -v db="$DB_NAME" -v lim="$RT_CONN_LIMIT" <<SQL
\set pw '$RT_PASS'
BEGIN;
SELECT NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = :'rt') AS creer \gset
\if :creer
CREATE ROLE :"rt" LOGIN NOCREATEDB NOCREATEROLE CONNECTION LIMIT :lim PASSWORD :'pw';
\else
ALTER ROLE :"rt" LOGIN NOCREATEDB NOCREATEROLE CONNECTION LIMIT :lim PASSWORD :'pw';
\endif
GRANT :"rt" TO :"app" WITH INHERIT TRUE, SET TRUE;
ALTER DATABASE :"db" OWNER TO :"rt";
ALTER SCHEMA public OWNER TO :"rt";
REASSIGN OWNED BY :"app" TO :"rt";
REVOKE ALL ON DATABASE :"db" FROM PUBLIC;
GRANT CONNECT, TEMPORARY ON DATABASE :"db" TO :"rt";
COMMIT;
SQL
  note "base $DB_NAME, schéma public et tables : propriété de $RT_USER"

  # Le nouveau rôle doit pouvoir se connecter et lire avant qu'on y bascule l'application.
  PGUSER="$RT_USER" PGPASSWORD="$RT_PASS" psql -X -Atc "select count(*) from users" >/dev/null \
    || { echo "   $RT_USER ne lit pas la table users : application NON basculée." >&2; exit 1; }
  note "$RT_USER se connecte et lit la base : OK"

  step "5. Secret xeer-database-url"
  printf 'postgresql://%s:%s@/%s?host=/cloudsql/%s' "$RT_USER" "$RT_PASS" "$DB_NAME" "$CONNECTION" \
    | put_secret xeer-database-url
  unset RT_PASS PGPASSWORD
fi

step "6. Bascule de l'application"
# Nouvelle révision : elle lit la dernière version du secret. Si elle n'est pas
# prête, Cloud Run laisse le trafic sur l'ancienne, qui fonctionne toujours.
run gcloud run services update "$SERVICE" --project="$PROJECT_ID" --region="$REGION" \
  --update-secrets=DATABASE_URL=xeer-database-url:latest
URL="$(gcloud run services describe "$SERVICE" --project="$PROJECT_ID" --region="$REGION" --format='value(status.url)')"
curl --fail --silent --show-error --max-time 60 "$URL/api/health/ready"; echo
HEALTH="$(curl --fail --silent --max-time 30 "$URL/api/health")"
grep -q '"database":"postgresql"' <<<"$HEALTH" \
  || { echo "   /api/health ne confirme pas PostgreSQL : $DB_USER NON désactivé." >&2; exit 1; }
note "application prête avec $RT_USER"

step "7. Mise hors service de $DB_USER"
# Mot de passe aléatoire, conservé nulle part : les anciennes versions du secret
# (qui contiennent l'ancien) ne permettent plus de se connecter.
printf '%s' "$(random_password)" | python3 -c 'import json, sys; print(json.dumps({"--password": sys.stdin.read()}))' \
  | run_with_flags gcloud sql users set-password "$DB_USER" --instance="$SQL_INSTANCE" --project="$PROJECT_ID"
LATEST="$(gcloud secrets versions list xeer-database-url --project="$PROJECT_ID" \
  --filter='state=ENABLED' --sort-by='~createTime' --format='value(name)' | head -1)"
for v in $(gcloud secrets versions list xeer-database-url --project="$PROJECT_ID" \
    --filter='state=ENABLED' --format='value(name)'); do
  [[ "$v" == "$LATEST" ]] && continue
  run gcloud secrets versions disable "$v" --secret=xeer-database-url --project="$PROJECT_ID" --quiet
done

step "Terminé"
note "Xeer se connecte avec $RT_USER : ni cloudsqlsuperuser, ni création de rôle ou de base,"
note "$RT_CONN_LIMIT connexions au plus. Les utilisateurs des autres applications ne peuvent plus"
note "se connecter à la base $DB_NAME. Les autres bases de $SQL_INSTANCE n'ont pas été modifiées."
note "Avant d'augmenter MAX_INSTANCES, relève la limite de connexions : voir DEPLOY.md §11."
