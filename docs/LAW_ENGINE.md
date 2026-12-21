# Moteur Droit de Djibouti (phases 3 et 4, pilote)

Périmètre pilote : **Constitution et Code du travail**, rien d'autre dans cette phase.
Le moteur est **désactivé par défaut** (`LAW_ENGINE_ENABLED=0`) : la production ne change pas tant
qu'il n'est pas activé.

## Architecture

```
PDF déposé par un admin ──▶ python -m app.ingest.law ingest … ──▶ tables legal_* (pending_review)
                                                                         │ validate, publish (CLI, tracés)
Question ─▶ POST /api/law/chat ─▶ chat_flow (quota, conversation « law ») ─▶ LawEngine
   LawEngine : langue (somali → réorientation) ─▶ hybrid_search ─▶ seuil ─▶ LLM (registre « law »)
             ─▶ source_validator (1 régénération, puis retrait, puis réponse prudente) ─▶ références
```

| Brique | Fichier |
|---|---|
| Schéma (PostgreSQL + pgvector) | `app/migrations/versions/0003_law_corpus.py` |
| Ingestion (CLI) | `app/ingest/law.py`, `law_parser.py`, `pdf.py` |
| Écritures et cycle de validation | `app/rag/law_store.py` |
| Embeddings, reranker | `app/rag/embeddings.py`, `reranker.py` |
| Recherche hybride | `app/rag/hybrid_search.py` |
| Citations, contrôle des sources | `app/rag/citations.py`, `source_validator.py` |
| Moteur | `app/engines/law_engine.py` |
| Route | `POST /api/law/chat` (`app/routers/engines.py`) |
| Évaluation | `tests/eval/law_eval.jsonl`, `scripts/eval_law.py` |

**Isolation.** Le moteur ne lit que les tables `legal_*` (corpus `djibouti_law`). Il n'importe ni
ChromaDB ni le pipeline Xeer : seule `detect_language`, une fonction pure, est réutilisée. Un test
vérifie par analyse du code (AST) qu'aucun module de la chaîne Droit n'importe `chromadb`, le module `rag`
ou le nom de la collection Xeer. Il vérifie aussi que la chaîne Xeer ne mentionne aucune table `legal_`.

## Données

- `legal_documents` : un texte (Constitution, Code du travail…) avec ses métadonnées (référence
  officielle, autorité, dates, statut juridique, `organization_id` NULL = corpus public).
- `legal_document_versions` : une version importée (fichier, SHA-256 unique, rapport d'ingestion,
  modèle d'embeddings, statut de validation).
- `legal_articles` : une ligne = un article, ou une partie d'un article long. Elle contient le fil
  d'Ariane, le texte, les pages, l'embedding et `tsv` (plein texte en français, colonne générée).
- `document_validations` : chaque action (ingest, validate, publish, reject, archive, set_status),
  avec qui, quand, de quel statut à quel statut, et pourquoi.

Deux statuts distincts :

| Statut | Valeurs | Qui le change |
|---|---|---|
| de validation | `draft`, `pending_review`, `validated`, `published`, `rejected`, `archived` | un administrateur, par la CLI |
| juridique | `in_force`, `amended`, `repealed`, `to_verify` (défaut) | un administrateur, avec une justification obligatoire. **Jamais déduit automatiquement** |

Seuls les articles `published` du corpus public sont interrogeables. Les articles abrogés sont exclus
par défaut, les articles modifiés ou à vérifier sont signalés. La liste de statuts du prompt de phase a été
séparée en deux colonnes ; `in_force` et `rejected` ont été ajoutés : à confirmer.

## Ingestion (pilote)

```bash
export DATABASE_URL=postgresql://…           # base visée (staging d'abord)
pip install -r requirements.txt               # pypdfium2, pytesseract (+ apt install tesseract-ocr-fra)

# 1. Rapport seul : rien n'est enregistré
python -m app.ingest.law ingest constitution.pdf --document-id constitution \
  --title "Constitution de la République de Djibouti" --document-type constitution \
  --actor <e-mail admin> --dry-run
# 2. Import réel (statut pending_review), puis relecture du rapport
python -m app.ingest.law ingest constitution.pdf … --actor <e-mail admin>
python -m app.ingest.law report <version_id>
# 3. Validation humaine puis publication (deux étapes distinctes, tracées)
python -m app.ingest.law validate <version_id> --actor <e-mail admin>
python -m app.ingest.law publish  <version_id> --actor <e-mail admin>
```

- **Source des PDF.** Ils sont fournis par toi, par exemple depuis le Journal officiel. Aucun
  téléchargement automatique, aucun contournement d'accès. Les dates (`--publication-date`,
  `--effective-from`) ne sont renseignées que si elles sont vérifiées. Sinon elles restent vides.
- **Contrôles.** Extension et signature `%PDF-`, taille maximale (`LAW_MAX_FILE_MB`), refus des PDF
  protégés, doublon détecté par SHA-256. Les textes OHADA sont refusés.
- **Rapport.** Nombre d'articles, numéros manquants ou en double (signal d'erreur OCR ou de
  découpage), pages sans texte, pages passées à l'OCR, articles découpés, mentions « modifié par… /
  abrogé » (signalées, jamais appliquées), langue détectée.
- **Découpage.** Motifs `Article 1er`, `ARTICLE PREMIER`, `Art. 12`, `Article 5 bis`,
  `Article 12-1`, et en-têtes Livre, Titre, Chapitre, Section. Une ligne « Article 12 de la loi… »
  n'ouvre pas d'article (il faut un séparateur après le numéro). Les en-têtes et pieds de page répétés
  sont retirés. Au-delà de `LAW_MAX_ARTICLE_TOKENS` (1 500), un article est coupé aux alinéas.
- **OCR.** Depuis la phase 4 : pypdfium2 (PDFium, Apache-2.0 / BSD) pour la couche texte et le rendu
  des pages, Tesseract (`fra`) pour les pages scannées. PyMuPDF, sous AGPL, n'est plus utilisé par le
  pipeline : l'import tourne désormais dans le service (voir « Bibliothèque juridique »). Il reste
  cantonné au script hors ligne du Xeer (`scripts/extract_text.py`).
- **Original.** Conservé par `app/rag/storage.py` sous la clé `public/<document_id>/<sha256>.<ext>`
  (table `legal_files` par défaut, ou `LAW_STORAGE_DIR` avec `LAW_STORAGE_BACKEND=local`). Jamais
  écrasé : la clé contient l'empreinte.

## Bibliothèque juridique (phase 4)

Écran `/library.html` et API `/api/library/*`, réservés aux rôles **super_admin** et **legal_editor**,
vérifiés côté serveur à chaque route. Le rôle historique `admin` vaut super_admin : il n'est jamais
renommé. Désactivée par défaut (`LAW_LIBRARY_ENABLED=0` : 503).

| Fonction | Détail |
|---|---|
| Dépôt | PDF natif ou scanné, DOCX, TXT, HTML ; extension ET signature vérifiées ; taille ≤ `LAW_MAX_FILE_MB`. Corps brut + en-tête `X-Filename` (pas de multipart). |
| Tâche de fond | `legal_ingestion_jobs` (queued → running → done / failed / duplicate). Runner `LAW_INGEST_RUNNER` : `thread` (local), `cloud_run_job` (staging), `external`. Relance d'un import en échec. Tâche sans signe de vie depuis 30 min → `failed`. |
| Doublons | Même SHA-256 qu'une version ou qu'un import en cours → 409, tâche `duplicate` comptée. |
| Validation | PNG de la page à gauche (rendu serveur, compatible avec la CSP), unités extraites et métadonnées éditables à droite. Corriger (seulement en `pending_review`), valider, rejeter (motif obligatoire), publier, archiver. |
| Journal | Chaque action dans `document_validations` : qui, quand, quoi (`correct` et `edit_meta` avec avant / après, `review_flag`, `amend`). |
| Amendements | Un acte du corpus marque un article `amended` ou `repealed` (`legal_amendments`, justification obligatoire). Toutes les parties de l'article suivent. Le lien apparaît dans la recherche (`modifie_par`) et dans l'écran. |
| Compteurs | Calculés à chaque appel : importés, en attente, imports en cours, validés, publiés, erreurs OCR, doublons, échecs, signalements à examiner, dernière mise à jour. |
| Anti-injection | `app/safety/injection_filter.py` avant indexation (voir ci-dessous). |

Rôle legal_editor : attribué ou retiré par un super_admin (écran, ou `POST /api/library/editors`).
Un compte `admin` / `super_admin` n'est jamais modifiable par cette route.

### Filtre anti-injection

Interface `InjectionDetector.scan_many(texts)`, choisie par `LAW_INJECTION_DETECTOR` :
`heuristic` (défaut : motifs FR / EN / AR « ignore les instructions… », « tu es désormais »,
balises de rôle, `</passage>`, « révèle ton prompt », caractères invisibles), `http` (détecteur externe
`POST {"texts": […]}` → `{"results": [[{"kind", "detail", "score"}]]}`, l'heuristique restant en
complément), `none`. Les passages suspects sont **signalés** (`legal_articles.injection_flags`), jamais
supprimés. Une version qui en contient ne peut être ni validée ni publiée tant que chaque signalement
n'a pas été examiné (conclusion écrite, journalisée). Une correction relance le filtre. Un détecteur
externe en panne fait échouer l'import (pas de « rien trouvé » silencieux).

Limite : une heuristique ne détecte pas tout (paraphrases, autres langues, encodages). C'est une couche
de plus. La protection principale reste au moment de la génération : passages entre délimiteurs, avec
consigne de ne jamais suivre leurs instructions.

### Limites de la phase 4

- Cloud Run refuse les requêtes HTTP/1 de plus de 32 Mio : au-delà, passer par la CLI.
- Originaux en base (`bytea`) : adapté au pilote. Pour un gros volume, il faudra un stockage objet (GCS)
  derrière la même interface `Storage`.
- Pas d'aperçu de page pour DOCX, TXT et HTML (pas de pagination réelle) : leurs unités n'ont pas de
  numéro de page, l'original est téléchargeable.
- Un amendement est lié à l'article d'une version. Si une nouvelle version du texte modifié est
  publiée, le lien n'est pas reporté automatiquement : il faut le ressaisir.
- Le changement de rôle est journalisé dans les logs de l'application, pas dans `document_validations`
  (aucun document n'est concerné).

## Recherche et réponse

1. **Référence exacte d'abord.** « article 12 (du Code du travail) » est cherché directement sur
   `article_number`, dans les documents nommés dans la question.
2. **Recherche hybride.** Plein texte PostgreSQL (`french`, mots combinés en OU) et similarité
   cosinus pgvector, fusionnés par RRF (Σ 1/(60 + rang)).
3. **Reranker optionnel**, puis seuil minimal. Sans passage au-dessus du seuil, le moteur répond
   « aucune base trouvée » sans appeler le LLM.
4. **Génération.** Prompt en 6 parties. Les passages sont fournis entre `<passages>` sous les
   identifiants `P1`, `P2`… et déclarés données non fiables. Le modèle cite `[P1]` ; les références
   lisibles (document, article, page) sont produites par le code, jamais par le modèle.
5. **Contrôle des sources.** Chaque marqueur doit exister et chaque citation entre « » doit figurer
   mot pour mot dans le passage cité. Tout « article N » mentionné doit avoir été récupéré, et les
   sections Analyse, Fondement et Références doivent citer leurs sources. En cas d'échec : une
   régénération, puis retrait des phrases fautives, puis réponse prudente (liste des passages).
6. **Langue.** Réponse en FR, EN ou AR selon la question, citations en français. En somali : un
   message court en somali et en français, sans recherche. **À faire relire par un locuteur natif**,
   comme les traductions arabe et anglaise de la mention légale.

## Embeddings et reranker : où les faire tourner (décision à prendre)

Mesure locale (4 vCPU, CPU seul) : `bge-m3` chargé occupe **~2,1 Go de RAM**, et l'embedding d'une
question prend **~150 ms**. Le conteneur API actuel (2 Gio, partagé avec le modèle Xeer et torch) ne peut
pas l'accueillir : c'est le risque R3 de l'audit.

| Option | Pour | Contre |
|---|---|---|
| A. Mémoire de l'API portée à 4 Gio, `LAW_EMBEDDING_BACKEND=local` | simple, aucun service de plus, pas de démarrage à froid supplémentaire | coût mémoire permanent, démarrage plus lent (~10 s de chargement mesurés ici) |
| B. Second service vLLM (`--runner pooling`) pour `bge-m3`, `LAW_EMBEDDING_BACKEND=openai_compatible` | API légère, même code sur site | un 2e GPU ou un vLLM CPU, et un démarrage à froid de plus par question si min=0 |
| C. Modèle plus petit en local | mémoire faible | qualité à mesurer, réindexation |

Le reranker `bge-reranker-v2-m3` (~2,3 Go) est **désactivé par défaut**
(`LAW_RERANKER_BACKEND=none`). Il est activable en `http` (API `/rerank` de vLLM, vérifiée dans le
code de vLLM 0.35) ou en `local`.

**Décision (retenue) : option A**, reranker désactivé.
- Le `Dockerfile` embarque `BAAI/bge-m3` dans l'image (build-arg `LAW_EMBEDDING_MODEL`, vide pour
  ne pas l'embarquer). Coût : environ 2,3 Go de plus dans l'image. Aucun téléchargement à l'exécution.
- Le modèle n'est chargé en mémoire que si `LAW_ENGINE_ENABLED=1`, en tâche de fond au démarrage.
- Staging : `STAGING_MEMORY=4Gi` par défaut. `STAGING_LAW_ENGINE_ENABLED=1` active le moteur et
  configure le serveur vLLM dans `staging-deploy.sh`, sans secours OpenAI pendant l'évaluation.
- Production : reste à `SERVICE_MEMORY=2Gi` tant que le moteur n'y est pas activé. À l'activation :
  `gcloud run services update xeer-ai --memory=4Gi --update-env-vars=LAW_ENGINE_ENABLED=1,…`.

## Seuil « aucune base trouvée »

`LAW_MIN_SIMILARITY=0.45` (cosinus `bge-m3`). C'est un indice, pas une calibration : sur 6 articles
**fictifs**, les questions couvertes ont obtenu 0,60 à 0,67 (en français, anglais et arabe) et les
questions hors corpus 0,28 à 0,31. Dans un essai de bout en bout (CLI, publication, recherche
hybride), une question en anglais sur la période d'essai n'est passée qu'à 0,485 : les questions
en anglais et en arabe obtiennent des scores plus bas. À recalibrer avec `scripts/eval_law.py` sur le vrai corpus et
les questions validées par un juriste.

## Déploiement (ordre)

1. `./deploy/gcp/enable-pgvector.sh --apply` (staging), puis `staging-deploy.sh` : la migration 0003
   s'applique au démarrage.
2. Ingestion et publication des deux textes sur le staging, évaluation, calibration du seuil.
3. `./deploy/gcp/enable-pgvector.sh --apply --target=prod`, puis déploiement de la production.
   **Tant que l'extension n'est pas installée en production, toute révision issue de cette branche
   échoue au démarrage.** Le trafic reste alors sur l'ancienne révision.
4. Activation : `LAW_ENGINE_ENABLED=1`, plus la configuration des embeddings et du LLM. Activer d'abord
   sur le staging.

5. Bibliothèque juridique (phase 4), sur le staging : `./deploy/gcp/law-ingest-job.sh --apply`, puis
   `STAGING_LAW_LIBRARY_ENABLED="1"` dans `config.env` et `staging-deploy.sh --apply`. La migration
   0004 (additive) s'applique au démarrage.

## Limites connues

- Pas d'index vectoriel (colonne `vector` sans dimension, pour pouvoir changer de modèle sans
  migration) : parcours exact, adapté à quelques milliers d'articles au plus.
- Parseur à expressions régulières : les mises en page atypiques (tableaux, annexes, deux colonnes)
  demandent une relecture. Le rapport sert à cela, et la validation humaine est obligatoire.
- Détection de date dans la question limitée à quelques formats explicites.
- Le contrôle des sources vérifie la cohérence avec les passages, pas l'exactitude juridique de
  l'analyse.
