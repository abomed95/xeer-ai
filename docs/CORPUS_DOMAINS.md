# Élargissement du corpus, domaine par domaine (phase 12)

Backlog : « Élargissement du corpus domaine par domaine (commercial et sociétés, fiscal,
douanier, bancaire avec les textes de la Banque Centrale, pénal, procédure civile, marchés
publics…), chacun avec son jeu d'évaluation. »

## Ce que la phase livre, et ce qu'elle ne fait pas
- **Elle n'ajoute aucun texte de loi.** Les textes sont obtenus légalement puis déposés par un
  éditeur dans la bibliothèque, comme avant. Pas de scraping, pas de liste de textes
  « attendus » écrite dans le code : nommer un texte qu'on n'a pas vérifié serait déjà une
  invention.
- Elle fournit l'outillage pour ouvrir un domaine **de façon mesurée** :
  1. **Campagnes** (`app/corpus/campaigns.py`) : 7 campagnes, chacune rattachée à des domaines
     du vocabulaire fermé.

     | Campagne | Domaines |
     |---|---|
     | commercial | commercial, sociétés |
     | fiscal | fiscal |
     | douanier | douanier |
     | bancaire | bancaire, monétaire, financier (dont les textes de la Banque Centrale de Djibouti) |
     | pénal | pénal |
     | procédure civile | procédure |
     | marchés publics | « marchés publics » |

     « marchés publics » est un domaine **nouveau** dans le vocabulaire ; il est ajouté aux espaces
     Entreprise et Administration.
  2. **Plan de corpus** (table `legal_corpus_targets`) :
     - les éditeurs inscrivent les textes à réunir (titre, référence officielle si vérifiée, notes) ;
     - le statut est à obtenir, obtenu ou indisponible ;
     - le lien vers le document déposé est facultatif ; une cible est « publiée » si ce document a une version publiée.
  3. **Jeu d'évaluation par campagne** (`app/corpus/evals/<campagne>.jsonl`, même format que
     `tests/eval/law_eval.jsonl`) :
     - 8 questions par domaine, dont 2 questions de refus (droit étranger, OHADA) et au moins une question en anglais ou en arabe ;
     - **toutes `a_valider`, sans article ni réponse attendus** : le responsable du corpus les complète, en ajoute et les passe à `valide` (par PR, le fichier est versionné et son empreinte date les mesures).
  4. **Mesure enregistrée** (table `legal_domain_eval_runs`), via
     `python -m app.corpus.evaluate --campaign fiscal --only-validated --record --actor EMAIL`.
     Elle s'exécute sur le staging (même image, Cloud Run Job), avec le corpus et les embeddings
     réels. `--generate` ajoute la génération, avec un coût LLM.
  5. **Tableau de bord** dans la bibliothèque (section « Élargissement du corpus ») : couverture
     réelle, plan, dernière mesure et ce qui manque, en clair.

## Métriques
Ce sont les métriques de la phase 3, plus deux nouveautés :
- **Précision de domaine** : part des passages retenus qui viennent d'un texte du domaine de la
  campagne. Un texte sans domaine compte comme « dans le domaine », car il est toujours inclus
  par les filtres d'espace.
- **Refus caducs** : une question de refus dont le domaine est désormais couvert par des textes
  publiés est écartée du calcul et signalée, jamais réécrite automatiquement. C'est le cas, dans
  le jeu pilote, de `law-008` (« vol avec violence », pénal) et `law-009` (« immatriculer une
  société », commercial) dès que des textes de ces domaines seront publiés.

## Décisions (24/12/2026)
- **Validation des jeux** : le responsable du corpus (AMD Digital) valide lui-même les jeux
  d'évaluation (`a_valider` → `valide`). Une relecture par un juriste reste recommandée
  pour les domaines sensibles (pénal, fiscal) avant de les annoncer publiquement.
- **État « prête » informatif** : il ne masque ni ne bloque aucun texte publié. Un blocage
  de la recherche par domaine pourra être étudié plus tard (nouvelle PR, drapeau désactivé
  par défaut).

## États d'une campagne (informatifs)
Aucun texte publié n'est masqué ni bloqué.

| État | Condition |
|---|---|
| à constituer | aucun texte publié dans ses domaines |
| jeu à valider | moins de `LAW_CAMPAIGN_MIN_VALIDATED` (8) questions validées, dont `LAW_CAMPAIGN_MIN_REFUSALS` (2) refus |
| à évaluer | aucune mesure, ou mesure périmée : questions non validées incluses, jeu modifié, corpus du domaine modifié depuis (empreinte des versions publiées) |
| à améliorer | dernière mesure sous un seuil : rappel@k < 80 %, refus corrects < 80 %, faux refus > 20 %, précision de domaine < 80 % |
| prête | tout est au vert |

Les seuils se règlent par `LAW_CAMPAIGN_*` (voir `.env.example`). Ce sont des valeurs de
départ à recalibrer avec un juriste, pas des normes.

## Procédure pour ouvrir un domaine
1. Inscrire les textes à réunir dans le plan de corpus (bibliothèque).
2. Déposer chaque texte obtenu légalement, avec le domaine de la campagne. Dates et statuts
   inconnus restent vides ou `to_verify`.
3. Faire valider le jeu d'évaluation du domaine par le responsable du corpus : articles attendus,
   au moins 8 questions dont 2 refus, statut `valide`.
   Aide : `python -m app.corpus.evaluate --campaign fiscal --suggest` (voir ci-dessous).
4. Publier les textes, puis lancer la mesure `--only-validated --record` sur le staging.
5. État « prête » : annoncer le domaine. Sinon, corriger le texte, le découpage, les seuils ou
   le jeu, puis mesurer à nouveau.

## Routes
Toutes passent par `library_user` (rôles super_admin et legal_editor, `LAW_LIBRARY_ENABLED=1`).

| Route | Rôle |
|---|---|
| `GET /api/library/campaigns` | vue d'ensemble : campagnes, textes non classés, seuils |
| `GET /api/library/campaigns/{code}` | détail d'une campagne |
| `GET /api/library/campaigns/{code}/evaluations` | historique des mesures |
| `POST /api/library/campaigns/{code}/targets` | ajout au plan de corpus, audité (`corpus_target_change`) |
| `PATCH /api/library/targets/{id}` | modification d'une cible, auditée |
| `DELETE /api/library/targets/{id}` | suppression d'une cible, auditée |

## Rollback
- Revert de la PR.
- Migration : `alembic downgrade 0010_regulatory_watch`. Elle supprime seulement les deux
  tables nouvelles (plan de corpus et mesures) et ne touche ni les textes ni les autres tables.
- Un document déjà classé « marchés publics » garde sa valeur : comme pour les anciennes valeurs
  de la phase 9, elle est conservée et affichée « hors liste ».

## Exécution sur le staging
Le Cloud Run Job d'import (`deploy/gcp/law-ingest-job.sh`) a la même image, la même base et
les mêmes embeddings. On le lance avec d'autres arguments :

```bash
gcloud run jobs execute xeer-law-ingest-staging --region=europe-west1 --wait \
  --args=-m,app.corpus.evaluate,--campaign,fiscal,--only-validated,--record,--actor,EMAIL
```

## Aide à la validation : suggestion d'articles
```bash
python -m app.corpus.evaluate --campaign fiscal --suggest                   # toutes les questions
python -m app.corpus.evaluate --campaign fiscal --suggest --ids fiscal-003  # une question
python -m app.corpus.evaluate --campaign fiscal --suggest --no-domain-filter --json s.json
```
Pour chaque question, la commande affiche les articles que le moteur trouve **aujourd'hui**
dans le corpus publié : identifiant du texte, numéro et libellé de l'article, domaine,
statut juridique, score et extrait. Elle donne aussi la ligne JSON prête à recopier dans
`expected_articles`. Par défaut, la recherche est limitée aux domaines de la campagne,
plus les textes sans domaine.

Exemple de sortie :
```
[fiscal-003] (a_valider) Quelles sont les obligations déclaratives d'une entreprise … ?
    - <texte> art. 12 (Article 12) · fiscal · in_force · score 0.71
      « … extrait de l'article … »
      {"document_id": "<texte>", "article_number": "12"}
```

- **Lecture seule** : rien n'est écrit dans le jeu d'évaluation ni dans la base. Le choix
  reste humain : lire l'article, puis recopier les bons.
- Les passages **sous le seuil** de pertinence sont affichés et marqués `[sous le seuil]`.
  Si le bon article n'apparaît que là, la recherche a un défaut à corriger (découpage, seuil) ;
  ce n'est pas une raison d'écarter l'article.
- Pour une question de refus, un avertissement s'affiche si des passages passent le seuil.
- **Biais** : ne retenir que ce que le moteur trouve déjà gonflerait artificiellement le rappel.
  Si l'article qui répond vraiment n'est pas dans la liste, l'ajouter à la main
  (`--no-domain-filter` aide à le retrouver).
