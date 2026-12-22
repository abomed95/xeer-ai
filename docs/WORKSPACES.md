# Espaces « Banque », « Cabinet », « Entreprise » (phase 9)

> Outil d'aide à la recherche. Ne constitue pas un avis juridique.

Troisième élément du backlog : « ce sont des préréglages (prompts, filtres de domaines, modèles de
documents) sur le même moteur Droit, pas des modules séparés ». Aucun nouveau moteur, aucune
nouvelle source, aucune règle levée.

## Les espaces

Définis dans `app/workspaces.py` (code, pas de base) :

| Espace | Orientation du prompt | Domaines filtrés | Modèles de rédaction |
|---|---|---|---|
| Généraliste (défaut) | aucune | tout le corpus | — |
| Banque | obligations de l'établissement, garanties, délais, points pour la conformité | bancaire, banque, financier, monétaire, commercial, obligations, sûretés, fiscal | Note de conformité, Courrier à un client |
| Cabinet d'avocats | rigueur des références, ce que les textes ne tranchent pas, arguments adverses possibles | tout le corpus | Consultation pour un client, Projet de mise en demeure, Note de dossier |
| Entreprise | obligations de l'employeur ou de la société, démarches, délais | travail, social, commercial, sociétés, fiscal, obligations | Note RH, Courrier à un salarié |

- **Orientation** : un paragraphe ajouté au prompt système du moteur Droit (consultation, mode
  comparatif côté Droit, rédaction), suivi de « Ce contexte oriente la présentation uniquement : il
  n'autorise aucune affirmation sans passage ». Les règles du moteur (sources, citations, OHADA,
  données non fiables) restent avant et ne changent pas. Le texte du prompt n'est pas exposé par l'API.
- **Filtre de domaines** : sur `legal_documents.domain` (champ libre saisi dans la bibliothèque),
  comparé sans casse, sans accents ni espaces superflus. **Un texte sans domaine est toujours
  inclus** : le filtre n'écarte que les textes classés dans un autre domaine. Tant que la
  bibliothèque ne renseigne pas les domaines, le filtre n'a donc aucun effet. Une question qui
  nomme explicitement un document (« article 2 du Code du travail ») n'est pas filtrée pour la
  recherche exacte. L'utilisateur peut élargir à tout le corpus (case « Limiter aux domaines de
  l'espace… », cochée par défaut) ; sans résultat filtré, la réponse le lui indique.
- **Modèles** : un type de document (phase 8) + une consigne de structure fixe. Aucun contenu
  juridique : les règles de la phase 8 (sources, validateur, « [à compléter] », marquage) s'appliquent.
  Un modèle d'un autre espace est refusé (400) sans appel au LLM.
- Le **moteur Xeer Ciise n'est pas concerné** : son prompt et sa recherche sont inchangés.

## Choix de l'espace

- Colonne `organizations.workspace` (migration 0009, défaut `general` : toutes les organisations
  existantes gardent le comportement actuel).
- `org_admin` : `PUT /api/org/workspace` (onglet « Espace » de `org.html`) ; super_admin :
  `PATCH /api/admin/organizations/{id}` (`workspace`), colonne « Espace » de l'admin.
- Journal : `workspace_change` (avant → après).
- Sans incidence sur l'offre ni sur le quota.

## API

| Méthode | Route | Rôle |
|---|---|---|
| GET | `/api/workspaces` | catalogue (libellés, domaines, modèles), utilisateur connecté |
| GET | `/api/org` | `organization.workspace` de l'organisation de l'utilisateur |
| PUT | `/api/org/workspace` | changer d'espace (org_admin) |
| POST | `/api/chat/ask` etc. | champ facultatif `workspace_filter` (défaut `true`) |
| POST | `/api/org/drafts` | champs facultatifs `template`, `workspace_filter` |

Contrat historique `POST /api/chat/ask` (PWA, APK) inchangé : sans organisation ou en espace
Généraliste, aucun effet.

## Limites et risques

- Les listes de domaines et les textes d'orientation sont des **choix de produit à valider** par
  des utilisateurs des secteurs concernés : ils n'ont été validés par aucun professionnel.
- Le filtre dépend de la saisie des domaines dans la bibliothèque (texte libre) : une faute de
  frappe (« bancair ») fait sortir un texte du filtre. Vocabulaire conseillé dans l'infobulle du champ.
- Écarter un domaine peut masquer un texte pertinent (le Code du travail pour une banque) : d'où le
  choix « sans domaine = inclus », la case pour élargir et le message en cas de résultat vide.
- L'orientation change la présentation, pas la recherche : elle ne fera pas apparaître un texte
  absent du corpus.

## Rollback

- Code : `rollback.sh` (l'ancien code ignore la colonne).
- Schéma : `alembic downgrade 0008_generated_documents` supprime la colonne (le choix d'espace est
  perdu, rien d'autre).
- Neutraliser sans rollback : remettre les organisations en `general` (admin).
