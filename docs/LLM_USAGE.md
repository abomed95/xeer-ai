# Suivi des appels LLM (phase 16)

Tableau de bord des appels aux modèles de langage : volumes par moteur, par jour, par
organisation et par modèle, jetons consommés, et **coût estimé à partir des tarifs que vous
saisissez**. L'application ne fournit aucun prix.

## Ce qui est enregistré

Une ligne de `llm_usage_events` par appel LLM, écrite après l'appel. L'écriture ne bloque
jamais : si elle échoue, elle est journalisée et la réponse part quand même.

| Champ | Contenu |
|---|---|
| `engine` | `xeer`, `law`, `comparison` (synthèse), `contracts`, `drafting` |
| `provider`, `model` | fournisseur et modèle **réellement** utilisés (le secours s'il a servi) |
| `user_id`, `organization_id` | compte et organisation (lus côté serveur, jamais envoyés par le client) |
| `prompt_tokens`, `completion_tokens` | renvoyés par le fournisseur ; `NULL` s'ils sont inconnus |
| `duration_ms`, `status`, `fallback_used` | durée ; `ok` / `error` / `unavailable` ; secours utilisé |

**Jamais** le texte de la question, des passages ou de la réponse.

Une question comparative compte jusqu'à trois lignes : Xeer, Droit, synthèse.

**Jetons inconnus**, jamais estimés :
- **Moteur Xeer** : son appel OpenAI (`app/services/rag.py`) n'est pas modifié (règle du
  projet). La mesure se fait autour de `rag.answer_question`, qui ne renvoie pas les jetons.
- **Réponses en flux** : le fournisseur ne renvoie pas les jetons dans ce mode.

En mode démo, aucun appel LLM n'a lieu, donc rien n'est enregistré.

## Tarifs et estimation

- **Saisie.** Un super_admin entre les tarifs dans `/admin.html`, section « Appels aux modèles
  de langage ». Pour chaque tarif :
  - fournisseur et modèle, tels que journalisés ;
  - devise (USD, EUR ou DJF) ;
  - prix par million de jetons en entrée et/ou en sortie, et/ou prix par appel ;
  - date d'effet et source (facture, contrat).
- **Historique.** Un tarif n'est jamais modifié ni supprimé. Un nouveau tarif s'applique aux
  appels à partir de sa date d'effet ; les appels plus anciens gardent le tarif d'alors.
- **Coût d'un appel réussi.** Prix par appel + jetons × prix au jeton. Les appels en erreur
  ne sont pas chiffrés.
- **« Non estimé »** dans deux cas :
  - aucun tarif pour ce modèle à cette date ;
  - un tarif au jeton alors que les jetons sont inconnus (Xeer, flux). Pour Xeer, saisir un
    prix par appel moyen si vous en connaissez un.
- **Devises.** Elles ne sont jamais converties : les montants s'affichent par devise.
- **vLLM auto-hébergé.** Le coût réel est celui de l'infrastructure (GPU à l'heure), pas des
  jetons. Saisissez un équivalent par jeton ou par appel seulement si vous l'avez calculé
  vous-même ; sinon, laissez « non estimé ».

**Ce n'est pas une facture.** La facture de référence reste celle du fournisseur.

## Accès

| Route | Qui | Contenu |
|---|---|---|
| `GET /api/admin/llm-usage?days=30[&organization_id=]` | super_admin | tout, avec coûts estimés |
| `GET/POST /api/admin/llm-pricing` | super_admin | tarifs ; chaque ajout est inscrit au journal d'audit (`llm_pricing_change`) |
| `GET /api/org/usage?days=30` | org_admin | appels et jetons de SON organisation, **sans coût** |

## Activation et rollback

- **Désactivé par défaut** (`LLM_USAGE_ENABLED=0`). Coupé, l'enveloppe `MeteredProvider` n'est
  même pas posée et le chemin d'appel reste celui de la phase 15. Sur le staging :
  `STAGING_LLM_USAGE=1`.
- **Migration 0012**, additive : deux tables nouvelles, sur SQLite comme sur PostgreSQL.
  Downgrade : `alembic downgrade 0011_corpus_campaigns` supprime ces deux tables et rien
  d'autre.
- **Couper sans rollback** : `LLM_USAGE_ENABLED=0`. Les lignes déjà écrites restent lisibles.

## Limites

- **Quota.** La table compte les appels LLM réels. Le quota continue de compter les
  questions pondérées (`questions_log.llm_calls`). Les deux chiffres peuvent différer : une
  question échouée est rendue au quota mais reste journalisée en erreur.
- **Volume.** Une ligne par appel, sans purge automatique. À ~1 000 appels par jour, cela fait
  environ 365 000 lignes par an. Fixer une durée de conservation avant que la table ne pèse.
- **Données personnelles.** La table contient `user_id`. Mentionner ce suivi dans la politique
  de confidentialité.
