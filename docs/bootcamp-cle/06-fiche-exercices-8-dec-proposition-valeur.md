# Fiche d'exercices du 8 décembre 2026 : proposition de valeur et modèle économique (Xeer AI)

> Réponses prêtes à recopier sur la fiche. Elles reprennent les chiffres du dossier
> (`02-livrables-xeer-ai.md`) : Premium à 10 $/mois, soit **1 800 FDJ** arrondis (1 USD = 177,72 FDJ).
> **(H)** = hypothèse à vérifier. **[À remplacer]** = mets ici un cas que tu as **réellement** vu ou
> entendu. La fiche demande des situations observées, et le jury repère tout de suite un exemple
> inventé.

**Nom :** [ton nom] (AMD Digital) · **Projet :** Xeer AI, l'assistant IA du droit coutumier Ciise

---

## Exercice 1. Identifier le client et son problème

**1. Qui est votre premier client ?**
Le **médiateur ou juriste de Djibouti-ville** qui traite des conflits réglés selon la coutume :
avocat, conseiller juridique d'une ONG ou d'un programme de médiation, agent d'une institution
de justice. Il connaît le droit moderne, mais pas toujours le détail du Xeer Ciise.
*(Les étudiants et la diaspora utilisent l'offre gratuite. Ils ne sont pas le premier client payant.)*

**2. Dans quelle situation rencontre-t-il le problème ?**
Avant ou pendant une médiation entre deux familles (coups et blessures, accident, dette de
bétail, héritage), il doit savoir **ce que dit le Xeer** : montant du *mag* (prix du sang), qui
paie, et comment se conclut la paix. Il lui faut une règle précise et qu'il peut justifier.
[À remplacer : « Par exemple, lors de… j'ai vu un médiateur qui… »]

**3. Comment règle-t-il ce problème aujourd'hui ?**
Il **interroge un ancien (oday/okal)** en se déplaçant ou par téléphone, il s'appuie sur sa
mémoire, ou il cherche un exemplaire du livre *Xeer Ciise*, rare et sans index. Les réponses
sont **orales et parfois divergentes**, et il ne reste aucune trace écrite citable.

**4. Quelle conséquence avez-vous observée ?**
- **Temps perdu** : une demi-journée à plusieurs jours pour joindre la bonne personne (H).
- **Retards** : la médiation est reportée, et la tension entre les familles monte.
- **Coûts** : déplacements, et réunions supplémentaires avec les anciens.
- **Risque** : une règle mal rapportée produit un accord contesté, puis une nouvelle médiation.
[À remplacer par un chiffre entendu en entretien : « Il m'a dit qu'il lui faut X jours… »]

---

## Exercice 2. Formuler votre proposition de valeur

> « Nous aidons **les médiateurs et juristes de Djibouti** à **vérifier en moins d'une minute une
> règle du Xeer Ciise, avec la page exacte du livre de référence**, grâce à **un assistant IA qui
> répond en somali, en français, en arabe ou en anglais à partir du texte du Xeer, sans inventer**. »

**Quelle fonctionnalité de votre prototype pouvez-vous déjà montrer ?**
- Une question posée en somali ou en français reçoit une réponse **avec la page source**,
  qu'on peut ouvrir.
- Si la réponse n'est pas dans le texte, l'outil **refuse de répondre**.
- Dictée vocale, 4 langues, application mobile (PWA et APK), export de la réponse.
- Abonnement Waafi (en mode test).

**Que devez-vous encore développer ? Quel bénéfice devez-vous vérifier ?**
- **Développer** : la validation des réponses par un **comité d'anciens**, une deuxième source
  (enregistrements d'anciens) et le paiement Waafi **réel**.
- **Vérifier** :
  - le **gain de temps** réel : moins de 2 minutes contre plusieurs heures ;
  - la **confiance** : le médiateur accepte-t-il de s'appuyer sur la réponse citée pendant une
    vraie médiation ?

---

## Exercice 3. Construire votre modèle économique

| Questions | Réponses |
|---|---|
| **Qui utilise la solution ?** | Le médiateur ou juriste (Premium). Les étudiants, les enseignants et la diaspora en version gratuite (3 questions/mois). |
| **Qui décide de payer ?** | Le juriste lui-même pour l'offre individuelle. Le **responsable de la structure** (ONG, cabinet, programme de médiation) pour l'offre Organisation, qui couvre plusieurs comptes. |
| **Pour quel service précis ?** | Questions illimitées sur le Xeer, avec la **page source**, un historique et un export de la réponse à joindre au dossier de médiation. |
| **Comment atteindrez-vous vos premiers clients ?** | 1. Une liste de 20 contacts : réseau CLE, Ordre des avocats, ONG justice et médiation. 2. Une **démonstration de 10 minutes en face à face** sur *leur* cas réel. 3. **1 mois d'essai gratuit**, puis la proposition de payer. |
| **Comment paieront-ils ?** | **Abonnement mensuel** par **Waafi** (mobile money, sans carte bancaire). Facture annuelle pour les organisations. |
| **Quel prix proposez-vous, en FDJ ? Pourquoi le payeur pourrait-il l'accepter ?** | **1 800 FDJ/mois** (≈ 10 $). Organisation : sur devis, 25 000 à 90 000 FDJ/mois (H). **Pourquoi** : c'est moins qu'un seul déplacement ou une demi-journée de travail perdue (H). Une seule médiation mieux préparée dans le mois rembourse l'abonnement, et la page citée rend sa position solide face aux familles. |

---

## Exercice 4. Estimer les revenus sur un mois

### Application chiffrée : le service de rappel des salons (cas de la fiche)

| Calcul mensuel (FDJ) | 10 salons payants | 5 salons payants |
|---|---|---|
| Revenus | 3 000 × 10 = **30 000** | 3 000 × 5 = **15 000** |
| Hébergement et assistance | **8 000** | **8 000** |
| Messages | 400 × 10 = **4 000** | 400 × 5 = **2 000** |
| Total des dépenses indiquées | **12 000** | **10 000** |
| Montant restant après ces dépenses | **18 000** | **5 000** |

Tes calculs manuscrits sont **justes**.

**Quelle dépense change lorsque le nombre de salons payants diminue ? Pourquoi ?**
Seuls les **messages** changent (4 000 → 2 000) : c'est un **coût variable**, payé par salon
(400 FDJ chacun). L'**hébergement (8 000) est un coût fixe** : on le paie qu'il y ait 5 ou
10 salons.
**À retenir pour le jury** : les revenus baissent de 50 %, mais ce qui reste baisse de **72 %**
(18 000 → 5 000), parce que le coût fixe pèse plus quand il y a moins de clients.
Seuil de rentabilité : 8 000 ÷ (3 000 − 400) = 3,1, donc **il faut au moins 4 salons**.

### Le même calcul pour Xeer AI (H)

Coûts techniques fixes : hébergement Google Cloud, domaine et e-mail ≈ **7 100 FDJ/mois**.
Coût variable par abonné : IA ≈ 18 FDJ et commission Waafi 3 % ≈ 54 FDJ, soit **≈ 72 FDJ**.

| Calcul mensuel (FDJ) | 30 abonnés | 10 abonnés |
|---|---|---|
| Revenus (1 800 × n) | **54 000** | **18 000** |
| Hébergement, domaine (fixe) | 7 100 | 7 100 |
| IA et commission (72 × n) | 2 160 | 720 |
| Total des dépenses | **9 260** | **7 820** |
| Montant restant | **44 740** | **10 180** |

**Limite à dire au jury avant qu'il la relève** : ce tableau ne compte que les coûts
techniques. Avec le marketing et un correcteur à temps partiel, les charges fixes montent à
≈ **123 000 FDJ/mois**. Le seuil de rentabilité complet est donc de 123 000 ÷ (1 800 − 72)
≈ **72 abonnés**, ou **50 abonnés et 1 organisation**. D'où l'importance de l'offre
Organisation.

---

## Restitution : choisir une hypothèse à tester

**Quelle hypothèse voulez-vous vérifier en premier ?**
> « Un médiateur ou juriste qui teste Xeer AI sur **un vrai cas** trouve la réponse fiable et
> **accepte de payer 1 800 FDJ/mois** après l'essai. »

C'est l'hypothèse la plus risquée. Si elle tombe, tout le modèle économique change, alors que
la technique fonctionne déjà.

**Qui allez-vous contacter et quel test allez-vous proposer ?**
- **Qui** : 10 médiateurs ou juristes (Ordre des avocats, 2–3 ONG de médiation ou justice,
  contacts du réseau CLE), plus 1 ancien pour juger la justesse des réponses.
- **Test** (20 min, vendredi 11 décembre) :
  1. Il pose **sa propre question**, tirée d'un cas récent.
  2. Il vérifie la page source.
  3. Il note l'utilité de 1 à 5.
  4. On lui propose de **réserver l'abonnement par Waafi** (pré-commande, ou « oui, je paie
     après l'essai »).
- **Seuil de réussite** : **au moins 3 sur 10** s'engagent à payer, et l'utilité moyenne est
  d'au moins 4 sur 5.
- **Sinon** : on bascule sur l'offre Organisation (l'ONG paie pour ses médiateurs) ou on revoit
  le prix.

---

## Pitch d'une minute (restitution)

> « À Djibouti, quand deux familles s'opposent, le médiateur doit savoir ce que dit le **Xeer
> Ciise** : combien de *mag*, qui paie, comment on conclut la paix. Aujourd'hui, il doit trouver
> un ancien, attendre, et repartir avec une réponse orale que personne ne peut vérifier. La
> médiation prend du retard et l'accord peut être contesté.
>
> **Xeer AI** répond en moins d'une minute, en somali, français, arabe ou anglais, **avec la page
> exacte du livre de référence**. Et quand la réponse n'est pas dans le texte, il le dit.
> [Démo : « Comment le Xeer rétablit-il la paix entre deux clans ? » → page 066]
>
> Le médiateur l'utilise, et c'est lui ou son organisation qui paie : **1 800 FDJ par mois**
> par Waafi, ou un forfait pour une ONG. C'est moins qu'un seul déplacement.
>
> Cette semaine, nous le testons avec **10 médiateurs** sur leurs vrais cas. Notre objectif :
> 3 sur 10 qui s'engagent à payer. Nous ne remplaçons pas les anciens : nous mettons leur savoir
> par écrit, à portée de main. »

---

## Questions pièges probables (et réponses courtes)

| Question du jury | Réponse |
|---|---|
| « Il y a peu d'avocats à Djibouti, votre marché est minuscule. » | Le premier client est une **porte d'entrée**, pas tout le marché. Ensuite viennent les ONG et programmes de médiation (contrats Organisation), les universités et la diaspora. Le seuil est de 72 abonnés, ou 50 abonnés et 1 organisation. |
| « Pourquoi payer si les anciens répondent gratuitement ? » | On ne les remplace pas. Xeer AI **prépare** la rencontre et laisse une **trace écrite citée**. L'ancien reste le dernier mot. |
| « Et si l'IA se trompe ? » | Chaque réponse cite la page, l'outil refuse de répondre hors du texte, et un comité d'anciens valide les réponses (prochaine étape, budgétée). |
| « Qui vous donne la légitimité culturelle ? » | C'est notre point faible n°1, et nous le traitons : un comité d'anciens rémunéré et des enregistrements de leur parole. |
| « Vos chiffres sont-ils réels ? » | Ce sont des hypothèses marquées (H). Le test du 11 décembre sert à les vérifier. |

> À garder pour l'atelier du **10 décembre** (budget et plan de financement) : ces chiffres
> recoupent la section 7 de `02-livrables-xeer-ai.md`.
