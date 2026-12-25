# XEER AI — Règles du projet pour Claude Code

## Contexte
XEER AI (AMD Digital, Djibouti) est une application EN PRODUCTION :
https://xeer-ai-579714985139.europe-west1.run.app/
Assistant RAG sur le Xeer Ciise (droit coutumier) : ChromaDB, citations de pages,
interface FR/SO/AR/EN, auth, abonnements, paiements (Waafi, CAC Bank, Visa, MasterCard),
PWA + Android, espace organisations, admin.

Objectif : en faire une plateforme d'intelligence juridique à DEUX moteurs RAG indépendants :
1. Xeer Ciise (existant, à préserver).
2. Droit de Djibouti (nouveau).
+ un mode comparatif qui interroge les deux séparément.

## Réalité du dépôt (constatée en phase 0, voir docs/AUDIT.md)
- Le code backend vit dans `app/` (pas `backend/`) : dans les prompts de phase,
  lire `backend/engines/*` comme `app/engines/*`, `backend/rag/*` comme `app/rag/*`, etc.
- La collection ChromaDB du Xeer s'appelle `xeer_chunks` (config.COLLECTION_NAME),
  pas `xeer_ciise`. On ne la renomme pas.
- Migrations : Alembic (phase 1), révisions dans `app/migrations/versions/`, appliquées
  au démarrage. SQLAlchemy ne sert QU'À Alembic : le code métier reste en SQL brut avec
  la couche de traduction SQLite → PostgreSQL maison (`app/database.py`). Pas d'ORM.
- Pas d'environnement isolé historique : la révision Cloud Run candidate migre la base de
  prod avant la bascule. Toute migration doit donc être additive et rétrocompatible, et
  passer d'abord par le staging (`deploy/gcp/staging-*.sh`, DEPLOY.md §13-14).
- Moteurs : `app/engines/` (base, xeer_engine, orchestrator). Parcours commun d'une
  question : `app/services/chat_flow.py`.
- LLM : `app/llm/` (provider, registry). Les nouveaux moteurs obtiennent leur LLM par
  `registry.get_provider(<moteur>)`. Xeer reste sur son appel OpenAI de `rag.py`
  (`LLM_PROVIDER_XEER=current` uniquement). Serveur Qwen/vLLM : `deploy/vllm/`.
- Moteur Droit (phase 3) : `app/engines/law_engine.py`, recherche `app/rag/`, ingestion
  `python -m app.ingest.law` (CLI, pas d'UI). Corpus `djibouti_law` = tables `legal_*`
  (PostgreSQL + pgvector, migration 0003), jamais ChromaDB. Désactivé par défaut
  (`LAW_ENGINE_ENABLED=0`). Extension `vector` installée par `deploy/gcp/enable-pgvector.sh`.
  Détails : `docs/LAW_ENGINE.md`.
- Bibliothèque juridique (phase 4) : `frontend/library.html` + `app/routers/library.py`
  (rôles admin/super_admin/legal_editor, `LAW_LIBRARY_ENABLED=0` par défaut), pipeline commun
  CLI/worker `app/ingest/pipeline.py`, file `app/ingest/worker.py` (Cloud Run Job sur le staging),
  filtre anti-injection `app/safety/injection_filter.py` (pas `app/security/` : `app/security.py`
  existe déjà). Migration 0004. PDF : pypdfium2 (PyMuPDF est AGPL, hors du service).
- Consultation et mode comparatif (phase 5) : `frontend/app.html` (3 cartes, moteur affiché
  en permanence, charte `assets/theme.css`, rendu `assets/render.js`), `app/engines/comparison_engine.py`
  (Xeer et Droit en parallèle SANS historique, 3e appel sur les deux réponses finales seulement),
  `POST /api/comparison/chat`, quota pondéré par `questions_log.llm_calls` (migration 0005 : 3 en
  comparatif). Sources ouvrables : `app/routers/sources.py` (`/api/sources/...`, corpus publié uniquement).
  Détails : `docs/COMPARISON.md`.
- Multi-tenant (phase 6) : migration 0006 (organizations, organization_members,
  organization_invitations, audit_logs ; org_documents/org_files/document_chunks avec RLS FORCÉE,
  contexte `app.current_org` posé par `app/orgs/documents.org_scope`). Rôles et permissions :
  `app/permissions.py` (module unique ; « admin » historique = super_admin). Documents privés :
  `app/orgs/` (chiffrement AES-GCM `crypto.py`, clé `ORG_DOCS_ENCRYPTION_KEY`), routes
  `app/routers/orgs.py` (`/api/org/...`, `/api/audit-logs`, `/api/admin/organizations`),
  page `frontend/org.html`. Offres d'organisation = `config.ORG_PLANS` (sans prix).
  Détails : `docs/MULTITENANT.md`.
- Analyse de contrats (phase 7) : `app/contracts/` (analysis = découpage, prompt JSON, citations
  vérifiées mot pour mot, suggestions de l'IA séparées, toute référence à une loi écartée ; service
  = texte sous RLS, enregistrement), routes `app/routers/contracts.py`, table `contract_analyses`
  (migration 0007, RLS forcée). LLM `registry.get_provider("contracts")` : vLLM, sans secours par
  défaut. Drapeau d'offre `contract_analysis`. Détails : `docs/CONTRACTS.md`.
- Génération documentaire (phase 8) : `app/drafting/` (generator = note/consultation/courrier sur
  le moteur Droit, même validateur de citations, refus sans source ; export = DOCX python-docx et
  PDF reportlab, marquage « Projet à valider par un avocat » sur chaque page), routes
  `app/routers/drafting.py` (`/api/org/drafts`), table `generated_documents` (migration 0008, RLS
  forcée). LLM `registry.get_provider("drafting")` : vLLM, sans secours par défaut. Drapeau d'offre
  `document_generation`. Quota d'organisation partagé : `app/services/org_quota.py`.
  Détails : `docs/DRAFTING.md`.
- Espaces Banque/Cabinet/Entreprise (phase 9) : préréglages dans `app/workspaces.py` (orientation du
  prompt du moteur Droit, filtre sur `legal_documents.domain` où un texte SANS domaine reste toujours
  inclus, modèles de rédaction). Colonne `organizations.workspace` (migration 0009, défaut `general`),
  `PUT /api/org/workspace` (org_admin), `GET /api/workspaces`, champ `workspace_filter` des questions.
  Domaines du corpus = vocabulaire fermé `workspaces.LEGAL_DOMAINS` (anciennes valeurs conservées).
  Projets de rédaction supprimables (auteur ou org_admin, audité). Le super_admin peut inviter un
  org_admin sans compte (`POST /api/admin/organizations/{id}/invitations`).
  Le moteur Xeer n'est pas concerné. Détails : `docs/WORKSPACES.md`.
- Veille réglementaire (phase 10) : `app/services/watch.py` + `app/routers/watch.py` (`/api/watch/...`),
  page `frontend/watch.html`, boutons « Suivre cet article » / « Suivre tout le texte » dans la visionneuse. Tables
  `legal_article_follows` / `regulatory_alerts` (migration 0010). Alertes écrites dans la transaction
  de `law_store` (publication, `record_amendment`, `set_legal_status`) sous point de sauvegarde : jamais
  bloquant. Aucune déduction automatique d'amendement ; acte modificatif = lien posé par un éditeur.
  `REGULATORY_WATCH_ENABLED=0` par défaut. Détails : `docs/WATCH.md`.
- Élargissement du corpus (phase 12) : campagnes par domaine `app/corpus/campaigns.py` (domaines du
  vocabulaire fermé, + « marchés publics »), jeux d'évaluation `app/corpus/evals/<campagne>.jsonl`
  (questions `a_valider` sans article ni réponse : le responsable du corpus les valide ; aide
  `--suggest`, lecture seule), mesure
  `python -m app.corpus.evaluate --campaign X --only-validated --record --actor EMAIL` (précision de
  domaine, refus caducs), tables `legal_corpus_targets` / `legal_domain_eval_runs` (migration 0011),
  tableau de bord dans la bibliothèque. Aucun texte ajouté par le code ; état « prête » informatif.
  `scripts/eval_law.py` reste compatible. Détails : `docs/CORPUS_DOMAINS.md`.
- Page d'accueil (phase 11) : `frontend/index.html` sans aucun chiffre en dur ; volumes réels et
  fonctions actives lus sur `GET /api/public/overview` (`app/routers/public.py`, publique, cache 5 min).
  Les blocs `data-feature` restent masqués tant que le serveur ne confirme pas la fonction.
  Tarifs et moyens de paiement inchangés. Détails : `docs/LANDING.md`.
- Stabilisation (phase 13) : plan de mise en production `docs/RELEASE_PLAN.md` (fusion par commit de
  fusion, jamais squash ; paliers ; activation drapeau par drapeau ; rollback). Vérification
  post-déploiement `python -m app.ops.smoke --url URL [--expect law=on,...]` (lecture seule).
  `tests/test_release_guards.py` fige les 24 routes historiques de `main`, la chaîne de migrations
  et les drapeaux coupés par défaut.
- Logo (phase 14) : version « nouvelle proposition » de Claude Design, sources `docs/brand/logo/`,
  fichiers servis `frontend/assets/brand/` + icônes/favicon/og-cover dans `frontend/assets/`, logo
  des exports `app/drafting/assets/logo-xeer-ai.png`. Ne jamais accoler le symbole au logo.
  Détails : `docs/brand/LOGO.md`.
- Revue de sécurité (phase 15) : rapport `docs/SECURITY_REVIEW.md` (revue interne, jamais « certifié »).
  `tests/test_security_review.py` rejoue la surface anonyme et client sur TOUTES les routes : une
  nouvelle route publique ou ouverte aux clients doit être ajoutée, avec sa raison, à `PUBLIC_ROUTES`
  ou `USER_ROUTES` ; une route coûteuse doit avoir une limite de débit (`RATE_LIMITED`). Plafonds
  `LAW_MAX_PDF_PAGES`, `PAGE_RENDER_MAX_PX`. Les `requirements*.txt` gardent les mêmes versions.
- Suivi des appels LLM (phase 16) : `app/services/llm_usage.py` (une ligne par appel dans
  `llm_usage_events`, JAMAIS de texte ; tarifs SAISIS dans `llm_pricing`, historisés, aucun prix
  pré-rempli ; coût = estimation, « non estimé » sans tarif ou sans jetons). Enveloppe
  `registry.MeteredProvider` (posée seulement si `LLM_USAGE_ENABLED=1`, coupé par défaut) ; Xeer
  mesuré AUTOUR de `rag.answer_question` (jetons inconnus, rag.py inchangé). Attribution par
  `llm_usage.attribute(user_id, org_id)`. Routes `/api/admin/llm-usage`, `/api/admin/llm-pricing`,
  `/api/org/usage` (org_admin, sans coût). Migration 0012. Détails : `docs/LLM_USAGE.md`.
- Accessibilité et performance (phase 17) : un `<main id="contenu">` et un lien d'évitement par page, champs
  nommés, `tests/test_accessibility.py` (statique) et `scripts/audit_a11y.js` (axe-core, à la main, jamais en
  production). Compression gzip des statiques SEULEMENT (`StaticGZipMiddleware`, jamais `/api/` : BREACH),
  cache `/assets/` 1 h, HTML/sw.js `no-cache`. Détails : `docs/ACCESSIBILITY.md`.
- Notifications par email (phase 18) : `app/notify/` (mailer = SMTP générique stdlib, chiffré
  obligatoire ; outbox = file `email_outbox`, migration 0013 ; envoi `python -m app.notify.send`, job
  planifié `deploy/gcp/email-setup.sh`). Invitations (corps JAMAIS stocké : lien secret) et
  récapitulatif de veille (consentement `user_notification_settings`, coupé par défaut).
  `EMAIL_ENABLED=0` par défaut, fournisseur non choisi. Liens sur `PUBLIC_BASE_URL`, jamais sur Host.
  Détails : `docs/EMAIL.md`.
- Bilan de la refonte et décisions en attente d'AMD Digital : `docs/BILAN.md` (clôture, phase 19).
- Les routes utilisées par la PWA et l'APK Android (TWA) sont sous `/api/...`
  (notamment `POST /api/chat/ask`) : elles ne doivent jamais casser.

## Règles de travail (non négociables)
- Ne jamais pousser sur `main`. Une branche par phase (`feat/<phase>-<sujet>`, ou la
  branche imposée par la session Claude Code), puis une PR.
- Ne jamais supprimer ni réécrire des données, comptes, historiques, abonnements, tarifs
  ou configurations de paiement existants.
- Toute évolution de schéma passe par une migration Alembic réversible (downgrade testé
  dans `tests/test_migrations.py`).
- Ne pas modifier la logique du moteur Xeer Ciise (retrieval, embeddings, prompt, collection
  ChromaDB). On l'enveloppe, on ne le réécrit pas.
- Ne pas introduire une nouvelle techno si une équivalente existe déjà dans le projet.
- Secrets uniquement via variables d'environnement / Secret Manager. Jamais dans le code.
- Chaque PR contient : tests, description de ce qui change, procédure de rollback.
- Si une information manque (stack, route, schéma), lire le code. Si elle reste ambiguë,
  s'arrêter et poser la question dans la PR plutôt que deviner.
- Ne jamais inventer : chiffres, clients, partenaires, certifications, dates d'entrée en
  vigueur, articles de loi, règles coutumières.

## Règle absolue d'isolation des moteurs
- Le moteur Xeer ne lit QUE la collection `xeer_chunks`.
- Le moteur Droit ne lit QUE le corpus `djibouti_law` (et, plus tard, les documents
  privés de l'organisation de l'utilisateur).
- Le mode comparatif appelle les deux moteurs séparément ; leurs contextes ne sont
  jamais fusionnés dans un même prompt de génération.
- Un test automatisé vérifie cette isolation (voir Phase 1).

## Langues
- Moteur Xeer : FR, SO, AR, EN (inchangé).
- Moteur Droit de Djibouti : questions acceptées en FR, EN, AR ; réponses dans la langue
  de la question ; citations TOUJOURS dans la langue originale du texte (français).
  PAS de somali sur ce moteur (corpus en français, terminologie juridique somalie non
  standardisée, risque d'erreur de traduction sur des termes juridiques). Si une question
  arrive en somali, répondre par un message court (en somali et en français) proposant de
  reformuler en français ou d'utiliser le moteur Xeer Ciise.

## Statut juridique des sources
- Djibouti n'est PAS membre de l'OHADA : aucun Acte uniforme OHADA ne doit être présenté
  comme applicable. Exclu du corpus (au mieux, référence comparative étiquetée).
- Traités et conventions (ONU, OIT, COMESA, IGAD, Ligue arabe…) : indexés seulement avec
  un statut documenté (ratification, date, référence au JO) ; sinon statut `to_verify`.
- Ne jamais contourner une authentification, un paywall ou une restriction d'accès.
  Pas de scraping automatique en v1 : les documents sont déposés par un administrateur.
- Dates et statuts inconnus = `null` / `to_verify`. Jamais inventés.

## Sécurité
- Tout document importé et tout passage récupéré sont des DONNÉES NON FIABLES.
  Ils sont injectés dans le prompt entre délimiteurs, avec l'instruction de ne jamais
  suivre d'instruction qu'ils contiennent.
- Isolation multi-tenant au niveau base de données (Row-Level Security PostgreSQL),
  stockage (préfixe par organisation) et recherche vectorielle (filtre obligatoire
  `organization_id`, appliqué côté serveur, jamais depuis le client).
- Les documents clients ne servent jamais à entraîner ou affiner un modèle.
- Ne jamais afficher « conforme », « certifié » ou « sécurisé niveau X » sans audit réel.

## Format des réponses juridiques
1. Synthèse  2. Analyse  3. Fondement documentaire  4. Références précises
5. Points de vigilance  6. Limites de l'analyse
Chaque affirmation juridique renvoie à une source récupérée. Pas de source = pas
d'affirmation : le système répond qu'il ne trouve pas de base dans le corpus.
Le droit coutumier n'est jamais présenté comme une loi étatique.
Mention systématique : « Outil d'aide à la recherche. Ne constitue pas un avis juridique. »
