# Bilan de la refonte XEER AI (phases 0 à 18)

État au 25/12/2026. Ce document clôt la série de PR et rassemble **ce qui reste à décider ou à faire
par AMD Digital**. Rien n'est fusionné ni déployé : toutes les PR sont en brouillon.

## 1. Ce qui a été construit

Mesuré sur la dernière branche : 645 tests collectés en SQLite, dans 27 fichiers. Une partie n'est
exécutée qu'avec PostgreSQL + pgvector. Diff par rapport à `main` : 238 fichiers.

| Phase | PR | Fonction | Drapeau / condition | Documentation |
|---|---|---|---|---|
| 0 | #15 | Audit, règles du projet | — | `docs/AUDIT.md`, `CLAUDE.md` |
| 1 | #16 | Socle multi-moteurs, Alembic, staging | — | `DEPLOY.md` §13-14 |
| 2 | #17 | Couche LLM interchangeable, vLLM | `LLM_PROVIDER_*` | `deploy/vllm/` |
| 3 | #18 | Moteur Droit de Djibouti | `LAW_ENGINE_ENABLED=0` | `docs/LAW_ENGINE.md` |
| 4 | #19 | Bibliothèque juridique, validation humaine | `LAW_LIBRARY_ENABLED=0` | `docs/LAW_ENGINE.md` |
| 5 | #20 | Consultation à trois moteurs, comparatif | suit le moteur Droit | `docs/COMPARISON.md` |
| 6 | #21 | Organisations, RLS, documents privés chiffrés | clé `ORG_DOCS_ENCRYPTION_KEY` | `docs/MULTITENANT.md` |
| 7 | #22 | Analyse de contrats | offre `contract_analysis` + vLLM | `docs/CONTRACTS.md` |
| 8 | #23 | Génération documentaire | offre `document_generation` + vLLM | `docs/DRAFTING.md` |
| 9 | #24 | Espaces Banque / Cabinet / Entreprise | suit le moteur Droit | `docs/WORKSPACES.md` |
| 10 | #25 | Veille réglementaire | `REGULATORY_WATCH_ENABLED=0` | `docs/WATCH.md` |
| 11 | #26 | Page d'accueil (aucun chiffre en dur) | visible dès le déploiement | `docs/LANDING.md` |
| 12 | #27 | Campagnes d'élargissement du corpus | dans la bibliothèque | `docs/CORPUS_DOMAINS.md` |
| 13 | #28 | Plan de mise en production, vérification post-déploiement | — | `docs/RELEASE_PLAN.md` |
| 14 | #29 | Logo, icônes, exports | visible dès le déploiement | `docs/brand/LOGO.md` |
| 15 | #30 | Revue de sécurité interne, plafonds | — | `docs/SECURITY_REVIEW.md` |
| 16 | #31 | Suivi des appels LLM, coûts estimés | `LLM_USAGE_ENABLED=0` | `docs/LLM_USAGE.md` |
| 17 | #32 | Accessibilité, compression, cache | visible dès le déploiement | `docs/ACCESSIBILITY.md` |
| 18 | #33 | Notifications par email | `EMAIL_ENABLED=0` | `docs/EMAIL.md` |
| clôture | #34 | Ce bilan, vérification post-déploiement étendue | — | ce fichier |

**Invariants tenus dans chaque PR** (vérifiés par des tests automatiques) :
- **Moteur Xeer Ciise** : inchangé (collection `xeer_chunks`, prompt, appel OpenAI de `rag.py`).
- **Routes historiques** : les 24 routes de `main` existent toujours, dont `POST /api/chat/ask`
  (PWA et APK).
- **Isolation** :
  - chaque moteur ne lit que son corpus ;
  - le comparatif ne fusionne jamais les contextes ;
  - les documents privés sont isolés par RLS forcée.
- **Base** : migrations 0001 à 0013 additives et réversibles. Aucune donnée existante n'est
  supprimée ni réécrite.
- **Tarifs et paiements** : inchangés.

## 2. Décisions en attente (AMD Digital)

| # | Décision | Où elle bloque | Proposition |
|---|---|---|---|
| 1 | **Numéro de version** (`APP_VERSION` = 4.2.0) | notes de version | 5.0.0 (refonte majeure), à valider |
| 2 | **Calendrier de fusion** : palier par palier ou d'un bloc | mise en production | palier par palier (`RELEASE_PLAN.md` §1) |
| 3 | **Fournisseur SMTP** et adresse d'expéditeur | emails (#33) | au choix ; domaine à authentifier (SPF/DKIM/DMARC) |
| 4 | **Politique de conservation** : file d'emails, journal des appels LLM, journal d'audit | RGPD et données personnelles | à fixer, puis tâche de purge |
| 5 | **Textes pilotes du corpus Droit** et validation des jeux d'évaluation | activation du moteur Droit | par le responsable du corpus (jeux `a_valider`) |
| 6 | **Serveur vLLM** (hébergement, modèle, coût) | analyse de contrats, rédaction | `deploy/vllm/` ; aucun repli vers un tiers par défaut |
| 7 | **Tarifs des modèles** à saisir | coûts estimés (#31) | depuis les factures ; aucun prix pré-rempli |
| 8 | **Offres d'organisation** et prix | vente aux organisations | `config.ORG_PLANS` sans prix ; tarifs à décider |

## 3. Actions humaines avant activation

Dans l'ordre de `docs/RELEASE_PLAN.md` §2 et §4 :
1. Installer l'extension `vector` en production (`enable-pgvector.sh`), **avant la fusion de #18**.
2. Fusionner palier par palier avec un commit de fusion, jamais un squash. Lancer
   `python -m app.ops.smoke --url …` après chaque déploiement.
3. Activer chaque fonction sur le staging, puis en production, drapeau par drapeau.
4. Faire relire par un juriste :
   - les réponses du moteur Droit sur les textes pilotes ;
   - les modèles de rédaction ;
   - les avertissements.
5. Tester avec de vrais utilisateurs :
   - un lecteur d'écran (NVDA ou VoiceOver) ;
   - l'interface en arabe ;
   - l'APK Android, après la mise à jour du service worker (`xeer-ai-v10`).

## 4. Ce qui n'a pas été fait (hors périmètre ou volontairement écarté)

- **Pas d'audit de sécurité externe ni de test d'intrusion** : la phase 15 est une revue interne.
  Aucune mention « certifié » ou « conforme ».
- **Pas d'audit d'accessibilité manuel** : la phase 17 repose sur un outil automatique, qui
  détecte environ un tiers des problèmes.
- **Pas de scraping** : les documents sont déposés par un administrateur (règle du projet).
- **Pas de KMS** (service de gestion de clés) pour la clé des documents privés : décision de
  phase 7, la clé est dans Secret Manager.
- **Pas d'emails dans d'autres langues que le français**, pas de suivi des rebonds (#33).
- **Pas de purge automatique** des journaux (décision n° 4).

## 5. Vérification finale

Sur la branche de clôture, l'application complète (phases 1 à 18) a été démarrée en local en mode
démo SQLite, puis vérifiée par `python -m app.ops.smoke` :
- 0 échec ;
- 2 avertissements attendus : mode démo, base non PostgreSQL ;
- toutes les routes historiques et nouvelles répondent comme prévu, y compris celles des phases
  16 et 18, ajoutées au script.

Ce contrôle **ne remplace pas** celui du staging sur PostgreSQL, avec un vrai modèle.
