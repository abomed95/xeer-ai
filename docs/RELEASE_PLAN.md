# Plan de mise en production (phase 13 : stabilisation)

Ce document organise le passage en production des phases 0 à 12, livrées en 13 PR brouillon
empilées. Il n'ajoute aucune fonction. Principe : **déployer le code avec tous les drapeaux
coupés, vérifier que rien ne change pour les clients actuels, puis activer fonction par fonction**,
d'abord sur le staging, avec une vérification automatique à chaque étape.

> Outil d'aide à la recherche. Ne constitue pas un avis juridique. Ce plan ne fixe aucune date :
> le calendrier est à décider par AMD Digital.

## 1. Les PR, dans l'ordre de fusion

| PR | Branche | Contenu | Migration |
|---|---|---|---|
| #15 | `claude/ecstatic-wright-xqjkg9` | Phase 0 : CLAUDE.md, audit (docs uniquement) | — |
| #16 | `feat/phase1-engines` | Socle multi-moteurs, Alembic, staging | 0001, 0002 |
| #17 | `feat/phase2-llm-provider` | Couche LLM interchangeable, vLLM | — |
| #18 | `feat/phase3-law-engine` | Moteur Droit (pilote) | 0003 (**pgvector requis**) |
| #19 | `feat/phase4-legal-library` | Bibliothèque juridique | 0004 |
| #20 | `feat/phase5-ui-comparison` | Consultation à trois moteurs, comparatif | 0005 |
| #21 | `feat/phase6-multitenant` | Organisations, RLS, documents privés | 0006 |
| #22 | `feat/phase7-contract-analysis` | Analyse de contrats | 0007 |
| #23 | `feat/phase8-document-generation` | Génération documentaire | 0008 |
| #24 | `feat/phase9-workspaces` | Espaces Banque/Cabinet/Entreprise | 0009 |
| #25 | `feat/phase10-regulatory-watch` | Veille réglementaire | 0010 |
| #26 | `feat/phase11-landing` | Page d'accueil | — |
| #27 | `feat/phase12-corpus-domains` | Campagnes de corpus | 0011 |
| #28 | `feat/phase13-stabilization` | Ce plan, vérification post-déploiement, garde-fous | — |
| #29 | `feat/phase14-brand-logo` | Logo, icônes PWA, exports | — |
| #30 | `feat/phase15-security-review` | Revue de sécurité, plafonds, dépendances installables | — |
| #31 | `feat/phase16-llm-usage` | Suivi des appels LLM, tarifs saisis | 0012 |
| #32 | `feat/phase17-accessibility` | Accessibilité (axe WCAG 2.1 AA), compression, cache | — |
| #33 | `feat/phase18-email-notifications` | Notifications par email (invitations, veille) | 0013 |
| #34 | `feat/phase19-closing` | Bilan, décisions en attente (`docs/BILAN.md`) | — |

**Méthode de fusion : « Create a merge commit », jamais « Squash ».** Une fusion écrasée (squash)
réécrit l'historique de la branche fusionnée : chaque PR suivante, qui contient ces commits,
afficherait alors des conflits sur tout ce qui précède. Après chaque fusion, GitHub rebascule la PR
suivante sur `main` si la branche fusionnée est supprimée ; sinon, changer sa base à la main.

**Option plus simple** : fusionner chaque PR dans sa base (#27 dans #26, puis #26 dans #25…),
puis seulement #15 dans `main`. Une seule fusion touche `main`, mais aussi un seul gros déploiement.
La méthode ci-dessus (de #15 vers la dernière PR) permet de s'arrêter à n'importe quel palier.

**Paliers d'arrêt possibles** : chaque PR se déploie avec ses drapeaux coupés. On peut donc
mettre en production jusqu'à #21 (organisations) et attendre avant #22. Un seul palier impose un
prérequis : **#18 exige l'extension `vector` en production** (voir 2).

## 2. Prérequis, une seule fois

| Prérequis | Commande | À faire avant |
|---|---|---|
| Base fermée au public, rôle applicatif sans SUPERUSER ni BYPASSRLS | `./deploy/gcp/harden-db.sh` | #21 (la RLS en dépend) |
| Staging | `./deploy/gcp/staging-setup.sh --apply` | tout |
| Extension pgvector, staging puis production | `./deploy/gcp/enable-pgvector.sh --apply` puis `--apply --target=prod` | #18 |
| Sauvegarde à la demande de la base de production | `gcloud sql backups create --instance=xeer-pg` | chaque palier avec migration |

**Sans l'extension `vector`, toute révision issue de #18 ou d'une PR suivante échoue au démarrage.**
Le trafic reste alors sur l'ancienne révision : pas de panne, mais pas de déploiement non plus.

## 3. Procédure par palier

Pour chaque palier, d'abord sur le staging, puis en production :

```bash
# 1. Staging : construire et déployer la branche (les migrations s'appliquent au démarrage)
./deploy/gcp/staging-deploy.sh --apply
URL=$(gcloud run services describe xeer-ai-staging --region=europe-west1 --format='value(status.url)')

# 2. Vérification automatique (lecture seule, aucun appel LLM, aucun quota consommé)
python -m app.ops.smoke --url "$URL" \
  --header "X-Serverless-Authorization: Bearer $(gcloud auth print-identity-token)" \
  --expect law=off,regulatory_watch=off

# 3. Vérification manuelle : connexion, une question au Xeer (PWA et APK), historique, paiement
#    en mode sandbox.

# 4. Production : sauvegarde, puis déploiement habituel (cloudbuild.yaml, DEPLOY.md §6)
gcloud sql backups create --instance=xeer-pg
python -m app.ops.smoke --url https://xeer-ai-579714985139.europe-west1.run.app \
  --expect law=off,regulatory_watch=off
```

**Avant le premier palier**, lancer le script une fois sur la production actuelle pour garder
une référence. Le 24/12/2026, sur la révision de `main` :
- les 6 routes historiques contrôlées répondaient comme attendu, dont `POST /api/chat/ask` (401) ;
- seuls échouaient les éléments que `main` n'a pas encore : `/library.html`, `/org.html`,
  `/watch.html` et `/api/public/overview`.

Le script attend le démarrage à froid de Cloud Run (`--wait`, 60 s par défaut).

Le script échoue (code 1) si :
- une route de la PWA ou de l'APK a disparu ou répond 5xx ;
- une nouvelle route est accessible sans authentification ;
- une page ou le service worker manque ;
- la vue publique n'a pas sa structure ;
- une fonction n'est pas dans l'état attendu par `--expect`.

Le mode démo et le stockage non persistant sont signalés en avertissement (WARN).
Avec `--token` (jeton d'un compte de test), il vérifie aussi `/api/auth/me` et `/api/engines`, en
lecture seule. Le jeton n'est jamais écrit dans le rapport.

## 4. Activation fonction par fonction

Chaque activation se fait d'abord sur le staging, puis en production, suivie du script avec
`--expect` mis à jour. Ordre conseillé, car chaque fonction s'appuie sur la précédente :

| # | Fonction | Activation | Vérifier avec | Couper sans rollback |
|---|---|---|---|---|
| 1 | Bibliothèque (éditeurs) | `law-ingest-job.sh --apply`, `LAW_LIBRARY_ENABLED=1` | page `/library.html`, un import | `LAW_LIBRARY_ENABLED=0` |
| 2 | Moteur Droit | textes pilotes publiés, embeddings configurés, `LAW_ENGINE_ENABLED=1` | `--expect law=on,comparison=on`, jeu `tests/eval` | `LAW_ENGINE_ENABLED=0` |
| 3 | Documents privés | `org-docs-key.sh --apply`, absence de l'alerte « BYPASSRLS » dans les journaux | `--expect org_documents=on` | retirer le secret `ORG_DOCS_ENCRYPTION_KEY` |
| 4 | Analyse de contrats | serveur vLLM joignable (aucun repli vers un service tiers par défaut) | `--expect contract_analysis=on` | retirer `contract_analysis` de `XEER_ORG_PLANS_JSON` |
| 5 | Rédaction, espaces | moteur Droit actif, vLLM | `--expect document_generation=on,workspaces=on` | retirer `document_generation` des offres |
| 6 | Veille réglementaire | `REGULATORY_WATCH_ENABLED=1` | `--expect regulatory_watch=on` | `REGULATORY_WATCH_ENABLED=0` |
| 7 | Campagnes de corpus | rien à activer (dans la bibliothèque) | tableau de bord | — |
| 8 | Suivi des appels LLM | `LLM_USAGE_ENABLED=1`, puis tarifs saisis dans `/admin.html` | une question, puis la section « Appels aux modèles de langage » | `LLM_USAGE_ENABLED=0` |
| 9 | Emails | fournisseur SMTP choisi, domaine authentifié (SPF/DKIM/DMARC), `email-setup.sh --apply`, `EMAIL_ENABLED=1` + `PUBLIC_BASE_URL` | email de test dans `/admin.html`, puis une invitation | `EMAIL_ENABLED=0` + planification en pause |

Sur le staging, les drapeaux passent par `deploy/gcp/config.env` (`STAGING_LAW_ENGINE_ENABLED`,
`STAGING_LAW_LIBRARY_ENABLED`, `STAGING_ORG_DOCUMENTS`, `STAGING_REGULATORY_WATCH`, `STAGING_LLM_USAGE`,
`STAGING_EMAIL`).

**Ne pas activer le moteur Droit en production** tant que :
- les textes pilotes ne sont pas publiés et validés par un humain ;
- le jeu d'évaluation n'a pas été mesuré sur le staging (`docs/CORPUS_DOMAINS.md`).

## 5. Rollback

Du plus léger au plus lourd ; on s'arrête au premier niveau qui suffit.

1. **Couper une fonction** : son drapeau ou son offre (tableau du 4). Effet au prochain déploiement
   de la configuration, sans changer de code.
2. **Revenir à la révision précédente** : `./deploy/gcp/rollback.sh <révision> --apply`, effet en
   quelques secondes. Toutes les migrations 0001 à 0013 sont additives : l'ancienne révision
   fonctionne sur le nouveau schéma, qu'on laisse en place.
3. **Annuler une migration** : seulement si une table nouvelle pose problème, et après sauvegarde.
   Commande : `alembic downgrade <révision précédente>`, depuis Cloud Shell (DEPLOY.md §13).
   **Cela supprime les données de la phase concernée** : organisations, documents privés,
   analyses, projets, suivis, plan de corpus, journal des appels LLM et tarifs saisis,
   file d'emails. Aucune ligne des comptes, de l'historique Xeer, des
   abonnements ni des paiements n'est supprimée. Deux annulations retirent seulement une colonne
   ajoutée par la refonte : `conversations.engine` (0002) et `questions_log.llm_calls` (0005).
   Les autres ne touchent que des tables nouvelles.
4. **Revenir sur le code dans le dépôt** : `git revert -m 1 <commit de fusion>` sur `main`, dans une
   nouvelle PR. Ne jamais réécrire l'historique de `main`.

## 6. Notes de version (à publier au moment voulu)

Pour les utilisateurs actuels, rien ne change tant que les drapeaux restent coupés :
- même moteur Xeer Ciise, même collection, même prompt ;
- mêmes routes pour la PWA et l'APK ;
- mêmes tarifs et moyens de paiement.

Seuls changent, visibles dès le déploiement :
- la nouvelle page d'accueil (#26), qui n'affiche que des volumes lus en direct ;
- l'interface de consultation (#20), qui affiche le moteur en permanence ;
- le nouveau logo (#29), les corrections d'accessibilité et des pages plus légères (#32).

Fonctions activables ensuite, une par une :
- moteur Droit de Djibouti et mode comparatif ;
- bibliothèque juridique avec validation humaine ;
- espace organisations : rôles, invitations, quotas partagés, journal d'audit ;
- documents privés chiffrés et isolés par organisation ;
- analyse de contrats ;
- génération de notes, consultations et courriers, marqués « Projet à valider par un avocat » ;
- espaces Banque, Cabinet et Entreprise ;
- veille réglementaire ;
- campagnes d'élargissement du corpus ;
- suivi des appels LLM et coûts estimés ;
- notifications par email (invitations, récapitulatif de veille).

Numéro de version : `APP_VERSION` vaut toujours `4.2.0`. Le choix du numéro de cette version est
laissé à AMD Digital ; ce plan ne le change pas.

## 7. Garde-fous automatiques (`tests/test_release_guards.py`)

- Les 24 routes de `main` au moment de la refonte existent toujours, dont `POST /api/chat/ask`.
- La chaîne de migrations est linéaire : une seule tête, chaque révision suit la précédente.
- Les drapeaux sont coupés par défaut, le Xeer reste sur son appel OpenAI historique
  (`LLM_PROVIDER_XEER=current`), et les documents privés sont fermés sans clé.
- Le script de vérification détecte une route absente, une route ouverte, une erreur 5xx et un état
  de fonction inattendu. Sans jeton, il n'envoie que des GET et deux POST anonymes, refusés.

## 8. Limites

- Le script vérifie que les routes répondent comme prévu, pas que les réponses sont justes. La
  qualité juridique se mesure avec les jeux d'évaluation (`docs/CORPUS_DOMAINS.md`).
- Il ne pose aucune question au LLM : une clé OpenAI invalide ou un serveur vLLM tombé passent
  inaperçus. Le test manuel du 3 (une vraie question) reste nécessaire.
- Il ne teste ni l'APK sur un appareil, ni les paiements réels : ils restent à tester à la main.
- La liste des routes historiques est un relevé figé de `main` : une route ajoutée plus tard sur
  `main` hors de ces PR n'y figure pas.
