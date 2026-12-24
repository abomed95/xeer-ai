# SECURITY — Xeer AI

État après la phase 4 (revue OWASP Top 10). Pour chaque sujet : ce qui a été **corrigé**, ce qui était
**déjà en place**, et le **risque résiduel**.

> **Phase 15 :** la revue des phases 1 à 14 (organisations, imports de fichiers, nouveaux moteurs,
> limites de débit, dépendances) est dans [`docs/SECURITY_REVIEW.md`](docs/SECURITY_REVIEW.md).
> Elle prévaut sur ce document là où ils diffèrent.

## Signaler une faille

Écris au mainteneur du dépôt en privé (pas d'issue publique), avec les étapes de reproduction.

## 1. Paiements

| Sujet | État |
|---|---|
| Activation sans paiement réussi | **Corrigé.** Le callback activait le Premium dès que la signature était valide, sans lire le statut : un paiement échoué ou simplement créé suffisait. Statut et montant sont maintenant lus par fournisseur ; tout événement non reconnu est ignoré. |
| Montant et devise | **Corrigé.** Un paiement inférieur au prix, ou dans une autre devise que l'USD, n'active rien. |
| Callbacks carte jamais reconnus | **Corrigé.** La référence est lue dans `data.object.metadata` (format Stripe). |
| Rejeu d'un callback | **Corrigé.** Activation idempotente en base ; un rejeu ne prolonge pas l'abonnement. |
| Premium gratuit en mode simulé | **Corrigé.** `/api/billing/confirm` n'active plus rien hors démonstration explicite. |
| Signature des callbacks | **Déjà en place** : HMAC-SHA256, comparaison à durée constante, horodatage contre le rejeu (Stripe), refus si le secret manque en mode `live`. |

**Risques résiduels.**
- Les formats Waafi et CAC Bank sont des **hypothèses** (pas de documentation contractuelle). En cas d'écart,
  le comportement est sûr (rien n'est activé) mais le paiement resterait « en attente » : à valider par un
  paiement réel avant ouverture.
- Pour Waafi et CAC Bank, l'horodatage du callback est facultatif : un callback capturé peut être rejoué, sans
  effet puisque l'activation est idempotente.
- Aucun rapprochement automatique avec les relevés des fournisseurs, ni gestion des remboursements.

## 2. Authentification et sessions

| Sujet | État |
|---|---|
| Jeton administrateur forgeable | **Corrigé.** Sans clé OpenAI, l'API passait en démo et acceptait la clé de signature par défaut, publique. Elle est maintenant remplacée par une clé aléatoire quand la démo n'est pas demandée. |
| Comptes recréés à partir d'un jeton | **Corrigé.** Réservé à la démo explicite (`XEER_DEMO_MODE=1`). |
| Jetons après changement de mot de passe | **Corrigé.** Ils sont invalidés ; l'appareil courant reçoit un jeton neuf. |
| Bruteforce | **Corrigé.** La limite par IP se contournait en modifiant `X-Forwarded-For` ; l'IP est lue du côté fiable de l'en-tête. |
| Mots de passe | **Déjà en place** : PBKDF2-SHA256, 260 000 itérations, sel par compte. **Ajouté** : longueur bornée à 128. |

**Risques résiduels.**
- Le jeton est en `localStorage` : un script injecté dans la page pourrait le lire. La CSP et l'échappement
  systématique du HTML réduisent ce risque sans l'annuler. Passer à un cookie `HttpOnly` demande de revoir le
  frontend et d'ajouter une protection CSRF.
- Pas de déconnexion côté serveur : un jeton reste valable jusqu'à 72 h, sauf changement de mot de passe.
- Pas de vérification de l'adresse e-mail à l'inscription, pas de réinitialisation de mot de passe, pas de
  second facteur pour l'administrateur.
- Limitation de débit en mémoire : exacte avec une seule instance (`--max-instances=1`), multipliée au-delà.
- Si `XEER_ADMIN_PASSWORD` n'est pas défini, le mot de passe administrateur généré est écrit une fois sur la
  sortie standard, donc dans les journaux. Définis le secret (`DEPLOY.md`).
- Le mode démo explicite garde volontairement une clé et un mot de passe publics : ne jamais l'utiliser avec de
  vraies données.

## 3. Contrôle d'accès

**Déjà en place** : chaque conversation, message et paiement est filtré par `user_id` ; les routes
d'administration exigent le rôle `admin` ; des tests couvrent l'accès aux données d'autrui.

## 4. Injections

| Sujet | État |
|---|---|
| SQL | **Déjà en place** : requêtes paramétrées partout. La seule requête construite dynamiquement (`usage_by_user`) n'assemble que des marqueurs `?`. |
| XSS | **Déjà en place** : le frontend échappe toutes les valeurs insérées en HTML, ou passe par `textContent`. **Ajouté** : `Content-Security-Policy`. |
| Commandes système | Sans objet dans l'API. Les scripts hors ligne (`scripts/`) ne reçoivent aucune entrée d'utilisateur. |

**Risque résiduel.** La CSP autorise `'unsafe-inline'` : les pages portent leurs scripts et styles en ligne.
Elle interdit quand même les scripts externes, l'encadrement et l'envoi de formulaires vers un autre site.
Durcir davantage suppose d'extraire le JavaScript des pages dans des fichiers.

## 5. Validation des entrées

**Corrigé.** Question limitée à 2 000 caractères, `top_k` entre 1 et 10, champs du formulaire de devis et des
routes d'administration bornés, numéro de téléphone restreint aux chiffres et séparateurs.
Téléversements : aucun à la phase 4 ; la bibliothèque juridique (phase 4 du plan) et l'espace organisation
(phase 6) en ont ajouté. Contrôles et plafonds : `docs/SECURITY_REVIEW.md` §5.

## 6. CORS, en-têtes, CSRF

- **Corrigé.** CORS était ouvert à toutes les origines ; il est désactivé par défaut (`XEER_CORS_ORIGINS` pour
  en autoriser explicitement, par exemple une application mobile empaquetée).
- **Ajouté.** CSP, HSTS, `X-Frame-Options: DENY`, `nosniff`, `Referrer-Policy`, `Permissions-Policy`,
  `Cache-Control: no-store` sur l'API.
- **CSRF** : sans objet tant que l'authentification passe par un en-tête `Authorization` et non par un cookie.

## 7. Modèle de langage

| Risque | Traitement |
|---|---|
| Coût | **Corrigé.** Plafond de 200 questions par utilisateur et par jour, tous plans confondus (`XEER_DAILY_QUESTION_CAP`) ; quota réservé avant traitement, donc non contournable par requêtes simultanées ; délai OpenAI de 30 s ; réponse limitée à 500 jetons (déjà en place). |
| Injection de consignes | **Atténué.** Question et extraits sont encadrés par des balises et déclarés comme données ; la question ne peut pas refermer ses balises. |
| Fuite d'erreurs | **Corrigé.** Les erreurs du modèle (clé invalide, modèle introuvable) étaient renvoyées au client ; elles vont dans les journaux. |
| Sortie | Affichée comme texte (`textContent`), jamais comme HTML. |

**Risques résiduels.**
- L'injection de consignes se contient, elle ne se supprime pas. Le modèle n'a ni outil ni accès à des données
  privées : le pire cas est une réponse hors sujet ou la divulgation de la consigne système.
- Le plafond est par compte ; l'inscription est limitée à 5 comptes par heure et par IP. Un attaquant disposant
  de nombreuses adresses peut multiplier les comptes gratuits (3 questions chacun).
- Les réponses ne sont pas filtrées (contenu, véracité) : le corpus et la consigne limitent le sujet, sans garantie.
- Les questions sont conservées en base (`questions_log`, `messages`) : à mentionner dans la politique de
  confidentialité, et à purger selon une durée que tu fixes.

## 8. Dépendances

`pip-audit` sur les versions désormais **figées** :

| Paquet | Avis | État |
|---|---|---|
| chromadb 1.5.9 | PYSEC-2026-311, -3813, -3814, -3815 | **Non corrigé** : aucune version corrigée publiée à ce jour. Chroma tourne en mode embarqué, en lecture seule, sans serveur exposé ni entrée d'utilisateur écrite dans l'index — ce qui limite l'exposition, sans que j'aie pu qualifier chaque avis. À resurveiller. |
| deep-translator | PYSEC-2022-252 | **Écarté de la production** : déplacé dans `requirements-scripts.txt` (pipeline hors ligne). |

Relance `pip-audit -r requirements.txt` à chaque mise à jour. État à la phase 15 : `docs/SECURITY_REVIEW.md` §6.

## 9. Secrets

- Recherche par motifs dans le code **et** tout l'historique git : aucun secret réel. Limite : ce n'est pas un
  outil spécialisé ; active le *secret scanning* de GitHub.
- L'historique contient un ancien `chroma_db/chroma.sqlite3` (données d'index, pas de secret).
- `DEMO_ADMIN_PASSWORD` est en clair dans le code et dans `render.yaml` : volontaire, refusé hors démo.

## 10. Journalisation

Une ligne JSON par événement. Les mots de passe, jetons et clés n'y figurent pas (à l'exception du mot de passe
administrateur généré, voir §2). Les 500 premiers caractères de chaque question sont stockés en base.

## 11. Non vérifié

- Aucun test d'intrusion ni analyse dynamique.
- Le mode complet (index vectoriel + OpenAI réel) n'a pas été exercé de bout en bout : je n'ai pas de clé OpenAI.
- Les intégrations Waafi, CAC Bank et carte en mode `live` n'ont jamais été appelées.
