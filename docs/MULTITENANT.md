# Espace organisations multi-tenant (phase 6)

> Outil d'aide à la recherche. Ne constitue pas un avis juridique.
> Rien ici n'est une certification de sécurité : aucun audit externe n'a été mené.

## Ce qui existait, ce qui change

Avant la phase 6, une « organisation » n'était qu'un libellé (`users.org_name`) sur des comptes au
plan `organization`, avec un quota par compte (`users.custom_quota`) fixé par l'admin, et des
demandes de contact (`org_leads`). **Ces colonnes et tables restent en place, inchangées.**

La migration `0006_organizations` (additive, réversible) ajoute :

| Table | Rôle |
|---|---|
| `organizations` | nom, offre (`plan_code` → `config.ORG_PLANS`), quota mensuel **partagé** (NULL = aucun), statut |
| `organization_members` | un compte → une organisation au plus (v1), rôle d'organisation |
| `organization_invitations` | jeton **haché** (SHA-256), expiration (`XEER_ORG_INVITATION_DAYS`, 7 j), révocation |
| `audit_logs` | connexion, consultation, import, export, téléchargement, suppression, changements de rôle |
| `org_documents`, `org_files`, `document_chunks` | documents privés (PostgreSQL seulement, **RLS activée et forcée**) |

Reprise de l'existant : une organisation par libellé `org_name` distinct des comptes au plan
`organization`, comptes rattachés avec le rôle `member`. **Aucun org_admin n'est désigné d'office** :
le super_admin le choisit (`admin.html` → Espaces organisations, ou
`PATCH /api/admin/organizations/{id}/members/{user_id}`).

## Rôles (5, module unique `app/permissions.py`)

| Rôle | Portée | Peut |
|---|---|---|
| `super_admin` | global (`users.role` ; l'historique `admin` vaut super_admin, non renommé) | tout, toutes organisations |
| `org_admin` | son organisation | membres, rôles, invitations, documents, journal |
| `legal_editor` | global (bibliothèque publique, phase 4) **ou** son organisation | importer / supprimer les documents privés ; questions |
| `member` | son organisation | questions, « inclure les documents de mon organisation » |
| `read_only` | son organisation | consulter et télécharger les documents ; **pas** de question |

Toutes les routes sensibles passent par `permissions.require(<action>)` ou
`require_super_admin_user`. **L'organisation vient toujours de l'appartenance lue en base**,
jamais d'un paramètre client ; un identifiant (document, membre, invitation) est toujours combiné
à cette organisation : un identifiant forgé d'une autre organisation donne **404**.

Une organisation garde au moins un `org_admin` (rétrogradation ou retrait du dernier : 409).
Retirer un membre ne supprime ni son compte ni son historique.

## Documents privés : trois verrous

1. **Row-Level Security** (`org_isolation`) sur `org_documents`, `org_files`, `document_chunks`,
   `FORCE ROW LEVEL SECURITY` (le propriétaire des tables y est soumis). Politique :
   `organization_id = current_setting('app.current_org')`. L'application pose ce contexte par
   transaction (`set_config(..., true)` = `SET LOCAL`, remis à zéro au commit : pas de fuite entre
   requêtes via le pool). **Sans contexte : aucune ligne visible ni insérable.**
2. **Filtre explicite** `organization_id = ?` dans chaque requête, recherche vectorielle comprise,
   puis revérification en Python (`LawEngine.answer` lève `EngineIsolationError`).
3. **Stockage** : clé `org/<organization_id>/<uuid>/<sha256><ext>`, contenu chiffré
   **AES-256-GCM**, clé par organisation dérivée (HKDF-SHA256) de `ORG_DOCS_ENCRYPTION_KEY`
   (Secret Manager), clé de stockage en donnée associée : un fichier recopié chez une autre
   organisation ne se déchiffre pas.

Import : `POST /api/org/documents?title=…` (corps = fichier, en-tête `X-Filename`), formats et
taille de la bibliothèque (`LAW_MAX_FILE_MB`), extraction pypdfium2/OCR, découpage, filtre
anti-injection (les extraits signalés sont **exclus** de la recherche), embeddings du moteur Droit.
Import **synchrone** en v1 (pas de file) : adapté à des documents de quelques dizaines de pages.

### Moteur Droit : « inclure les documents de mon organisation »

`include_org_documents: true` sur `/api/law/chat` (ou `/api/chat/ask` avec `engine: "law"`).
Refusé avec le moteur Xeer (400), pour un compte sans organisation, un `read_only` ou une offre sans
documents (403). Le mode comparatif **n'inclut jamais** les documents privés.

Les extraits privés (au plus `ORG_DOCS_TOP_K`, 3) s'ajoutent aux passages publics avec
`statut="internal"` ; le prompt précise qu'ils ne sont **pas** des textes de loi. Dans l'interface,
la source s'affiche « Document interne : … — extrait N », nature « document interne de
l'organisation (pas un texte de loi) », sans visionneuse.

## Journal d'audit

`GET /api/audit-logs` : `org_admin` → son organisation seulement (un `organization_id` différent :
403) ; `super_admin` → tout, ou `?organization_id=`. Filtres `action`, `limit` (≤ 500), `before_id`.
Le journal ne contient **jamais** le texte d'une question ni le contenu d'un document. Il contient
l'adresse IP (connexion, actions d'administration) : donnée personnelle, à mentionner dans la
politique de confidentialité. Écriture « au mieux » : une panne du journal ne bloque pas l'action.
L'export PDF (fait dans le navigateur) est déclaré par `POST /api/audit-logs/events`.

## Offres et quotas (configuration, tarifs inchangés)

`config.ORG_PLANS` (surcharge : `XEER_ORG_PLANS_JSON`) : `organization` (offre historique, tout
inclus) et `organization_research` (sans documents privés). **Aucun prix** n'y figure ;
`config.PLANS`, les montants et les intégrations de paiement ne sont pas modifiés (test
`TestOffres`).

Quota : un membre entré par invitation avec un compte gratuit est couvert par l'organisation
(pas de plafond individuel) ; le plafond est le quota mensuel **partagé** de l'organisation s'il est
fixé (somme pondérée `questions_log.llm_calls` des membres actuels). Les comptes au plan
`organization` gardent leur `custom_quota` individuel, comme avant. Les comptes sans organisation
sont inchangés.

## Désigner l'administrateur d'une organisation (phase 9)

Les membres repris des anciens comptes restent « member » : aucun n'est promu automatiquement.
Le super_admin désigne de NOUVEAUX administrateurs depuis l'admin :
- à la création (`admin_email`) : compte existant ⇒ ajouté comme org_admin ; sans compte ⇒
  invitation org_admin (réponse `admin_invitation`, lien affiché une seule fois) ;
- sur une organisation existante : « Ajouter » (compte existant) ou, sans compte, invitation
  (`POST /api/admin/organizations/{id}/invitations`).
Aucun e-mail n'est envoyé (pas de service d'envoi dans le projet) : le lien est à transmettre.
La liste des organisations affiche les administrateurs et les invitations d'administrateur en
attente (« Aucun administrateur » sinon).

## Déploiement

1. Staging : `./deploy/gcp/org-docs-key.sh --apply`, puis `STAGING_ORG_DOCUMENTS="1"` dans
   `config.env` et `./deploy/gcp/staging-deploy.sh --apply`.
2. Vérifier au démarrage l'absence de l'avertissement « rôle SUPERUSER ou BYPASSRLS » dans les
   journaux : sinon la RLS est contournée (le filtre applicatif reste actif).
3. Production : `./deploy/gcp/org-docs-key.sh --production --apply` (révision sans trafic, tag
   `orgdocs`), test, bascule.

Sans `ORG_DOCS_ENCRYPTION_KEY`, tout fonctionne sauf les documents privés (503, onglet masqué).

## Limites et risques

- **Clé maîtresse unique** dans Secret Manager, lue par le service : quiconque obtient la base ET
  ce secret déchiffre les originaux. Pas de KMS/HSM en v1. **Perdre la clé = perdre les originaux.**
  Rotation : ajouter une version, incrémenter `ORG_DOCS_KEY_VERSION` (les anciens fichiers gardent
  leur version dans l'en-tête) — rechiffrement des anciens fichiers non outillé en v1.
- Le **texte extrait** (`document_chunks.text`) n'est pas chiffré applicativement (recherche plein
  texte) : protégé par la RLS et le chiffrement disque de Cloud SQL.
- La RLS ne protège pas contre un rôle SUPERUSER/BYPASSRLS ni contre un accès direct avec le rôle
  propriétaire hors application qui poserait lui-même le contexte.
- Invitations : aucun envoi d'email n'existe dans le projet ; l'org_admin transmet le lien (affiché
  une fois).
- Un compte appartient à une seule organisation en v1.
- `audit_logs` et les tables d'organisation n'ont pas de RLS (lecture filtrée par l'application) ;
  seuls les documents privés en ont.

## Rollback

- Code : `rollback.sh` (révision précédente). Le schéma 0006 est additif : l'ancien code l'ignore.
- Schéma (seulement si nécessaire) : `alembic downgrade 0005_questions_llm_calls` supprime les
  tables de la phase 6 **et leur contenu** (organisations, membres, invitations, journal, documents
  privés). `users.org_name` / `custom_quota` n'ont jamais été modifiés.
