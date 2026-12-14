# Fiche technique — Xeer AI

*AMD Digital IA (Djibouti) · audit du dépôt `abomed95/xeer-ai`, branche `claude/nifty-lovelace-41gkmh`, dernier commit `07d532e` (8 décembre 2026) · rédigée le 14 décembre 2026.*

**Méthode.** Tout ce qui suit vient du code, de la configuration, de la documentation du dépôt (`README.md`, `AUDIT.md`, `DEPLOY.md`, `SECURITY.md`) ou de mesures faites pendant l'audit (lecture seule). Les mesures sont indiquées par « *mesuré* ». Ce que le dépôt ne justifie pas est marqué **[à confirmer]** et repris dans les questions en fin de document.

**Lexique rapide.**
- *RAG* (Retrieval-Augmented Generation, « génération appuyée sur une recherche ») : le système cherche d'abord des passages dans des textes validés, puis un modèle de langage rédige la réponse à partir de ces passages.
- *LLM* (Large Language Model) : le modèle de langage qui rédige le texte.
- *Embedding* : représentation numérique du sens d'un texte (un vecteur de nombres) ; deux textes proches en sens ont des vecteurs proches.
- *Base vectorielle* : base de données qui retrouve les textes dont le vecteur est le plus proche de celui de la question.
- *Chunk* : morceau de texte découpé pour l'indexation.

---

## 1. Vue d'ensemble

| Élément | Valeur constatée | Source |
|---|---|---|
| Version de l'application | 4.2.0 | `app/config.py` ; `/api/health` en ligne |
| Architecture | Un seul service web (API + pages) en Python, base de données relationnelle, moteur RAG embarqué | `app/main.py`, `Dockerfile` |
| Parcours d'une question | `POST /api/chat/ask` → contrôle du quota → embedding de la question → ChromaDB (8 voisins, 5 gardés) → OpenAI → enregistrement → réponse + sources | `app/routers/chat.py`, `app/services/rag.py` |
| En ligne | `https://xeer-ai-579714985139.europe-west1.run.app` — *mesuré* le 14/12/2026 : HTTP 200 ; `/api/health/ready` = `ready: true`, base `ok`, RAG `ok` | test HTTP |
| Historique | 44 commits ; auteurs : Abobaker Mohamed (18), assistant de code Claude (26) ; le README mentionne aussi l'usage de Codex (OpenAI) | `git log`, `README.md` |

---

## 2. Langages et frameworks

| | |
|---|---|
| **Ce que c'est** | Backend **Python 3.12** (image Docker) avec **FastAPI 0.162.5** (framework web d'API) et **Uvicorn 0.54.0** (serveur). Accès aux données en **SQL écrit à la main**, avec une petite couche maison qui traduit les requêtes SQLite vers PostgreSQL. Frontend en **HTML/CSS/JavaScript sans framework** (« vanilla »), servi par FastAPI. |
| **Pourquoi** | [à confirmer] Le dépôt ne justifie pas le choix de FastAPI ni l'absence de framework frontend. |
| **Alternative** | Django (plus de fonctions intégrées, dont un ORM — outil qui génère le SQL — et des migrations) ; un framework frontend (React, Vue). |
| **Limite** | Pas d'outil de migration de schéma ; trois pages HTML de 390 à 850 lignes qui mélangent structure, style et code (`AUDIT.md` §7). La politique de sécurité du navigateur (CSP) doit donc autoriser le code « en ligne » (`SECURITY.md` §4). |

---

## 3. Modèle d'IA (génération)

| | |
|---|---|
| **Ce que c'est** | **OpenAI, par API** (pas de modèle local), modèle **`gpt-4o-mini`** par défaut, réglable par la variable `OPENAI_MODEL`. Confirmé en production par `/api/health` (`llm_model: gpt-4o-mini`). Réglages : température 0,1 (réponses peu variables), 500 jetons de réponse au maximum, délai de 30 s, 1 nouvelle tentative. Les 6 derniers messages de la conversation sont transmis pour le contexte. |
| **Pourquoi** | Le code le dit : « multilingue (somali/arabe/français/anglais), économique et disponible » (`app/config.py`). `gpt-4o` est cité comme option « qualité supérieure », environ quinze fois plus cher (`DEPLOY.md` §8). |
| **Alternative** | Modèle ouvert hébergé soi-même (famille Llama, Mistral, Qwen…) : pas de dépendance à un fournisseur ni d'envoi des questions à l'étranger, mais un serveur avec GPU et une qualité en somali à vérifier. Autres API (Anthropic, Google). |
| **Limite** | Dépendance à un fournisseur unique ; chaque question est envoyée à OpenAI (voir §10) ; coût par question ; pas de solution de repli automatique si l'API est indisponible (le client reçoit « service momentanément indisponible »). La qualité réelle du modèle en somali n'a pas été évaluée dans le dépôt. |

---

## 4. Base de textes (corpus)

| | |
|---|---|
| **Ce que c'est** | Un seul ouvrage : le PDF scanné `data/raw/Xeer dhaqameed xeer ciise.pdf` (78 Mo), versionné dans le dépôt. Chaîne hors ligne (`scripts/`) : **OCR** (reconnaissance optique de caractères : transformer l'image d'une page en texte) avec PyMuPDF + Tesseract → nettoyage → **131 pages** de texte en somali (`data/pages/clean`). Des traductions automatiques français et anglais existent (`data/pages/fr`, `data/pages/en`, via Google Traduction par `deep-translator`) mais **ne sont pas indexées** : l'index ne contient que le somali. |
| **Pourquoi** | Choix de l'OCR documenté et mesuré : Tesseract n'a **aucun modèle somali** ; le réglage « anglais » restitue correctement l'alphabet latin du somali ; ajouter l'arabe dégrade le résultat. Conclusion écrite dans le code : la limite vient de la qualité du scan, pas des réglages (`scripts/extract_text.py`). |
| **Alternative** | Saisie ou relecture humaine du texte ; un meilleur scan ; un OCR commercial ; collecte de sources orales transcrites. |
| **Limite** | Des erreurs d'OCR subsistent (reconnu dans les conditions d'utilisation). Un seul livre = une seule version du Xeer ; pas de relecture humaine du texte numérisé documentée [à confirmer]. **Droits d'utilisation et de diffusion du livre : non documentés** — `AUDIT.md` pose déjà la question [à confirmer]. |

---

## 5. Recherche : découpage, embeddings, base vectorielle

| | |
|---|---|
| **Découpage** | Par paragraphes ; les paragraphes qui ressemblent à du bruit d'OCR sont écartés (moins de 40 caractères, moins de 45 % de lettres, trop de symboles, majorité de « mots » de 1-2 lettres) ; les paragraphes voisins sont fusionnés jusqu'à 900 caractères ; un bloc de moins de 120 caractères est écarté. Chaque bloc est préfixé « Bogga N – Xeer Ciise » (*bogga* = page) et garde son numéro de page en métadonnée. *Mesuré* : **173 blocs indexés**, 3 écartés ; longueur moyenne 1 850 caractères, maximum 5 220 (un paragraphe long n'est jamais coupé). |
| **Embeddings** | Modèle **local** `sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2` (~460 Mo), téléchargé au moment de la construction et **embarqué dans l'image** ; en production, l'accès à HuggingFace est interdit (`HF_HUB_OFFLINE=1`). |
| **Base vectorielle** | **ChromaDB 1.5.9**, en mode embarqué (fichiers sur disque, pas de serveur), collection `xeer_chunks`, reconstruite à chaque construction de l'image. |
| **Recherche** | La question est convertie en vecteur ; les 8 blocs les plus proches sont lus ; un filtre de bruit en retire ; tri par distance puis par mots communs ; **5 blocs** sont transmis au modèle. |
| **Pourquoi** | Embarquer modèle et index : « aucune dépendance à HuggingFace au démarrage, pas de téléchargement à la première question » (`Dockerfile`, `DEPLOY.md` §1). Le choix de ce modèle d'embeddings et de ChromaDB n'est pas justifié dans le dépôt [à confirmer]. |
| **Alternative** | Embeddings par API (ramènerait l'instance de 2 Go à 512 Mo, `AUDIT.md` §9) ; un modèle d'embeddings plus grand ; recherche hybride avec mots-clés (BM25) ; base vectorielle dans PostgreSQL (pgvector). |
| **Limite** | **Aucun seuil de pertinence** : la recherche renvoie toujours les 5 blocs « les moins éloignés », même pour une question sans rapport. Le modèle d'embeddings, généraliste, n'a pas été évalué sur le somali juridique [à confirmer]. Les blocs longs risquent d'être tronqués par le modèle d'embeddings, qui accepte une longueur d'entrée limitée [à vérifier]. Le modèle en mémoire impose 2 Gio et un démarrage lent (*mesuré* le 14/12 : 32 s pour la première page après une période d'inactivité). |

---

## 6. Sources et citations

| | |
|---|---|
| **Ce que c'est** | Les 5 blocs sont transmis au modèle sous la forme « [Source i – Bogga N] ». La consigne impose de répondre **uniquement** à partir de ces extraits et de **terminer par la page citée** (« 📌 Xigasho : bogga N »). L'API renvoie aussi, pour chaque bloc, la page, un extrait de 500 caractères et la distance ; l'interface les affiche sous la réponse (« 📌 N source(s) — pages citées », dépliable). |
| **Pourquoi** | Permettre la vérification : « la citation de page est fournie précisément pour vous permettre de vérifier » (`frontend/conditions.html`). |
| **Alternative** | Citation par phrase, vérifiée par programme ; afficher le passage exact du livre au lieu d'une synthèse. |
| **Limite** | La page citée dans le texte est écrite par le modèle : **aucun contrôle automatique** ne vérifie qu'elle correspond à une source réellement fournie. **Écart avec le principe « citer, ne jamais interpréter »** : la consigne actuelle demande au modèle de « synthétiser », « expliquer » et dire « pourquoi c'est important » (structure Définition / Explication / Importance), et de traduire les sources somaliennes — c'est une reformulation, pas une citation. [à confirmer : faut-il resserrer la consigne ?] |

---

## 7. Comportement quand il n'y a pas de source

| | |
|---|---|
| **Ce que c'est** | Deux mécanismes. 1) Si **tous** les blocs trouvés sont écartés comme bruit, un message fixe est renvoyé, dans la langue de la question (en français : « Aucune information suffisante n'a été trouvée dans le corpus pour répondre à cette question »), sans appel à OpenAI. 2) Sinon, la consigne interdit d'inventer (« N'invente jamais rien qui n'y figure pas ») et demande de signaler un hors-sujet en une phrase. |
| **Pourquoi** | Principe fondateur du projet (énoncé par l'équipe) : dire « je n'ai pas de source » plutôt qu'inventer. |
| **Alternative** | Seuil de distance minimal : en dessous, réponse fixe « je n'ai pas de source » sans appeler le modèle ; liste de refus validée par les experts. |
| **Limite** | Faute de seuil (§5), le cas 1 est rare : **le refus repose surtout sur l'obéissance du modèle à la consigne**, ce qui ne garantit pas l'absence d'invention. Aucun test automatique ne mesure ce comportement (§11). C'est le premier point à renforcer avant un usage réel. |

---

## 8. Langues

| | |
|---|---|
| **Ce que c'est** | Questions et réponses en **somali, arabe, français, anglais**. La langue est détectée par le code (écriture arabe, ou mots-outils fréquents de chaque langue), puis imposée au modèle par une consigne rédigée dans cette langue. Les termes propres au Xeer (*odayaal*, *magta*, *xeer*…) restent en somali avec une courte explication. L'interface est en **français** (zone de saisie bilingue français/arabe). |
| **Pourquoi** | Documenté : sources toutes en somali, une question en français ou en anglais recevait sinon une réponse en somali (`app/services/rag.py`, commit `1557cf7`). |
| **Alternative** | Indexer aussi des traductions relues ; détecteur de langue dédié. |
| **Limite** | Les réponses en français, anglais et arabe sont des **traductions faites par le modèle** à partir du somali, non relues. Détection par listes de mots : une question très courte ou mélangée peut être mal classée (le modèle décide alors seul). Pas de dialectes ni d'oral. Interface non traduite en somali [à confirmer]. |

---

## 9. Interface

| | |
|---|---|
| **Ce que c'est** | Application web installable (**PWA** : site web qui s'installe comme une application sur téléphone) avec page d'accueil, espace de discussion (historique, copier, export PDF, 👍/👎 par réponse), pages légales, tableau de bord administrateur (utilisateurs, abonnés, revenus, questions, devis). Paquet Android (APK) décrit dans `docs/MOBILE_APK.md`. |
| **Connexion faible** | Le *service worker* (script qui met des fichiers en cache dans le navigateur) garde l'interface hors ligne ; **les questions exigent le réseau** (l'API n'est jamais mise en cache). Réponse limitée à 500 jetons, donc légère. |
| **Pourquoi** | [à confirmer] Le dépôt ne justifie pas le choix PWA plutôt qu'une application native. |
| **Alternative** | Application native ; canal WhatsApp ou SMS ; mode hors ligne avec le livre consultable localement. |
| **Limite** | Pas de réponse hors ligne ; premier accès lent après inactivité (§12) ; accessibilité et usage sur petits téléphones non testés avec des utilisateurs [à confirmer]. |

---

## 10. Données personnelles

| | |
|---|---|
| **Ce qui est collecté** | E-mail, nom, mot de passe **haché** (PBKDF2-SHA256, 260 000 itérations, sel par compte), questions (500 premiers caractères dans le journal des questions ; texte complet dans l'historique des conversations), notes 👍/👎, paiements, demandes de devis. |
| **Transmis à un tiers** | Question + extraits + 6 derniers messages envoyés à **OpenAI** (sous-traitant). La politique de confidentialité demande de ne pas saisir d'informations sensibles. |
| **Droits** | Suppression des conversations immédiate depuis l'application ; suppression du compte sur demande sous 30 jours (`frontend/confidentialite.html`). Pas de cookie publicitaire ; jeton de session dans le stockage local du navigateur. |
| **Limite** | Durée de conservation du journal des questions non fixée (`SECURITY.md` §7). **La politique de confidentialité nomme encore DigitalOcean (Francfort, UE) comme hébergeur, alors que la production tourne sur Google Cloud (europe-west1)** : à mettre à jour [à confirmer]. Cadre légal djiboutien applicable [à confirmer]. Pas de vérification d'e-mail ni de second facteur administrateur. |

---

## 11. Tests existants

| | |
|---|---|
| **Ce que c'est** | **116 tests automatisés** `pytest`, *mesuré* le 14/12/2026 : **116 réussis** en 14 s. Fichiers : sécurité, durcissement HTTP, paiements, parcours client, garde-fous IA, langue. Ils tournent en mode démonstration (réponses simulées) sur SQLite. Le pipeline de déploiement (`cloudbuild.yaml`) lance les tests avant chaque mise en ligne. |
| **Limite** | **Aucun test ne mesure la qualité des réponses** : ni justesse, ni fidélité aux sources, ni refus sans source. Le moteur RAG réel n'est pas exercé par les tests. L'évaluation prévue (30 questions test relues par 2 connaisseurs, objectif ≥ 80 % de réponses correctes) **n'existe pas encore dans le dépôt** ; ses résultats sont [à confirmer]. |

---

## 12. Hébergement

| | |
|---|---|
| **Ce que c'est** | **Google Cloud**, région `europe-west1` (Belgique) : **Cloud Run** (1 service, 1 vCPU, 2 Gio, une seule instance maximum), **Cloud SQL PostgreSQL 16** (`db-f1-micro`, sauvegarde quotidienne), **Secret Manager** (secrets), **Artifact Registry** (images), **Cloud Build** (construction : tests → image → révision sans trafic → contrôle → bascule), **Cloud Logging**. Image ≈ 3,3 Go avec modèle et index. Scripts de déploiement et de retour arrière dans `deploy/gcp/`. Anciennes cibles encore décrites : DigitalOcean (production précédente) et Render (démo). |
| **Pourquoi** | Documenté (`DEPLOY.md` §1) : un seul processus sert API et pages ; l'application parle déjà PostgreSQL ; une seule instance car la limitation de débit est tenue en mémoire. Pourquoi Google Cloud plutôt que DigitalOcean, et pourquoi l'Europe : [à confirmer]. |
| **Alternative** | Hébergement à Djibouti ou en Afrique de l'Est (latence, souveraineté des données) [à confirmer : offres disponibles] ; maintien sur DigitalOcean. |
| **Limite** | **Démarrage à froid** : avec zéro instance permanente, la première question après une période creuse attend le chargement du modèle (*mesuré* : 32 s pour la page d'accueil le 14/12). `db-f1-micro` n'a ni engagement de disponibilité ni haute disponibilité. Une seule instance = pas de montée en charge sans passer les compteurs de débit dans un service partagé (Redis). |

---

## 13. Coûts visibles

| Poste | Estimation écrite dans `DEPLOY.md` §8 (non vérifiée sur la grille tarifaire) |
|---|---|
| Google Cloud, sans instance permanente | ≈ 12 à 20 $/mois |
| Google Cloud, avec 1 instance permanente | ≈ 25 à 35 $/mois |
| OpenAI `gpt-4o-mini` | de l'ordre de 0,001 $ par question (~3 000 jetons) ; `gpt-4o` ≈ 15 fois plus |
| Garde-fous de coût | 200 questions/jour/utilisateur ; 20 questions/minute ; question ≤ 2 000 caractères ; réponse ≤ 500 jetons |

Tarifs prévus dans le code : **Gratuit** 3 questions/mois · **Premium** 10 $/mois, illimité · **Organisation** sur devis. Paiements Waafi, CAC Bank, Visa/MasterCard, **en mode test (sandbox)** en production (*mesuré*). Factures réelles : [à confirmer].

**Limite** : les formats de rappel de Waafi et CAC Bank sont des hypothèses sans documentation contractuelle (`SECURITY.md` §1) ; aucun paiement réel n'a été testé.

---

## 14. Dépendances et licences

| Composant | Licence (métadonnées du paquet, *mesuré*) | Usage |
|---|---|---|
| Code Xeer AI | **MIT** (© 2026 Abobaker Mohamed) | tout le dépôt |
| FastAPI | MIT | production |
| Uvicorn, python-dotenv | BSD-3-Clause | production |
| requests, openai (SDK), chromadb, sentence-transformers | Apache-2.0 | production |
| psycopg, psycopg-pool | **LGPL-3.0** (utilisation comme bibliothèque sans modification : compatible) | production |
| email-validator | Unlicense | production |
| PyMuPDF | **AGPL-3.0 ou licence commerciale** | **scripts hors ligne seulement**, absent de l'image de production |
| pytesseract, deep-translator | Apache-2.0, MIT | scripts hors ligne |
| Modèle d'embeddings MiniLM | [à vérifier sur la fiche du modèle] | production |
| Modèle `gpt-4o-mini` | conditions d'utilisation de l'API OpenAI | service externe |
| **Livre source (PDF)** | **[à confirmer]** | corpus |

Versions **figées** dans `requirements*.txt`. Point de vigilance (`SECURITY.md` §8) : 4 avis de sécurité ouverts sur chromadb 1.5.9, sans correctif publié ; exposition jugée limitée (mode embarqué, lecture seule, aucune écriture d'utilisateur dans l'index).

---

## 15. Synthèse des choix

| Choix | Raison (si documentée) | Limite principale |
|---|---|---|
| RAG plutôt que réentraînement | [à confirmer] | Ne vaut que ce que vaut la recherche (pas de seuil) |
| `gpt-4o-mini` par API | Multilingue, économique, disponible | Dépendance OpenAI, données envoyées hors de Djibouti |
| Embeddings MiniLM local, embarqué | Pas d'appel externe, pas de téléchargement | 2 Gio de mémoire, démarrage à froid |
| ChromaDB embarqué | [à confirmer] | Avis de sécurité ouverts |
| OCR Tesseract « eng » | Mesuré : meilleur réglage disponible | Erreurs du scan source |
| Index somali seul | [à confirmer] | Réponses non somaliennes = traductions non relues |
| PWA | [à confirmer] | Pas de réponse hors ligne |
| Cloud Run + Cloud SQL | Un processus, PostgreSQL déjà supporté | Une instance, base sans haute disponibilité |

---

## 16. Questions pour Aboubaker

1. **Droits du livre** : qui détient les droits du PDF *Xeer dhaqameed xeer ciise* ? Avez-vous une autorisation écrite pour l'indexer et le diffuser (il est versionné dans le dépôt) ? Titre exact, auteur, éditeur, année ?
2. **Pourquoi RAG plutôt que fine-tuning** (réentraînement du modèle) : quelle est votre justification ? (Le dépôt ne l'écrit pas.)
3. **Pourquoi OpenAI** plutôt qu'un modèle ouvert hébergé localement ? Un test d'autres modèles en somali a-t-il été fait ?
4. **Pourquoi ce modèle d'embeddings et ChromaDB** ? Un test de qualité de la recherche en somali a-t-il été fait ?
5. **Relecture du texte OCR** : les 131 pages ont-elles été relues par un connaisseur ?
6. **Consigne « citer, ne pas interpréter »** : voulez-vous que je propose une consigne plus stricte (citation du passage, sans section « Importance ») et un seuil de pertinence ? (Rien n'a été modifié dans le dépôt.)
7. **Évaluation** : les 30 questions test et les 2 relecteurs existent-ils déjà ? Qui sont-ils (rôle, sans nom si vous préférez) ? Date et résultats ?
8. **Hébergement** : pourquoi Google Cloud et la région Europe ? DigitalOcean est-il arrêté ? La politique de confidentialité doit-elle être mise à jour ?
9. **Coûts réels** : montant des factures Google Cloud et OpenAI des derniers mois ?
10. **Utilisateurs et revenus** : chiffres actuels (comptes, questions posées, abonnés) ?
11. **Cadre légal** : loi djiboutienne sur les données personnelles applicable ? Durée de conservation des questions ?
12. **Paiements** : contrats marchands Waafi / CAC Bank signés ou en cours ?
13. **Interface en somali** : prévue ?
