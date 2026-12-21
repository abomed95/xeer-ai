# Moteur Droit de Djibouti (phase 3, pilote)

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
pip install -r requirements-scripts.txt        # PyMuPDF, pytesseract (+ apt install tesseract-ocr-fra)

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
- **OCR.** PyMuPDF et Tesseract (`fra`), les outils déjà utilisés pour le Xeer
  (`scripts/extract_text.py`), à la place d'OCRmyPDF : règle « pas de nouvelle techno ». Licence de
  PyMuPDF : AGPL. Il ne tourne que dans l'outil d'ingestion hors ligne, comme pour le Xeer, pas dans
  l'API servie.
- **PDF original.** Conservé dans `LAW_STORAGE_DIR/<document_id>/<sha256>.pdf`, en lecture seule. Le
  stockage Cloud Storage préfixé par organisation viendra avec la phase 4.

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

## Limites connues

- Pas d'index vectoriel (colonne `vector` sans dimension, pour pouvoir changer de modèle sans
  migration) : parcours exact, adapté à quelques milliers d'articles au plus.
- Parseur à expressions régulières : les mises en page atypiques (tableaux, annexes, deux colonnes)
  demandent une relecture. Le rapport sert à cela, et la validation humaine est obligatoire.
- Détection de date dans la question limitée à quelques formats explicites.
- Le contrôle des sources vérifie la cohérence avec les passages, pas l'exactitude juridique de
  l'analyse.
