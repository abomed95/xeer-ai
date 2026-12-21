# Analyse de contrats (phase 7)

> Outil d'aide à la recherche. Ne constitue pas un avis juridique.
> Analyse automatique à faire vérifier par un juriste.

Premier élément du backlog, choisi par le propriétaire : « extraction des parties, obligations et
échéances, puis repérage des clauses à vérifier. Toujours séparer *présent dans le contrat* et
*suggestion de l'IA* ».

## Périmètre

- Porte sur un **document privé d'organisation** (phase 6), déjà importé, chiffré et isolé par la
  RLS. Pas d'analyse pour un compte sans organisation en v1.
- Offre : drapeau `contract_analysis` dans `config.ORG_PLANS` (`organization` : oui ;
  `organization_research` : non).
- Rôles : lancer = `org_admin`, `legal_editor`, `member` ; consulter = tous, `read_only` compris.
- Langue de restitution : français (corpus de contrats en français en v1).

## Résultat : deux zones strictement séparées

**Présent dans le contrat** — `parties`, `obligations`, `deadlines` (échéances), `clauses`
(type parmi une liste fermée : résiliation, durée, paiement, pénalités, responsabilité,
confidentialité, droit applicable, litiges…). Chaque élément porte :
- une **citation mot pour mot**, retrouvée par le code dans l'extrait annoncé (ou un autre extrait
  de la même partie du texte), après normalisation typographique seulement. Une citation
  introuvable ⇒ l'élément est **écarté** et compté (`discarded.unverified_quotes`) ;
- l'extrait (`chunk_index`) et la page quand le format en a.
Pour une échéance, `date_iso` n'est rempli que si une date **complète** figure dans la citation
vérifiée ; « trente jours après la livraison » reste du texte (`date_iso: null`), jamais calculé.

**Suggestions de l'IA** — clauses absentes des extraits, ambiguës, déséquilibres possibles, points
à vérifier. Affichées dans un cadre distinct, chacune étiquetée « Suggestion de l'IA ». Une
citation éventuelle est vérifiée de la même façon (retirée si introuvable, la suggestion reste).

**Aucune référence à un texte de loi** : l'analyse ne consulte pas le corpus `djibouti_law`. Une
suggestion qui invoque une loi, un décret, un code, l'OHADA ou une jurisprudence est écartée
(`discarded.law_references`) ; dans un élément « présent », seulement si la référence n'est pas
dans l'extrait cité (« soumis à la loi n° … » écrit dans le contrat reste).

Chaque résultat se termine par ses **limites** (parties non analysées, extraits exclus, éléments
écartés, « l'absence d'un élément ne signifie pas qu'il est absent du contrat ») et la mention.

## Fonctionnement

1. Texte = extraits `document_chunks` du document, dans l'ordre, **sauf ceux signalés par le
   filtre anti-injection** à l'import (exclus, comptés dans les limites).
2. Découpage en parties de `CONTRACT_SECTION_CHARS` caractères (12 000), au plus
   `CONTRACT_MAX_SECTIONS` (8) ; au-delà, analyse **partielle** signalée.
3. Un appel LLM par partie, réponse JSON imposée ; une seconde tentative si le JSON est invalide.
   Le contrat est passé entre `<contrat>`/`<extrait>`, délimiteurs neutralisés dans le texte,
   avec l'instruction de ne suivre aucune instruction qu'il contient.
4. Vérification (`app/contracts/analysis.py`), fusion des doublons entre parties, enregistrement
   dans `contract_analyses` (migration 0007, **RLS forcée**, même politique que les documents).

LLM : `registry.get_provider("contracts")`, **Qwen auto-hébergé (`vllm`) par défaut et aucun
secours par défaut** (`LLM_FALLBACK_CONTRACTS` vide, sans héritage de `LLM_FALLBACK_LAW`) : un
contrat client ne part pas vers un service tiers sans décision explicite. Sans serveur vLLM
configuré, l'analyse répond 503 et ne consomme rien.

## Quota, audit

Une analyse compte comme des questions : **une unité par appel LLM** (une par partie), réservée
avant (402 explicite si le quota individuel ou le quota partagé de l'organisation ne suffit pas),
ajustée aux appels réels, rendue si l'analyse échoue. Limite : 10 analyses par heure et par compte.
Journal : `contract_analysis` (document, analyse, statut, appels) ; l'export PDF est journalisé
(`export`, cible `contract_analysis`).

## Routes

| Méthode | Route | Rôle |
|---|---|---|
| POST | `/api/org/documents/{id}/analyses` | lancer (201 + résultat) |
| GET | `/api/org/documents/{id}/analyses` | historique du document |
| GET | `/api/org/analyses/{id}` | une analyse |

Un identifiant de document ou d'analyse d'une autre organisation donne 404 (RLS + filtre explicite).

Interface : `org.html` → Documents → « Analyse du contrat » (historique, nouvelle analyse, export PDF).

## Limites et risques

- La vérification garantit que la **citation** existe dans le contrat, pas que la
  **reformulation** (nom du rôle, résumé de l'obligation) est juste : à relire avec la citation.
- Les éléments à cheval sur deux parties du texte peuvent être manqués ; les contrats très longs
  sont analysés partiellement.
- La qualité dépend du modèle (Qwen 8B en v1) : à évaluer sur des contrats réels anonymisés,
  validés par un juriste, avant un usage client. Aucun jeu d'évaluation n'existe encore.
- Analyse synchrone (pas de file) : quelques dizaines de secondes à quelques minutes.
- Un document scanné sans OCR exploitable donne peu ou pas d'extraits.

## Rollback

- Code : `rollback.sh`. La table 0007 est ignorée par l'ancien code.
- Schéma (si nécessaire) : `alembic downgrade 0006_organizations` supprime `contract_analyses` et
  les analyses enregistrées ; documents et organisations intacts.
- Désactiver sans rollback : retirer `contract_analysis` des offres (`XEER_ORG_PLANS_JSON`).
