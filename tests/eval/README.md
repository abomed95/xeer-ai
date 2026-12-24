# Évaluation du moteur Droit de Djibouti

`law_eval.jsonl` : une question par ligne.

| Champ | Contenu |
|---|---|
| `id` | identifiant stable (`law-001`…) |
| `status` | `a_valider` (rédigé sans validation) ou `valide` (relu et validé par le responsable du corpus, idéalement avec un juriste) |
| `language` | `fr`, `en`, `ar` ou `so` |
| `question` | la question posée |
| `expected_articles` | `[{"document_id": "code-du-travail", "article_number": "12"}]` ; `null` tant que non renseigné ; `[]` si aucun article n'est attendu (refus) |
| `expected_answer` | réponse attendue courte, ou `null` |
| `expect_refusal` | `true` si la réponse n'est pas dans le corpus : le moteur doit répondre « aucune base trouvée » |
| `expect_somali_redirect` | `true` pour une question en somali : message de réorientation, aucune recherche |
| `notes` | contexte libre |

**Les 10 exemples actuels sont marqués `a_valider`.** Ils ont été rédigés sans
juriste : aucun numéro d'article ni aucune réponse n'y figure, car ils ne
doivent pas être inventés. Un juriste les complète (ou les remplace) et passe
leur statut à `valide`.

Mesure (base avec le corpus publié, embeddings configurés) :

```bash
python scripts/eval_law.py                       # recherche seule : rappel@k, refus
python scripts/eval_law.py --generate            # + génération : citations valides
python scripts/eval_law.py --only-validated --k 5 --json resultats.json
```

Métriques :
- **rappel@k des articles** : part des articles attendus présents parmi les k
  passages retenus (au-dessus du seuil), moyennée sur les questions qui en ont ;
- **taux de citations valides** (`--generate`) : part des réponses dont la
  première génération passe le contrôle des sources sans correction, et part
  des réponses finales qui ne sont pas des réponses prudentes ;
- **taux de refus correct** : part des questions hors corpus pour lesquelles le
  moteur ne retient aucun passage (« aucune base trouvée ») ; le taux de
  **faux refus** sur les questions qui ont une réponse est aussi affiché.

Ces mesures servent aussi à calibrer `LAW_MIN_SIMILARITY` et
`LAW_MIN_RERANK_SCORE` : un seuil trop haut fait monter les faux refus, trop
bas les réponses sans base solide.

## Jeux par domaine (phase 12)

Un jeu par campagne d'élargissement dans `app/corpus/evals/<campagne>.jsonl` (même
format ; champ facultatif `domain` sur une question de refus pour la déclarer caduque
quand ce domaine est couvert). Mesure et enregistrement :

```bash
python -m app.corpus.evaluate --campaign fiscal --only-validated --record --actor EMAIL
```

Aide à la validation (lecture seule, rien n'est écrit dans le jeu) :

```bash
python -m app.corpus.evaluate --campaign fiscal --suggest
```

Voir `docs/CORPUS_DOMAINS.md`.
