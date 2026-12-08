# 02 — Livrables du Parcours 3, remplis pour Xeer AI

> **Hypothèses chiffrées** : tous les montants sont des estimations de travail, marquées *(H)*.
> Avant le jury, remplacez-les par vos chiffres réels (factures cloud, devis, résultats de tests).
> Un jury pardonne une hypothèse prudente annoncée comme telle ; il ne pardonne pas un chiffre
> inventé qu'on ne sait pas justifier.
>
> Taux utilisé : **1 USD = 177,72 DJF** (parité fixe).

---

## 1. Diagnostic de maturité du prototype

### Problème résolu
Le **Xeer Ciise**, droit coutumier de la communauté Ciise (Issa), se transmet surtout oralement et
dans de rares documents peu accessibles. Les jeunes, les étudiants en droit, les juristes, les ONG et
la diaspora n'ont **aucun moyen simple, fiable et dans leur langue** de le consulter.

### Grille de maturité

| Dimension | État actuel | Note /5 | Preuve |
|---|---|---|---|
| Technique | Plateforme complète : RAG, comptes, quotas, paiements, admin, PWA + APK | 4 | Code, 79+ tests automatisés, déploiement Cloud Run / DigitalOcean |
| Données | 1 ouvrage numérisé (131 pages), OCR + nettoyage + traduction | 3 | `data/pages/clean` — corpus encore **unique** |
| IA | Réponses citées par page, détection de langue (so/ar/fr/en), garde-fous | 4 | `app/services/rag.py`, `tests/test_garde_fous_ia.py` |
| Utilisateurs | Testé par l'équipe et quelques proches | 2 | → tests du 11 déc. à mener |
| Marché | Prix fixé (freemium 0 / 10 $ / sur devis), pas encore de clients payants | 2 | Paiements en mode *sandbox* (simulé) |
| Juridique | CGU, confidentialité, mentions légales rédigées | 3 | `frontend/conditions.html` etc. |
| Légitimité culturelle | Pas encore de validation formelle par des anciens/okal | 1 | **Point faible n°1 à traiter** |

**Niveau global : TRL 6** (démontré en environnement représentatif) → objectif **TRL 7** à 90 jours
(premiers clients réels, paiements Waafi en production).

### Forces / faiblesses (à dire franchement au jury)
- ✅ Produit **qui fonctionne en direct**, multilingue, sources vérifiables.
- ✅ Coût marginal très faible (~0,001 $ par question avec `gpt-4o-mini`).
- ⚠️ Corpus limité à un seul ouvrage → réponses parfois partielles.
- ⚠️ OCR du somali imparfait → relecture humaine nécessaire.
- ⚠️ Dépendance à un fournisseur de modèle (OpenAI) → prévoir un modèle de secours (`docs/MODEL_BACKUP.md`).

---

## 2. Utilisateurs, besoins et fonctions

### Personas

| Persona | Profil | Besoin (Job To Be Done) | Frustration actuelle | Prêt à payer ? |
|---|---|---|---|---|
| **Hodan, 22 ans** | Étudiante en droit, Université de Djibouti | Comprendre le Xeer pour un mémoire, citer une source | Aucun texte en ligne, pas de références de page | Faible → plan gratuit, offre université |
| **Me Abdi, 41 ans** | Avocat / juriste, Djibouti-ville | Vérifier une règle coutumière (diya, réparation) avant une médiation | Doit consulter des anciens, long et non traçable | Oui → Premium 10 $ |
| **Okal Ahmed, 67 ans** | Ancien, médiateur coutumier | Transmettre, voir le Xeer respecté | Peur de la déformation par la technologie | Non → **partenaire validateur** |
| **Fatouma, 35 ans** | Diaspora (Canada/France/Éthiopie) | Expliquer ses racines à ses enfants, en français/anglais | Barrière de langue, éloignement | Oui → Premium, paiement carte |
| **ONG / institution** | Programme justice, médiation, PNUD, ministère | Former des médiateurs, documenter les pratiques | Pas d'outil de référence | Oui → **offre Organisation** |

### User stories prioritaires (MoSCoW)

| Priorité | User story | État |
|---|---|---|
| **Must** | En tant qu'étudiante, je veux poser une question en français et voir **la page source**, afin de la citer | ✅ |
| **Must** | En tant qu'utilisateur somalophone, je veux poser ma question **en somali** et recevoir la réponse en somali | ✅ |
| **Must** | En tant qu'avocat, je veux **payer par Waafi**, afin de ne pas avoir besoin de carte bancaire | ✅ (sandbox) |
| **Must** | En tant qu'utilisateur, je veux que l'IA **dise « je ne sais pas »** quand le corpus ne contient pas la réponse | ✅ garde-fous |
| **Should** | En tant qu'utilisateur, je veux **dicter** ma question à la voix | ✅ (nouvelle interface, selon navigateur) |
| **Should** | En tant qu'ancien, je veux **signaler une erreur** et proposer une correction | 👍/👎 existant → circuit de correction à créer |
| **Could** | En tant que membre de la diaspora, je veux **écouter** la réponse (synthèse vocale) | ⏳ |
| **Could** | En tant qu'ONG, je veux un **tableau de bord** des questions fréquentes | ⏳ |
| **Won't (pour l'instant)** | Conseil juridique personnalisé engageant la responsabilité | ❌ volontairement exclu |

### Besoins non fonctionnels
Réponse < 8 s · fonctionne en 3G · 4 langues dont l'arabe en écriture droite-à-gauche · données
hébergées de façon sécurisée (mots de passe hachés PBKDF2, HTTPS) · coût par question < 0,01 $.

---

## 3. Proposition de valeur

### Value Proposition Canvas (côté client → côté offre)

| Client | | Offre Xeer AI |
|---|---|---|
| **Tâches** : comprendre une règle, la citer, la transmettre | ↔ | **Produit** : assistant conversationnel sur le corpus du Xeer Ciise |
| **Problèmes** : source introuvable, langue, temps, doute sur la fiabilité | ↔ | **Solutions** : recherche sémantique, 4 langues, **citation de page**, réponse en secondes |
| **Gains** : fierté culturelle, crédibilité d'un mémoire ou d'une médiation | ↔ | **Créateurs de gains** : historique, export PDF, validation par les anciens (à venir) |

### Phrase de valeur (à apprendre par cœur)
> **« Xeer AI rend le Xeer Ciise consultable en quelques secondes, dans votre langue, avec la page
> source à l'appui — pour que ce patrimoine soit compris, cité et transmis sans être déformé. »**

### Positionnement
Face à **ChatGPT généraliste** : il ne connaît pas le corpus et invente → Xeer AI répond **uniquement
depuis le corpus** et cite. Face aux **anciens** : Xeer AI ne les remplace pas, il **prolonge** leur
parole et leur donne un rôle de validateurs.

---

## 4. Business Model Canvas

| Bloc | Xeer AI |
|---|---|
| **Segments** | Étudiants & enseignants (droit, anthropologie) · juristes & médiateurs · diaspora Ciise/somalie · institutions (justice, universités, ONG, bailleurs) |
| **Proposition de valeur** | Accès fiable, multilingue, sourcé au Xeer Ciise ; préservation numérique du patrimoine |
| **Canaux** | Web + PWA + APK Android · WhatsApp · Facebook/TikTok · universités · associations de la diaspora |
| **Relation client** | Self-service, assistance WhatsApp, communauté de contributeurs, comptes dédiés pour organisations |
| **Revenus** | **Freemium** : 0 $ (3 questions/mois) · **Premium 10 $/mois** (≈ 1 777 DJF) · **Organisation sur devis** (H : 150–500 $/mois) · plus tard : licences universitaires, subventions patrimoine |
| **Ressources clés** | Corpus numérisé et nettoyé · pipeline OCR/RAG · fondateur ingénieur IA · relation avec les anciens |
| **Activités clés** | Numérisation et enrichissement du corpus · amélioration du modèle · validation communautaire · vente B2B |
| **Partenaires clés** | Anciens/okal et notables · Université de Djibouti · CLE · Waafi, CAC Bank · OpenAI / Google Cloud · ONG justice & culture |
| **Structure de coûts** | Cloud (≈ 12–35 $/mois) · API IA (≈ 0,001 $/question) · commissions paiement (H : 2–3 %) · numérisation · marketing · temps de développement |

---

## 5. Architecture et feuille de route technique

### Schéma (à recopier sur une diapositive)

```
 Utilisateur (web · PWA · APK Android)
        │  HTTPS
        ▼
 ┌──────────────────────── API FastAPI (Cloud Run) ───────────────────────┐
 │ Auth (PBKDF2 + jetons signés) · Quotas · Paiements · Admin             │
 │                                                                        │
 │  Question ──► Détection de langue ──► Embedding (MiniLM multilingue)   │
 │                                         │                              │
 │                                         ▼                              │
 │                               ChromaDB (corpus 131 pages)              │
 │                                         │ 5 meilleurs passages         │
 │                                         ▼                              │
 │              LLM OpenAI (gpt-4o-mini) + prompt « réponds uniquement    │
 │              depuis ces extraits, cite les pages, sinon dis-le »       │
 │                                         │                              │
 │  Réponse + sources ◄────────────────────┘                              │
 └──────────────┬────────────────────────────────────┬────────────────────┘
                ▼                                    ▼
   PostgreSQL (Cloud SQL) : comptes,         Waafi · CAC Bank · Visa/MC
   conversations, paiements, feedback        (webhooks signés)

 Hors ligne : PDF ─► OCR (PyMuPDF + Tesseract) ─► nettoyage ─► traduction ─► index vectoriel
```

### Choix techniques justifiés
- **RAG plutôt que fine-tuning** (*réentraînement du modèle*) : moins cher, mise à jour du corpus
  instantanée, et surtout **citations vérifiables**.
- **Build vs buy** : on achète le LLM (API), on construit ce qui fait la différence (corpus, pipeline, interface).
- **PWA + APK** : une seule base de code, installable sans Play Store, adaptée aux réseaux mobiles.

### Feuille de route technique

| Période | Jalons |
|---|---|
| **Déc. 2026** | Nouvelle interface (style assistant moderne), logo, dictée vocale, déploiement Cloud Run |
| **Janv. 2027** | Paiement Waafi **en production** · jeu d'évaluation de 50 questions · tableau de bord qualité |
| **Févr. 2027** | Enrichissement du corpus (2ᵉ source + enregistrements oraux d'anciens transcrits) · circuit de correction validé par un comité d'anciens |
| **Mars 2027** | Modèle de secours (open source hébergé) · synthèse vocale somali · offre Organisation outillée |

### Risques techniques et parades

| Risque | Parade |
|---|---|
| Hallucination | RAG strict, citations obligatoires, refus si pas de passage pertinent, tests automatisés de garde-fous |
| Panne / hausse de prix OpenAI | Plafond quotidien (`XEER_DAILY_QUESTION_CAP`), modèle de secours documenté |
| Fuite de données | Mots de passe hachés, secrets dans Secret Manager, HTTPS, pas de données sensibles demandées |
| Mauvaise qualité OCR somali | Relecture humaine, correction par la communauté |

---

## 6. Plan de tests utilisateurs

**Objectif** : vérifier que 5 profils différents trouvent une réponse fiable en moins de 2 minutes.
**Date** : vendredi 11 déc. (journée libre) · **Durée** : 20 min/personne · **Lieu** : CLE ou à domicile + 1 appel vidéo diaspora.

| # | Hypothèse à vérifier | Indicateur | Seuil de réussite |
|---|---|---|---|
| H1 | Un nouvel utilisateur crée un compte seul | Taux de réussite | ≥ 80 % |
| H2 | Il obtient une réponse utile à sa propre question | Note d'utilité /5 | ≥ 4 |
| H3 | Il comprend et ouvre la page source | Taux d'ouverture des sources | ≥ 60 % |
| H4 | La réponse en somali est compréhensible | Note de qualité de langue /5 (somalophones) | ≥ 3,5 |
| H5 | Il recommanderait Xeer AI | **NPS** | > 0 |
| H6 | Il paierait 10 $/mois | % « oui » ou « peut-être » | ≥ 30 % des non-étudiants |

**Tâches données au testeur** (sans aide) :
1. Créez un compte. 2. Posez une question sur un sujet que vous connaissez. 3. Vérifiez d'où vient
la réponse. 4. Posez la même question dans une autre langue. 5. Trouvez comment passer à Premium.

**Questions de fin** : « Qu'est-ce qui vous a gêné ? » · « Qu'est-ce qui manque ? » · « Combien
paieriez-vous ? » · « Note de 0 à 10 : recommanderiez-vous ? »

**Évaluation de l'IA (hors utilisateurs)** : 30 questions de référence rédigées avec un connaisseur
du Xeer → mesurer **exactitude**, **citation correcte**, **refus justifié** quand la réponse n'est pas
dans le corpus.

**Fiche de résultats à présenter** :

| Testeur | Profil | Tâches réussies /5 | Utilité /5 | NPS 0-10 | Verbatim |
|---|---|---|---|---|---|
| T1 | | | | | |
| … | | | | | |

---

## 7. Coûts de développement et budget

### Coût unitaire d'une question *(H)*
`gpt-4o-mini` : ~3 000 jetons d'entrée + ~500 de sortie ≈ **0,001 $** par question.
Un abonné Premium très actif (100 questions/mois) coûte ≈ **0,10 $** d'IA.

### Charges mensuelles de fonctionnement (OPEX) *(H)*

| Poste | $/mois | DJF/mois |
|---|---|---|
| Google Cloud (Cloud Run + Cloud SQL + stockage) | 30 | 5 332 |
| Nom de domaine, e-mail pro | 10 | 1 777 |
| API IA (2 000 questions) | 2 | 355 |
| Marketing digital (publicités Facebook/TikTok) | 150 | 26 658 |
| Développeur/correcteur à temps partiel | 500 | 88 860 |
| **Total charges fixes** | **≈ 692** | **≈ 122 980** |

### Investissements (CAPEX) première année *(H)*

| Poste | $ |
|---|---|
| Enrichissement du corpus : numérisation d'une 2ᵉ source, enregistrement + transcription d'anciens | 4 000 |
| Comité de validation (indemnités des anciens, réunions) | 1 000 |
| Audit sécurité et juridique | 1 500 |
| Matériel (ordinateur, micro pour enregistrements) | 1 500 |
| **Total** | **8 000** (≈ 1 421 760 DJF) |

### Marge et seuil de rentabilité
- Coût variable par abonné ≈ 0,10 $ d'IA + 0,30 $ de commission (3 %) = **0,40 $**
- **Marge sur coût variable** = 10 − 0,40 = **9,60 $** (96 %)
- **Seuil de rentabilité** = 692 / 9,60 ≈ **73 abonnés Premium** (ou 50 abonnés + 1 organisation à 250 $)

### Prévisionnel année 1 (scénario prudent) *(H)*

| | T1 | T2 | T3 | T4 | **Année** |
|---|---|---|---|---|---|
| Abonnés Premium (fin de trimestre) | 20 | 50 | 90 | 130 | |
| *Revenus = abonnés moyens du trimestre × 3 mois × 10 $* | | | | | |
| Revenus Premium ($) | 300 | 1 050 | 2 100 | 3 300 | **6 750** |
| Organisations (250 $/mois) | 0 | 1 | 2 | 3 | |
| Revenus Organisations ($) | 0 | 500 | 1 500 | 2 250 | **4 250** |
| **Chiffre d'affaires** | 300 | 1 550 | 3 600 | 5 550 | **11 000** |
| Charges d'exploitation | 2 076 | 2 076 | 2 076 | 2 076 | **8 304** |
| **Résultat d'exploitation** | −1 776 | −526 | +1 524 | +3 474 | **+2 696** |

→ Point mort mensuel atteint **au cours du 3ᵉ trimestre**. Le déficit des deux premiers trimestres
(≈ 2 300 $) est couvert par le plan de financement.

---

## 8. Plan de financement de la solution

| Besoins (année 1) | $ | Ressources (année 1) | $ |
|---|---|---|---|
| Investissements (CAPEX) | 8 000 | Apport AMD Digital | 3 000 |
| Déficit des 6 premiers mois | 2 300 | Subvention / prix d'innovation (CLE, FDED, bailleurs culture & numérique) | 5 000 |
| Lancement marketing | 1 800 | Prêt d'honneur ou microcrédit (H : 0–8 %, 24 mois) | 3 000 |
| Trésorerie de sécurité | 900 | Pré-ventes Organisation (2 contrats, 3 mois payés d'avance) | 2 000 |
| **Total** | **13 000** (≈ 2,31 M DJF) | **Total** | **13 000** |

**Ce que vous demandez au jury / aux partenaires** : *« 5 000 $ de subvention et 2 institutions
pilotes. »* Une demande précise est plus crédible qu'une demande vague.

**Pourquoi pas d'investisseur en capital maintenant** : il faut d'abord prouver la traction
(abonnés, contrats). Lever trop tôt = dilution forte à faible valorisation.

---

## 9. Plan de communication et de commercialisation

**Objectif SMART** : 500 comptes gratuits et 50 abonnés Premium d'ici le 31 mars 2027.

| Cible | Message | Canal | Action |
|---|---|---|---|
| Étudiants | « Citez le Xeer avec la page exacte » | Université, TikTok, groupes WhatsApp | Démo en amphi, offre étudiante |
| Juristes / médiateurs | « Vérifiez une règle en 10 secondes » | LinkedIn, Ordre des avocats, bouche-à-oreille | Essai Premium 1 mois offert |
| Diaspora | « Le Xeer de vos ancêtres, dans votre langue » | Facebook, associations, YouTube | Vidéos courtes FR/EN/SO |
| Institutions | « Un outil de référence pour la médiation coutumière » | Rendez-vous directs, bailleurs | Pilote de 3 mois |
| Communauté / anciens | « Le Xeer préservé, validé par vous » | Rencontres en présentiel, radio | Comité de validation |

**Ligne éditoriale** : « Su'aal maalinle » — *une question du Xeer par jour* (vidéo de 30 s : question
→ réponse de Xeer AI → page source), en somali sous-titré français.

**Indicateurs** : inscriptions/semaine, taux d'activation (1ʳᵉ question posée), conversion gratuit → Premium (cible 5 %), churn mensuel (< 8 %), NPS.

**Fidélisation** : parrainage (1 mois offert par filleul payant), historique synchronisé, nouvelles
sources annoncées chaque mois.

---

## 10. Plan à 90 jours

**Objectif (OKR)** : *Passer du prototype démontré à un produit utilisé et payé.*

| Résultat clé | Cible au 15 mars 2027 |
|---|---|
| KR1 Utilisateurs inscrits | 500 |
| KR2 Abonnés Premium payants | 50 |
| KR3 Contrats Organisation | 2 (dont 1 pilote) |
| KR4 Exactitude sur le jeu d'évaluation | ≥ 85 % |
| KR5 Anciens validateurs engagés | 5 |

| Sprint | Période | Actions | Livrable |
|---|---|---|---|
| **1 — Fiabiliser** | 16 déc. – 15 janv. | Waafi en production · jeu d'évaluation 50 questions · corrections issues des tests | Paiement réel encaissé |
| **2 — Légitimer** | 16 janv. – 15 févr. | Comité de 5 anciens · 2ᵉ source au corpus · campagne « Su'aal maalinle » | Charte de validation signée |
| **3 — Vendre** | 16 févr. – 15 mars | 10 rendez-vous institutions · offre étudiante · demande de subvention | 2 contrats Organisation |

**Risques** : refus des anciens (→ les associer dès janvier, crédit visible dans l'app) ;
faible conversion (→ ajuster le quota gratuit, offre annuelle) ; retard Waafi (→ carte + CAC Pay en attendant).
