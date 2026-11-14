# Fonctions communes aux scripts de déploiement (chargé par `source`).
#
# Mode par défaut : DRY RUN. Les commandes sont AFFICHÉES, rien n'est créé ni
# facturé. Ajouter --apply pour les exécuter réellement.

set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$HERE/../.." && pwd)"
APPLY=0
for arg in "$@"; do
  case "$arg" in
    --apply) APPLY=1 ;;
    -h|--help) sed -n '2,/^$/p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
  esac
done

if [[ ! -f "$HERE/config.env" ]]; then
  echo "config.env absent : copier deploy/gcp/config.env.example en deploy/gcp/config.env puis l'adapter." >&2
  exit 1
fi
# shellcheck source=/dev/null
source "$HERE/config.env"
if [[ "${PROJECT_ID:-}" == "ton-projet-gcp" || -z "${PROJECT_ID:-}" ]]; then
  echo "Renseigne PROJECT_ID dans deploy/gcp/config.env." >&2
  exit 1
fi

IMAGE_BASE="$REGION-docker.pkg.dev/$PROJECT_ID/$REPOSITORY/api"
SA_EMAIL="$SERVICE_ACCOUNT@$PROJECT_ID.iam.gserviceaccount.com"
CONNECTION="$PROJECT_ID:$REGION:$SQL_INSTANCE"

step() { printf '\n\033[1m== %s\033[0m\n' "$*"; }
note() { printf '   %s\n' "$*"; }

# Exécute la commande, ou l'affiche en mode dry run.
run() {
  if (( APPLY )); then
    "$@"
  else
    printf '   +'; printf ' %q' "$@"; printf '\n'
  fi
}

# Comme run, mais certains drapeaux (mots de passe, jetons) sont lus sur l'entrée
# standard au format YAML/JSON et passés par un fichier temporaire lisible par
# toi seul, supprimé aussitôt : ils n'apparaissent ni dans `ps`, ni à l'écran.
run_with_flags() {
  if (( ! APPLY )); then
    cat >/dev/null
    printf '   +'; printf ' %q' "$@"; printf ' --flags-file=<fichier temporaire, non affiché>\n'
    return
  fi
  local file rc=0
  file="$(umask 077 && mktemp)"
  cat >"$file"
  "$@" --flags-file="$file" || rc=$?
  rm -f "$file"
  return "$rc"
}

# Vrai si la ressource existe (commande `describe` silencieuse). Toujours faux
# en dry run : aucune requête n'est envoyée, la commande de création est affichée.
exists() {
  (( APPLY )) || return 1
  "$@" >/dev/null 2>&1
}

# Crée ou met à jour un secret avec une valeur lue sur l'entrée standard.
# La valeur ne passe jamais en argument (visible dans `ps` et l'historique).
put_secret() {
  local name="$1"
  if (( ! APPLY )); then
    note "+ secret $name : valeur fournie sur l'entrée standard, jamais affichée"
    cat >/dev/null
    return
  fi
  if gcloud secrets describe "$name" --project="$PROJECT_ID" >/dev/null 2>&1; then
    gcloud secrets versions add "$name" --project="$PROJECT_ID" --data-file=- >/dev/null
  else
    gcloud secrets create "$name" --project="$PROJECT_ID" --replication-policy=automatic --data-file=- >/dev/null
  fi
  note "secret $name enregistré"
}

secret_exists() { exists gcloud secrets describe "$1" --project="$PROJECT_ID"; }

# Lecture masquée au clavier (rien n'apparaît à l'écran ni dans l'historique).
ask_secret() {
  local prompt="$1" value
  if (( ! APPLY )); then printf 'valeur-fictive-dry-run'; return; fi
  read -rsp "   $prompt : " value </dev/tty; printf '\n' >/dev/tty
  printf '%s' "$value"
}

random_secret() { python3 -c "import secrets; print(secrets.token_urlsafe(48), end='')"; }
# Lettres et chiffres seulement : pas d'encodage URL dans DATABASE_URL.
random_password() { python3 -c "import secrets, string; a=string.ascii_letters+string.digits; print(''.join(secrets.choice(a) for _ in range(32)), end='')"; }

banner() {
  if (( APPLY )); then
    printf '\033[1mMode EXÉCUTION — projet %s, région %s.\033[0m\n' "$PROJECT_ID" "$REGION"
  else
    printf '\033[1mMode DRY RUN — rien ne sera créé ni facturé. Relancer avec --apply pour exécuter.\033[0m\n'
  fi
}
