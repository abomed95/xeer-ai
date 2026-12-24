# Revue de sécurité — phase 15

Revue interne du code des phases 1 à 14, faite le 24/12/2026 avant la mise en production
(`docs/RELEASE_PLAN.md`). **Ce n'est ni un audit externe, ni un test d'intrusion, ni une
certification** : c'est une relecture du code, une série de balayages automatisés et des
correctifs testés. Elle complète `SECURITY.md` (revue OWASP de la phase 4).

Méthode : lecture des routeurs, services et requêtes SQL ; balayage de **toutes** les routes
OpenAPI sans jeton puis avec un compte client ordinaire (SQLite et PostgreSQL, toutes les
fonctions activées) ; recherche des interpolations HTML côté navigateur ; `pip-audit` ; recherche
de secrets par motifs dans le code et tout l'historique git.

## 1. Synthèse

| # | Sujet | Constat | Gravité estimée | État |
|---|---|---|---|---|
| F1 | Import PDF | Aucun plafond de pages : un PDF de dizaines de milliers de pages occupait le processus (texte + OCR page par page). | Moyenne (déni de service par un compte autorisé) | **Corrigé** |
| F2 | Rendu des pages | `render_page_png` rendait à l'échelle 1,5 sans borne : une page aux dimensions démesurées (MediaBox de plusieurs mètres) donnait une image de plusieurs gigaoctets en mémoire. | Moyenne (un PDF publié ou déposé suffit) | **Corrigé** |
| F3 | Journal d'export | `POST /api/audit-logs/events` acceptait n'importe quel `conversation_id` / `analysis_id` : un utilisateur pouvait inscrire au journal l'export d'une ressource d'autrui. Pas de limite de débit. | Faible (pollution du journal, aucune fuite) | **Corrigé** |
| F4 | Limites de débit | Absentes sur l'import de documents (organisation, bibliothèque), le rendu d'images de pages, l'envoi et l'acceptation d'invitations. | Faible à moyenne | **Corrigé** |
| F5 | Téléchargement des originaux | Un fichier HTML déposé était renvoyé en pièce jointe sans CSP propre : protégé par `Content-Disposition: attachment` et `nosniff`, sans seconde barrière. | Faible | **Durci** |
| F6 | Dépendances | `requirements.txt` n'était **pas installable** : `reportlab==5.1.3` exige `pillow>=13`, figé en 12.3.0. `requirements-dev.txt` n'installait ni `openai`, ni `cryptography`, ni `python-docx`, ni `reportlab` : l'étape de tests de `cloudbuild.yaml` échouait (26 tests), donc aucune image n'était construite. | Haute pour le déploiement (pas une faille) | **Corrigé** |
| F7 | `/api/health` | Expose le modèle LLM, le mode de paiement et la présence de la clé OpenAI (constat M9 de `docs/AUDIT.md`). | Faible (information) | **Conservé** : route historique lue par les scripts de déploiement |
| F8 | Avis de vulnérabilité | chromadb, orjson (dépendance de chromadb), pillow : voir §6. | Variable | **Non corrigé** : pas de version corrigée publiée |

Aucune fuite de données entre organisations, aucune élévation de privilège et aucune injection SQL
ou XSS n'ont été trouvées. Cela ne prouve pas leur absence (§8).

## 2. Isolation des organisations

- **Base.** `org_documents`, `org_files`, `document_chunks`, `contract_analyses` et
  `generated_documents` sont sous Row-Level Security **forcée** (migrations 0006 à 0008). Le
  contexte `app.current_org` est posé par `app/orgs/documents.org_scope` dans la transaction ; les
  requêtes filtrent AUSSI explicitement sur `organization_id` (double barrière).
- **Recherche vectorielle.** Le filtre `organization_id` vient du membre authentifié côté serveur,
  jamais d'un paramètre client.
- **Stockage.** Fichiers chiffrés AES-256-GCM, une clé dérivée (HKDF) par organisation, préfixe de
  chemin par organisation.
- **Vérifié.** Les tests `tests/test_organisations.py`, `test_contracts.py`, `test_drafting.py`
  (marqueur `pg`) tentent la lecture croisée ; les balayages de cette phase n'ont rien trouvé.
- **Résiduel.** Le rôle PostgreSQL de l'application ne doit être ni superutilisateur ni
  `BYPASSRLS` : l'un ou l'autre ignore la RLS (le propriétaire des tables, lui, y reste soumis grâce
  à `FORCE`). `deploy/gcp/harden-db.sh`, prérequis du palier #21 du plan de mise en production,
  remplace l'utilisateur Cloud SQL (membre de `cloudsqlsuperuser`) par un rôle ordinaire. À
  vérifier après coup : `SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = current_user;`
  doit renvoyer `f | f`. Le filtre explicite sur `organization_id` protège même si ce n'est pas le cas.

## 3. Permissions, route par route

- **Anonyme.** Seules répondent sans jeton : `/api/health`, `/api/health/ready`,
  `/api/public/overview`, `/api/billing/plans`, `/api/engines`, connexion, inscription, formulaire
  de contact organisation et webhooks de paiement (signés). Toutes les autres renvoient 401/403.
- **Compte client ordinaire.** Il n'accède qu'à ses propres données (profil, historique de
  paiements, conversations, alertes de veille) et aux données publiques (corpus publié, pages du
  Xeer, préréglages d'espaces). Les routes d'administration, de bibliothèque et de gestion
  d'organisation lui sont refusées.
- **Garde-fou ajouté.** `tests/test_security_review.py` rejoue ces deux balayages sur toutes les
  routes à chaque exécution. **Une nouvelle route publique ou accessible aux clients fait échouer
  le test** tant qu'elle n'est pas ajoutée, avec sa raison, à `PUBLIC_ROUTES` ou `USER_ROUTES`.
- Les rôles d'organisation (org_admin, legal_editor, member, read_only) passent tous par
  `app/permissions.py` ; un super_admin n'est jamais rétrogradé par l'écran des éditeurs.

## 4. Injection de consignes

Tous les moteurs passent les contenus récupérés entre délimiteurs, déclarés comme DONNÉES NON
FIABLES, avec échappement des balises :

| Moteur | Délimiteurs | Échappement |
|---|---|---|
| Droit (`law_engine.py`) | `<question>`, `<passages>` / `<passage id=…>` | `citations.escape_passage` |
| Comparatif (`comparison_engine.py`) | `<analyse_xeer>`, `<analyse_droit>` | balises retirées des deux réponses, `<`/`>` neutralisés dans la question |
| Contrats (`contracts/analysis.py`) | `<contrat>` / `<extrait id=…>` | `_escape` ; extraits signalés par le filtre exclus |
| Rédaction (`drafting/generator.py`) | `<passages>` | `citations.escape_passage` |
| Import (`ingest/pipeline.py`, `orgs/documents.py`) | — | `app/safety/injection_filter.py` signale les passages suspects |

Seconde barrière : les citations sont vérifiées mot pour mot contre les passages récupérés ;
une réponse qui cite autre chose est rejetée. **Résiduel** : l'injection se contient, elle ne se
supprime pas. Aucun moteur n'a d'outil ni d'accès en écriture ; le pire cas reste une réponse
fausse ou hors sujet, que la vérification des citations rend visible sans l'empêcher.

## 5. Fichiers importés

- **Déjà en place.** Taille plafonnée en flux (`LAW_MAX_FILE_MB`), extension ET signature
  vérifiées, DOCX lu par `zipfile` avec plafond de taille décompressée (bombe zip), XML analysé
  par ElementTree (pas d'entités externes), PDF protégé par mot de passe refusé (jamais
  contourné), aucun fichier exécuté, noms de fichiers encodés dans `Content-Disposition`.
- **Ajouté (F1).** `LAW_MAX_PDF_PAGES` (2 000 par défaut) : au-delà, l'import est refusé avec un
  message clair, par la CLI, la file de la bibliothèque et l'espace organisation.
- **Ajouté (F2).** `PAGE_RENDER_MAX_PX` (3 000 par défaut) : le plus grand côté d'une image de
  page ne le dépasse jamais, quelle que soit la page (bibliothèque, visionneuse du corpus,
  pages du Xeer). L'OCR est borné à 6 000 px. Une page A4 garde exactement son rendu actuel.
- **Ajouté (F5).** Les originaux téléchargés portent `Content-Security-Policy: sandbox` et
  `Cache-Control: private, no-store`.
- **Résiduel.** pypdfium2 (PDFium) analyse des fichiers non fiables dans le processus du service :
  une faille de PDFium toucherait le service. L'import de la bibliothèque tourne dans un Cloud Run
  Job distinct sur le staging ; l'import d'organisation reste dans le service.

## 6. Dépendances

`pip-audit` sur `requirements.txt` (après correction de F6) :

| Paquet | Avis | Exposition | État |
|---|---|---|---|
| chromadb 1.5.9 | PYSEC-2026-311, -3813, -3814, -3815 | Mode embarqué, lecture seule, aucune entrée utilisateur écrite dans l'index, aucun serveur Chroma exposé | Aucune version corrigée publiée ; inchangé depuis la phase 4 |
| orjson 3.13.0 (via chromadb) | PYSEC-2026-4403 à -4406 | Le code de l'application n'importe pas orjson ; chromadb l'utilise en interne | Aucune version corrigée publiée |
| pillow 13.0.0 | CVE-2026-137940 (`ImageMath`, division `INT32_MIN / -1`) | L'application n'utilise pas `ImageMath` | Aucune version corrigée publiée |

Les fichiers `requirements*.txt` ont désormais les mêmes versions partout ; un test le vérifie,
ainsi que les contraintes des paquets figés entre eux (ce qui aurait détecté F6).
Relancer `pip-audit -r requirements.txt` à chaque mise à jour et dès qu'une version corrigée sort.

## 7. Limites de débit, en-têtes, secrets

- **Débit.** Nouvelles limites par utilisateur : import d'un document d'organisation 30/h,
  dépôt bibliothèque 60/h, invitations 50/h, acceptation d'invitation 10 par 10 min, journal
  d'export 60/min, images de pages 120/min (compteur commun aux trois routes). Toutes les routes
  coûteuses sont listées dans `RATE_LIMITED` et vérifiées par test.
  **Limite** : compteurs en mémoire, par instance Cloud Run. Avec N instances, le débit réel peut
  atteindre N fois la limite ; un compteur partagé (base ou Redis) serait nécessaire pour une
  garantie stricte.
- **En-têtes.** Inchangés et vérifiés : CSP (`'unsafe-inline'` restant, voir `SECURITY.md` §4),
  HSTS, `X-Frame-Options: DENY`, `nosniff`, `Referrer-Policy`, `Permissions-Policy`,
  `no-store` sur l'API, CORS fermé par défaut.
- **Secrets.** Aucun secret trouvé dans le code ni l'historique (recherche par motifs, pas un outil
  spécialisé : activer le *secret scanning* de GitHub). Le démarrage en production est refusé
  avec la clé de signature par défaut, une clé de moins de 32 caractères ou le mot de passe
  administrateur de démonstration. `ORG_DOCS_ENCRYPTION_KEY` passe par Secret Manager ; sa perte
  rend les documents privés illisibles (pas de KMS, décision de la phase 7).

## 8. Non vérifié

- Aucun test d'intrusion, aucune analyse dynamique (DAST) ni fuzzing des analyseurs de fichiers.
- La production n'a pas été sondée au-delà de la vérification en lecture seule de la phase 13.
- Le moteur Droit, l'analyse de contrats et la rédaction n'ont pas été exercés avec le vrai modèle
  vLLM : les tests utilisent des fournisseurs scriptés.
- La configuration IAM de GCP (comptes de service, accès au bucket, Secret Manager) n'a pas été
  relue : elle n'est pas dans le dépôt.
- Les intégrations de paiement en mode `live` n'ont jamais été appelées.

Cette revue ne permet d'afficher aucune mention « conforme », « certifié » ou « sécurisé » :
seul un audit externe le permettrait.

## 9. Rollback

Aucune migration. Revenir à la révision Cloud Run précédente suffit. Les nouveaux plafonds se
desserrent sans redéploiement de code : `LAW_MAX_PDF_PAGES`, `PAGE_RENDER_MAX_PX`, ou
`RATE_LIMIT_ENABLED=0` (coupe toutes les limites, y compris historiques : à éviter).
