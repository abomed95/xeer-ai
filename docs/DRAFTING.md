# Génération documentaire (phase 8)

> Outil d'aide à la recherche. Ne constitue pas un avis juridique.
> Chaque document produit est un **projet à valider par un avocat**.

Deuxième élément du backlog : « Génération documentaire (note, consultation, courrier), en export
DOCX/PDF, avec le marquage « projet à valider par un avocat ». » Réservée aux organisations
(décision du propriétaire pour les fonctions de la phase 7 et suivantes).

## Périmètre

- Trois types : **note de recherche juridique**, **projet de consultation**, **projet de courrier**.
- Sources : moteur **Droit de Djibouti** uniquement (corpus `djibouti_law`), plus, sur demande et si
  l'offre et le rôle le permettent, les documents internes de l'organisation (présentés comme
  documents internes, jamais comme loi). Le Xeer Ciise n'est pas une source de rédaction en v1.
- Rédaction en français. Objet en somali ⇒ message de réorientation (SO + FR), aucune recherche.
- Offre : drapeau `document_generation` (`organization` : oui ; `organization_research` : non).
- Rôles : rédiger = `org_admin`, `legal_editor`, `member` ; consulter et exporter = tous les rôles.

## Garde-fous

1. **Pas de source = pas de document** : sans passage pertinent, refus (422), aucun appel LLM, quota
   non consommé.
2. Le LLM (`registry.get_provider("drafting")`) reçoit les passages entre `<passages>` et l'objet et
   les faits entre `<objet>`/`<faits>`, tous déclarés DONNÉES NON FIABLES ; les balises sont
   neutralisées dans le texte de l'utilisateur.
3. Le projet suit six sections numérotées (titres propres à chaque type, structure de CLAUDE.md :
   synthèse, analyse, fondement, références, vigilance, limites). Il est contrôlé par **le même
   validateur que les réponses du moteur Droit** (`source_validator`) : identifiants [Pn] existants,
   citations « » mot pour mot, articles mentionnés présents dans les passages, paragraphes
   d'analyse sourcés, six sections présentes. Échec ⇒ une régénération ; nouvel échec ⇒ retrait des
   phrases fautives ; si le reste n'est toujours pas conforme ⇒ refus (422, quota rendu).
4. Les marqueurs sont remplacés par des références lisibles produites par le code
   (« [Code du travail, Article 12, p. 4] ») : le modèle ne fabrique jamais une référence.
5. Ajouté par le code, jamais par le modèle : en-tête et encadré « Projet à valider par un avocat »
   (sur **chaque page** du DOCX et du PDF), faits recopiés tels quels sous « Faits communiqués par
   l'utilisateur (non vérifiés) », statuts de texte à vérifier (modifié, abrogé, non confirmé),
   formules d'appel et de politesse du courrier, mention finale. Ce qui n'est pas fourni
   (expéditeur, destinataire, date, signature) reste « [à compléter] ».
6. LLM : Qwen auto-hébergé par défaut, **aucun secours par défaut** (`LLM_FALLBACK_DRAFTING` vide) :
   les faits d'un client ne partent pas vers un tiers sans décision explicite.

## Quota, audit

2 unités réservées (génération + régénération éventuelle), ajustées aux appels réels (1 ou 2),
rendues en cas de refus ou de panne. 20 rédactions par heure et par compte. Journal :
`document_generation` (type, appels, avertissements — **ni l'objet ni les faits**) et `export`
(format) pour chaque téléchargement.

## Routes

| Méthode | Route | Rôle |
|---|---|---|
| GET | `/api/org/drafts/types` | types et titres de sections |
| POST | `/api/org/drafts` | rédiger (`doc_type`, `subject`, `facts`, `recipient`, `sender`, `include_org_documents`) |
| GET | `/api/org/drafts` | 50 derniers projets de l'organisation |
| GET | `/api/org/drafts/{id}` | un projet |
| GET | `/api/org/drafts/{id}/export?format=docx\|pdf` | téléchargement |
| DELETE | `/api/org/drafts/{id}` | suppression définitive (phase 9) : auteur du projet ou org_admin ; journal `delete` (type, auteur, sans contenu) |

Stockage : `generated_documents` (migration 0008, **RLS forcée**). Un identifiant d'une autre
organisation donne 404. Moteur Droit non activé ⇒ 501.

Interface : `org.html` → onglet « Rédaction » (formulaire, historique, aperçu, DOCX/PDF).

Dépendances ajoutées (aucune équivalente n'existait) : `python-docx` (MIT) et `reportlab` (BSD).
Le PDF utilise les polices standard (Helvetica, encodage Windows-1252) : le français est couvert,
pas l'arabe (rédaction en français uniquement en v1).

## Limites et risques

- Le validateur garantit que chaque affirmation **renvoie** à un passage récupéré et que les
  citations sont exactes ; il ne garantit pas que le **raisonnement** est juste ni complet. La
  relecture par un avocat reste indispensable : c'est le sens du marquage.
- Qualité dépendante du modèle (Qwen 8B en v1) et de la couverture du corpus (Constitution et Code du
  travail pour l'instant) : beaucoup de sujets donneront un refus « pas de base ».
- Pas de modèles de documents par cabinet ou par banque (prévu avec les espaces « Banque/Cabinet/
  Entreprise ») ; pas de suppression de projet en v1 ; projets stockés en clair sous RLS, comme les
  extraits de documents privés.
- Aucun jeu d'évaluation validé par un juriste n'existe encore.

## Rollback

- Code : `rollback.sh`. L'ancien code ignore la table 0008.
- Schéma : `alembic downgrade 0007_contract_analyses` supprime `generated_documents` (et les projets
  enregistrés) ; rien d'autre n'est touché.
- Désactiver sans rollback : retirer `document_generation` des offres (`XEER_ORG_PLANS_JSON`).
