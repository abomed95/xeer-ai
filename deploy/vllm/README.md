# Serveur LLM du moteur Droit : vLLM + Qwen

Un service **séparé** de l'application, qui expose l'API compatible OpenAI. L'application l'appelle via
`app/llm/provider.py` (`OpenAICompatibleProvider`). La même image sert sur Cloud Run (GPU NVIDIA L4) et sur
site, par exemple chez un client bancaire qui refuse que ses données sortent de son réseau.

```
application (Cloud Run, xeer-run)
   │  X-Serverless-Authorization: jeton d'identité Google   → contrôlé par Cloud Run (IAM)
   │  Authorization: clé vLLM (Secret Manager)              → contrôlée par vLLM (/v1 seulement)
   ▼
xeer-llm (Cloud Run privé, 1 × L4, europe-west1) ── lit en lecture seule ──▶ gs://<projet>-xeer-models
```

Le moteur Xeer n'est **pas concerné** : il reste sur OpenAI (`LLM_PROVIDER_XEER=current`), son appel vivant
dans `app/services/rag.py`, qu'on ne modifie pas.

## Fichiers

| Fichier | Rôle |
|---|---|
| `Dockerfile` | `vllm/vllm-openai:v0.35.0`, figé par empreinte sha256, sans télémétrie |
| `entrypoint.sh` | lance `vllm serve` depuis des variables d'environnement (`MODEL_PATH` ou `MODEL_ID`, etc.) |
| `upload-model.sh` | copie les poids Hugging Face dans le bucket via Cloud Build (rien ne passe par ton poste) |
| `deploy.sh` | bucket, compte de service, clé d'API, image, service Cloud Run GPU, droits d'appel |

Ce qui a été vérifié dans le code source de vLLM 0.35.0 :
- la clé d'API (`--api-key` ou la variable `VLLM_API_KEY`) n'est contrôlée que sur `/v1` ; `/health` reste
  libre et sert de sonde de démarrage ;
- `chat_template_kwargs.enable_thinking` est transmis au gabarit ;
- le contenu des requêtes n'est pas journalisé par défaut (`enable_log_requests = False`) ;
- `VLLM_NO_USAGE_STATS` et `VLLM_DO_NOT_TRACK` coupent les statistiques d'usage.

## Ordre de déploiement

```bash
./deploy/vllm/deploy.sh                  # dry run : lis les commandes
./deploy/vllm/deploy.sh --apply          # s'arrête après le bucket si le modèle n'y est pas encore
./deploy/vllm/upload-model.sh --apply    # copie des poids (environ 10 Go pour le modèle par défaut)
./deploy/vllm/deploy.sh --apply          # image, service, droits ; affiche la config de l'application
```

Avant le premier `--apply`, vérifie :
1. **Disponibilité des L4 dans `europe-west1`.** La documentation Cloud Run la liste pour cette région, mais
   les versions de la page ne concordent pas toutes ([GPU pour les services Cloud Run][gpu-doc]). Confirme
   sur la page à jour ou dans la console.
2. **Quota GPU du projet.** Console → IAM et administration → Quotas, « Total Nvidia L4 GPU allocation
   without zonal redundancy », région `europe-west1`. Le script désactive la redondance zonale, dont le
   quota est plus difficile à obtenir.
3. **Configuration minimale imposée par la L4 :** 4 vCPU et 16 Gio. Le script prend 8 vCPU et 32 Gio, la
   configuration recommandée par Google, et le CPU toujours alloué, qu'exige un GPU.

Le script **ne modifie pas** le service de l'application : il affiche la commande à appliquer, au staging
d'abord. Tant que le moteur Droit (phase 3) n'existe pas, rien ne l'appelle.

## Modèles candidats

Tailles relevées sur Hugging Face le 2026-12-21 (fichiers `.safetensors` et `config.json`). Une L4 offre
24 Go de VRAM ; avec `GPU_MEMORY_UTILIZATION=0.90`, vLLM s'en réserve environ 21,6 Go pour les poids, le
cache KV et ses tampons.

Cache KV par token = 2 × couches × têtes KV × dimension de tête × 2 octets (cache en BF16), calculé depuis le
`config.json` de chaque modèle.

| Modèle | Paramètres | Poids | Cache KV, 16 384 tokens | Sur une L4 |
|---|---|---|---|---|
| **`Qwen/Qwen3-8B-FP8`** (défaut) | 8,2 Md | 9,4 Go | 2,4 Go (144 Ko/token) | oui, marge confortable ; FP8 pris en charge par la L4 |
| `Qwen/Qwen3-8B-AWQ` | 8,2 Md | 6,1 Go | 2,4 Go | oui ; quantification 4 bits, qualité à comparer |
| `Qwen/Qwen3-14B-AWQ` | 14,8 Md | 10,0 Go | 2,7 Go (160 Ko/token) | oui ; plus gros modèle raisonnable, qualité à évaluer |
| `Qwen/Qwen3-14B-FP8` | 14,8 Md | 16,3 Go | 2,7 Go | juste : réduire `LLM_MAX_MODEL_LEN`, puis tester |
| `Qwen/Qwen3-8B` (BF16) | 8,2 Md | 16,4 Go | 2,4 Go | juste ; aucun gain attendu sur la version FP8 |
| `Qwen/Qwen3.5-9B` | 9,7 Md | 19,3 Go | — | non : multimodal (poids de vision inutiles ici), trop serré |
| `Qwen/Qwen3.5-35B-A3B-GPTQ-Int4` | 36,0 Md | 24,4 Go | — | non |
| `Qwen/Qwen3.5-27B-GPTQ-Int4` | 27,8 Md | 30,2 Go | — | non |

Tous ces modèles sont sous licence Apache-2.0 et en accès libre (pas de jeton Hugging Face).

À vérifier au moment du déploiement, ces chiffres pouvant changer :
- **la fiche du modèle**, pour les versions recommandées de vLLM et les paramètres d'échantillonnage ;
- **la mémoire réellement disponible** pour le cache KV, que vLLM affiche dans les journaux au démarrage.
  S'il refuse de démarrer, baisser `LLM_MAX_MODEL_LEN` ;
- **la qualité en français juridique et en arabe**, qui n'est pas évaluée ici. Le jeu d'évaluation de la
  phase 3 (`tests/eval/law_eval.jsonl`) servira à départager le 8B et le 14B ;
- **pour un modèle Qwen3.5 ou 3.6** (multimodal), que le gabarit gère `enable_thinking`. Sinon,
  `VLLM_THINKING_SUPPORTED=0` côté application.

Changer de modèle : `LLM_MODEL_ID=…` dans `deploy/gcp/config.env`, puis `upload-model.sh --apply` et
`deploy.sh --apply`. Côté application, `VLLM_MODEL` doit valoir exactement ce nom (le nom servi).

## Mode « thinking »

Qwen3 peut écrire un raisonnement `<think>…</think>` avant sa réponse. Pour le RAG, il est **coupé**
(`enable_thinking: false` envoyé à chaque requête) : il coûte des tokens et de la latence, et ce texte n'est
pas sourcé. Il reste activable pour la synthèse du mode comparatif (`LLM_THINKING_COMPARISON=1`). Dans tous
les cas, l'application retire un éventuel bloc `<think>` avant de répondre, y compris en flux.

## Démarrage à froid (`LLM_MIN_INSTANCES=0`) et coût fixe (`LLM_MIN_INSTANCES=1`)

**Non mesuré** (aucun accès au projet GCP depuis cette session). Un démarrage enchaîne : allocation d'une
instance GPU, démarrage du conteneur (image de plusieurs Go), lecture des poids depuis Cloud Storage (environ
10 Go pour le modèle par défaut), initialisation de vLLM (profilage de la mémoire, graphes CUDA). Attends-toi
à plusieurs minutes. La sonde de démarrage laisse jusqu'à 8 minutes (60 s, puis 42 essais toutes les
10 s) ; mesure le temps réel dans les journaux du service et ajuste.

Conséquences avec `min-instances=0` :
- la première question après une période calme dépasse `VLLM_TIMEOUT` (60 s) ;
- **avec `LLM_FALLBACK_LAW=current`**, elle part chez OpenAI, et la bascule est journalisée. Les extraits de
  loi et la question quittent alors l'infrastructure : acceptable pour le corpus public, **pas** pour des
  documents d'organisation (phase 6) ;
- **sans secours**, l'utilisateur reçoit une erreur 503 et doit réessayer.

Avec `min-instances=1`, le service est toujours prêt, mais l'instance (GPU, 8 vCPU, 32 Gio) est facturée en
continu, soit environ 730 h par mois, au tarif « instance » de Cloud Run GPU. Je ne donne pas de montant :
les tarifs changent et dépendent de la région. Calcule-le sur la [page de tarifs Cloud Run][pricing] (lignes
GPU L4 « sans redondance zonale », vCPU et mémoire, `europe-west1`) ou avec le simulateur de coûts Google
Cloud. Compromis courant : `min-instances=1` aux heures ouvrées seulement (modifiable par
`gcloud run services update --min-instances`).

### Décision retenue (phase 2)

**`LLM_MIN_INSTANCES=0`**, valeur par défaut de `deploy.sh` et de `config.env.example`, jusqu'à l'ouverture
du moteur Droit aux utilisateurs.

- Pourquoi : en phases 2 et 3, le serveur ne sert qu'au staging et aux tests de qualité. Un GPU facturé en
  continu pour un trafic quasi nul n'a pas de sens, et les minutes de démarrage à froid sont acceptables
  pour des tests.
- Secours : `LLM_FALLBACK_LAW` reste vide pendant ces tests. Sinon, une réponse servie par OpenAI pourrait
  être prise à tort pour une réponse de Qwen dans l'évaluation de qualité.
- À revoir avant l'ouverture publique du moteur Droit : passer à `min-instances=1` aux heures ouvrées, ou
  garder 0 avec `LLM_FALLBACK_LAW=current` (corpus public uniquement). La décision se prendra sur le temps
  de démarrage à froid mesuré et le coût réel, pas avant.

## Déploiement sur site (banques, réseau fermé)

Même image, aucun accès Internet nécessaire à l'exécution.

Prérequis sur le serveur :
- GPU NVIDIA avec au moins 24 Go de VRAM pour le modèle par défaut ;
- pilote NVIDIA, Docker et NVIDIA Container Toolkit (`docker run --gpus all` doit fonctionner) ;
- 30 Go de disque pour l'image, plus la taille des poids.

1. **Poids.** Sur une machine connectée : `hf download Qwen/Qwen3-8B-FP8 --local-dir Qwen3-8B-FP8`, ou
   récupération depuis le bucket. Puis transfert vers `/srv/models/Qwen/Qwen3-8B-FP8` avec une liste de
   sommes SHA-256 vérifiée à l'arrivée.
2. **Image.** `docker build -t xeer-vllm:v0.35.0 deploy/vllm`, puis `docker save | gzip` et `docker load`
   si le serveur n'a pas accès au registre.
3. **Clé d'API**, dans un fichier lisible par root seul (`chmod 600 /etc/xeer/llm.env`) :
   `VLLM_API_KEY=<valeur aléatoire longue>`.
4. **Lancement :**
   ```bash
   docker run -d --name xeer-llm --restart unless-stopped --gpus all --ipc=host \
     -p 127.0.0.1:8080:8080 \
     -v /srv/models:/models:ro \
     --env-file /etc/xeer/llm.env \
     -e MODEL_ID=Qwen/Qwen3-8B-FP8 -e MODEL_PATH=/models/Qwen/Qwen3-8B-FP8 \
     -e MAX_MODEL_LEN=16384 \
     xeer-vllm:v0.35.0
   ```
   Avec `MODEL_PATH`, le conteneur passe en mode hors ligne (`HF_HUB_OFFLINE=1`).
   Ne l'expose pas au-delà de `127.0.0.1` sans proxy inverse TLS : vLLM sert en HTTP simple.
5. **Application :**
   ```
   LLM_PROVIDER_LAW=vllm
   VLLM_BASE_URL=https://llm.interne.banque/v1     # ou http://127.0.0.1:8080/v1 sur le même hôte
   VLLM_AUTH=api_key
   VLLM_API_KEY=<même valeur>
   VLLM_MODEL=Qwen/Qwen3-8B-FP8
   LLM_FALLBACK_LAW=                                # VIDE : aucune donnée ne sort du réseau
   ```
6. **Vérification :** `curl http://127.0.0.1:8080/health`, puis
   `curl -H "Authorization: Bearer $VLLM_API_KEY" http://127.0.0.1:8080/v1/models`.

## Tests

`tests/test_llm_provider.py` fait tourner un faux serveur compatible OpenAI, en local et sans GPU, interrogé
par le vrai SDK. Il couvre les paramètres envoyés, le mode « thinking », le flux, les délais, les erreurs
5xx, 429 et 4xx, la bascule journalisée, et le jeton d'identité Google dans `X-Serverless-Authorization`.
Aucun test n'appelle de GPU en CI. L'image elle-même **n'a pas été construite** dans cette session : seul le
script `entrypoint.sh` a été exécuté, avec un faux binaire `vllm`.

[gpu-doc]: https://docs.cloud.google.com/run/docs/configuring/services/gpu
[pricing]: https://cloud.google.com/run/pricing
