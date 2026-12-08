# 03 — Devant le jury : démonstration IA + pitch + questions

**Mardi 15 décembre, 13h30, Salle 1** — « Démonstrations IA devant le jury ».
Durée par équipe non publiée : **demandez-la le 13 au coaching**. Ce script est calibré pour
**7 minutes** (3 min pitch + 4 min démo) et se raccourcit à 5 min en sautant les blocs marqués ✂️.

---

## 1. Ce que le jury va probablement évaluer

Grille type des concours d'innovation IA (à adapter si le formateur en donne une) :

| Critère | Poids probable | Ce qui rapporte des points |
|---|---|---|
| Problème réel et pertinence locale | 15 % | Un exemple concret, djiboutien, vécu |
| **Démonstration fonctionnelle** | 25 % | Ça marche **en direct**, sur une vraie question, sans bug |
| Usage pertinent de l'IA | 15 % | Expliquer **pourquoi** l'IA (RAG) et ses limites |
| Utilisateurs et tests | 10 % | Chiffres des tests du 11 déc., verbatims |
| Modèle économique et financement | 15 % | Prix, seuil de rentabilité, demande précise |
| Faisabilité / plan à 90 jours | 10 % | Jalons datés, risques identifiés |
| Qualité de la présentation | 10 % | Clarté, temps respecté, réponses aux questions |

---

## 2. Script minuté

### 0:00 – 0:30 · Accroche (debout, sans diapositive)
> « En 2026, un étudiant djiboutien peut demander à une IA le Code civil français… mais pas le
> **Xeer Ciise**, la loi qui règle depuis des siècles les différends de notre communauté. Elle vit
> dans la mémoire des anciens. Et chaque fois qu'un ancien disparaît, c'est une partie de notre droit qui disparaît. »

### 0:30 – 1:15 · Problème + solution (diapo 2)
> « Étudiants, juristes, diaspora : personne n'a de moyen simple, fiable et dans sa langue de
> consulter le Xeer. J'ai créé **Xeer AI** : un assistant qui a numérisé ce corpus et répond en
> somali, arabe, français et anglais — **avec la page source**, pour que chaque réponse soit vérifiable. »

### 1:15 – 4:45 · DÉMO EN DIRECT (le cœur)
Écran déjà ouvert sur `app.html`, connecté avec le **compte démo Premium**.

1. **Question en français** (préparée et vérifiée) :
   *« Comment le Xeer rétablit-il la paix entre deux clans en conflit ? »*
   → Réponse attendue : pages **066–067** du corpus (pages 124–127 du livre). Envoi de femmes
   âgées avec un tissu blanc, puis rencontre des anciens, six hommes assis sur les deux tissus
   cousus. C'est le même passage que l'aperçu de la page d'accueil.
   → Pendant la génération : « L'IA cherche d'abord les passages pertinents dans le livre, puis rédige
   **uniquement** à partir d'eux. »
   → Cliquer sur **la source** : « Page 066 — vous pouvez vérifier vous-même. »
2. **Même question en somali** (taper ou **dicter avec le micro**) :
   *« Haddii laba qabiil oo colaadi u dhaxaysay la rabo in nabadi dhex marto, sidee la yeelaa? »*
   (c'est presque mot pour mot la question posée par le livre, page 066)
   → « Même source, réponse en somali. »
3. ✂️ **Question en arabe** : montrer l'affichage de droite à gauche.
4. **Le refus honnête** — question hors corpus :
   *« Quel est le taux de TVA à Djibouti ? »*
   → « Xeer AI répond qu'il ne trouve pas cela dans le Xeer. **Il préfère dire "je ne sais pas" plutôt qu'inventer.** »
   (C'est le moment qui rassure le plus un jury sur l'IA.)
5. ✂️ **Modèle économique en 15 s** : ouvrir « Premium » → Waafi / CAC Pay / Visa.
   « 3 questions gratuites par mois, 10 dollars pour l'illimité, payable par Waafi. »

### 4:45 – 6:15 · Preuves et chiffres (diapos 3-4)
- Tests du 11 déc. : « **X** personnes testées, **Y**/5 d'utilité, NPS **Z**, verbatim : "…" »
- Marché : étudiants, juristes, diaspora, institutions.
- Économie : « une question coûte 0,1 centime ; marge de 96 % ; rentable à **73 abonnés** ».

### 6:15 – 7:00 · Plan à 90 jours + demande (diapo 5)
> « Dans 90 jours : 500 utilisateurs, 50 abonnés, 2 institutions pilotes, et un **comité de 5 anciens**
> qui valide le contenu. Pour y arriver, je cherche **5 000 dollars de subvention** et **deux
> institutions pilotes**. Xeer AI : la sagesse de nos anciens, accessible à tous, sans être déformée. Merci. »

---

## 3. Diapositives (5 maximum)

1. Titre : logo Xeer AI + phrase de valeur + votre nom, AMD Digital, Parcours 3
2. Problème → Solution (1 photo d'ancien sous l'arbre / 1 capture de l'app)
3. Comment ça marche : schéma RAG simplifié en 4 cases (Question → Recherche dans le livre → IA rédige → Réponse + page)
4. Preuves : résultats des tests + Business Model (prix, seuil, prévisionnel)
5. Plan à 90 jours + demande précise

---

## 4. Plan B technique (à préparer absolument)

| Problème | Parade |
|---|---|
| Wi-Fi du CLE lent ou coupé | Partage de connexion 4G du téléphone, testé le 14 |
| API OpenAI lente/indisponible | **Vidéo de la démo** (60 s) prête dans un onglet + captures dans les diapos |
| Quota bloqué | Compte démo **Premium** activé la veille |
| Réponse décevante en direct | N'utiliser **que** des questions testées 3 fois le matin même |
| Projecteur | Adaptateur HDMI/USB-C personnel, résolution 1280×720, zoom navigateur 125 % |
| Cache ancien | Ouvrir en navigation privée pour voir la dernière version |

---

## 5. Les 35 questions probables du jury (avec réponses)

### Sur l'IA et la technique
1. **« Votre IA peut-elle inventer des règles ? »** — Le risque existe pour toute IA générative. Nous
   le réduisons par le RAG : le modèle ne reçoit que des extraits du livre et doit les citer ; s'il ne
   trouve rien, il le dit. Des tests automatisés vérifient ces garde-fous. Et chaque réponse affiche la
   page : l'utilisateur peut contrôler.
2. **« Pourquoi ne pas utiliser ChatGPT directement ? »** — ChatGPT ne connaît pas ce corpus et
   ne cite pas de page. Il produit des réponses plausibles mais non vérifiables.
3. **« Qu'est-ce que le RAG ? »** — Génération augmentée par la recherche : on cherche d'abord les
   passages pertinents, puis le modèle rédige à partir d'eux.
4. **« Pourquoi pas entraîner votre propre modèle ? »** — Trop cher et inutile à ce stade ; le RAG
   permet de mettre à jour le corpus sans réentraîner et garde la traçabilité.
5. **« Et si OpenAI coupe l'accès ou augmente ses prix ? »** — Le code isole le modèle ; un modèle
   de secours est documenté, et un plafond quotidien de questions limite la facture.
6. **« Le somali est mal géré par les IA, non ? »** — C'est vrai, c'est une langue peu dotée. Nous
   détectons la langue et l'imposons au modèle ; la qualité reste à améliorer, c'est pourquoi nous la
   mesurons avec des testeurs somalophones.
7. **« Combien de pages / quelles sources ? »** — Un ouvrage de 131 pages aujourd'hui. Le corpus est
   la priorité du sprint 2 : 2ᵉ source écrite et enregistrements d'anciens.
8. **« Ça marche hors connexion ? »** — L'interface s'installe (PWA) et s'ouvre hors ligne ; les
   réponses nécessitent Internet.
9. **« Temps de réponse ? »** — Quelques secondes (à chronométrer le 14 et donner le chiffre exact).
10. **« Où sont stockées les données ? »** — Sur Google Cloud (base PostgreSQL), mots de passe
    hachés, connexion chiffrée. Nous ne demandons aucune donnée sensible.

### Sur la légitimité et l'éthique
11. **« Les anciens sont-ils d'accord ? »** — C'est notre point de vigilance n°1. Prochaine étape :
    un comité de 5 anciens qui valide les contenus, crédité dans l'application. L'outil prolonge leur
    parole, il ne la remplace pas.
12. **« Une IA peut-elle dire le droit coutumier, qui dépend du contexte ? »** — Non, et nous ne le
    prétendons pas. Xeer AI **informe et oriente** ; la décision reste aux médiateurs. C'est écrit dans les conditions d'utilisation.
13. **« Ne risquez-vous pas de figer une tradition vivante ? »** — Le corpus sera enrichi et corrigé
    en continu par la communauté ; chaque réponse est datée et sourcée.
14. **« À qui appartient le contenu ? »** — À la communauté. Nous demanderons l'accord des auteurs /
    ayants droit des ouvrages et proposerons un partage de valeur (accès gratuit pour les anciens, contribution au patrimoine).
15. **« Pourquoi seulement le Xeer Ciise ? »** — Pour commencer avec un corpus qu'on maîtrise. La
    technologie se réplique au Xeer d'autres communautés et à d'autres corpus (textes de loi, port).
16. **« Et les femmes, les jeunes ? »** — L'outil s'adresse à tous ; la diaspora et les étudiantes
    font partie des personas testés.

### Sur le marché et le modèle économique
17. **« Qui paie vraiment ? »** — Les juristes, la diaspora et surtout les institutions (offre
    Organisation). Les étudiants restent sur le gratuit : ils sont notre canal d'acquisition.
18. **« 10 $, c'est cher à Djibouti ? »** — ≈ 1 777 DJF, moins qu'une heure de consultation. Nous
    testerons un prix local réduit et une offre annuelle.
19. **« Combien de clients potentiels ? »** — Estimation à affiner : quelques milliers d'étudiants et
    juristes à Djibouti, une diaspora de plusieurs dizaines de milliers de personnes, et une dizaine d'institutions.
    (*Ne donnez un chiffre précis que si vous avez la source.*)
20. **« Seuil de rentabilité ? »** — Environ 73 abonnés avec nos charges actuelles, ou 50 abonnés + 1 organisation.
21. **« Coût d'une question ? »** — Environ 0,001 $ avec gpt-4o-mini.
22. **« Pourquoi Waafi ? »** — Le mobile money est le moyen de paiement réel à Djibouti et en Somalie ; la carte bancaire est minoritaire.
23. **« Avez-vous déjà des clients ? »** — Pas encore de clients payants : les paiements sont en mode
    test. Objectif du sprint 1 : premier paiement réel. (*Toujours dire la vérité.*)
24. **« Concurrents ? »** — Pas d'outil numérique sur le Xeer à notre connaissance ; la concurrence
    réelle, c'est le statu quo : demander à un ancien, ou ChatGPT qui invente.
25. **« Comment allez-vous acquérir des utilisateurs ? »** — Universités, WhatsApp, vidéos « une
    question du Xeer par jour », associations de la diaspora.

### Sur le projet et l'équipe
26. **« Êtes-vous seul ? »** — Fondateur ingénieur IA (AMD Digital), avec un développeur à temps
    partiel prévu et un comité d'anciens. Recrutement prioritaire : un spécialiste de la langue somalie.
27. **« Pourquoi vous ? »** — Ingénieur IA, enseignant, membre de la communauté : je comprends la technique, la pédagogie et la culture.
28. **« Qu'avez-vous appris pendant le bootcamp ? »** — Préparez 2 exemples concrets (ex. : seuil de
    rentabilité, plan de tests → décision prise grâce à lui).
29. **« Que ferez-vous avec 5 000 $ ? »** — Corpus (4 000 $ : numérisation + enregistrements) et validation par les anciens (1 000 $).
30. **« Et si personne ne paie ? »** — Le projet a une valeur patrimoniale : modèle de subvention /
    mécénat culturel ; et la technologie se revend aux institutions (corpus juridiques, portuaires).
31. **« Quel est votre plus grand risque ? »** — La légitimité culturelle, plus que la technique. D'où le comité d'anciens dès janvier.
32. **« Quelle est la prochaine étape concrète ? »** — Paiement Waafi en production et jeu d'évaluation de 50 questions avant le 15 janvier.
33. **« Quel impact social ? »** — Préservation du patrimoine, accès au droit, lien avec la diaspora, numérique en langue locale.
34. **« Protection des données des utilisateurs ? »** — Données minimales, mots de passe hachés, pages confidentialité et CGU en ligne, suppression de compte sur demande.
35. **« Montrez-moi une erreur de votre IA. »** — Ayez **un exemple réel d'erreur** trouvé en test et
    la correction apportée : c'est une réponse qui impressionne, car elle prouve que vous mesurez.

### Règles d'or pour répondre
- Répondre en **20-30 secondes**, puis s'arrêter.
- « Je ne sais pas encore, c'est prévu au sprint X » vaut mieux qu'un chiffre inventé.
- Remercier pour les questions critiques : elles montrent l'intérêt du jury.
