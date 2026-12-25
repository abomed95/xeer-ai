# Notifications par email (phase 18)

Désactivées par défaut (`EMAIL_ENABLED=0`). Rien ne change tant qu'elles ne sont pas configurées :
les liens d'invitation restent affichés une seule fois à l'administrateur, qui les transmet.

## Ce qui est envoyé

| Email | Déclencheur | Destinataire | Conservé en base |
|---|---|---|---|
| Invitation | invitation par un org_admin, ou par le super_admin à la création d'une organisation | l'adresse invitée | **non** : objet, destinataire et état seulement. Le corps contient le lien secret, dont seul le hachage est stocké (comme avant). |
| Récapitulatif de veille | alerte de veille réglementaire | le titulaire du compte, **seulement s'il a coché** « Recevoir aussi les alertes par email » (`/watch.html`) | oui : liste des alertes, sans texte de loi |
| Test | bouton de `/admin.html` | l'adresse du super_admin connecté, jamais une adresse saisie | oui |

**Récapitulatif.** Un compte a au plus un email de veille en attente. Les alertes suivantes s'y
ajoutent, jusqu'à 50 lignes affichées. Une publication qui touche 30 articles suivis donne donc
un seul email, pas 30.

**Pas d'email** pour :
- les réponses du moteur ;
- les documents privés ;
- les analyses de contrats ;
- les paiements.

Aucun email ne contient de texte de loi, de passage de document ni de contenu client.

## Fonctionnement

- **SMTP générique** : `smtplib` de la bibliothèque standard, aucun SDK de fournisseur. N'importe
  quel fournisseur SMTP convient (Brevo, SendGrid, Mailgun, Amazon SES, Microsoft 365,
  Google Workspace…). **Le choix revient à AMD Digital** : aucun n'est préconfiguré.
- **Connexion toujours chiffrée.**
  - Modes : STARTTLS (port 587) ou SSL (port 465), avec vérification du certificat. Aucun mode
    en clair n'existe.
  - Le port 25 sortant est bloqué sur Cloud Run.
- **File d'envoi** (`email_outbox`, migration 0013).
  - L'email est écrit dans la transaction qui le déclenche, sous un point de sauvegarde, puis
    envoyé hors de cette transaction.
  - **Une panne SMTP ne bloque jamais** une invitation, une publication ni une alerte.
- **Envoi.**
  - Juste après la requête (tâche de fond), puis par `python -m app.notify.send`, planifié
    toutes les 5 minutes (Cloud Run Job + Cloud Scheduler, `deploy/gcp/email-setup.sh`).
  - Sur Cloud Run, le CPU d'une instance est réduit dès la réponse envoyée : la tâche de fond est
    un raccourci, **le job planifié est la garantie**.
- **Nouvelles tentatives.** Jusqu'à `EMAIL_MAX_ATTEMPTS` (5), espacées de 2, 4, 8, 16… minutes.
  L'email passe ensuite en « Échec » et la dernière erreur s'affiche dans `/admin.html`.
  - Une invitation n'est jamais renvoyée : son contenu n'est pas conservé.
  - En cas d'échec, l'org_admin dispose toujours du lien affiché.
- **Liens** construits sur `PUBLIC_BASE_URL` (obligatoire, `https://`), jamais sur l'en-tête
  `Host` de la requête. Cet en-tête est falsifiable : un attaquant pourrait sinon faire envoyer
  un vrai email qui pointe vers son site.

## Configuration

```bash
EMAIL_ENABLED=1
SMTP_HOST=smtp.fournisseur.example
SMTP_PORT=587                 # 465 avec SMTP_SECURITY=ssl
SMTP_SECURITY=starttls        # starttls | ssl
SMTP_USERNAME=...
SMTP_PASSWORD=...             # Secret Manager, jamais dans le code ni dans config.env
EMAIL_FROM="Xeer AI <no-reply@votre-domaine>"
EMAIL_REPLY_TO=               # facultatif
PUBLIC_BASE_URL=https://xeer-ai-579714985139.europe-west1.run.app
```

Avant d'activer :
- **authentifier le domaine d'envoi** chez le fournisseur (SPF, DKIM, DMARC). Sans cela, les
  emails arrivent en indésirables, ou sont refusés ;
- vérifier les conditions du fournisseur (volumes, pays de traitement des données).

**Staging** :
1. Renseigner `STAGING_SMTP_*`, `STAGING_EMAIL_FROM` et `STAGING_PUBLIC_BASE_URL` dans
   `deploy/gcp/config.env`.
2. `./deploy/gcp/email-setup.sh --apply`.
3. `STAGING_EMAIL="1"`, puis `staging-deploy.sh --apply`.
4. Envoyer l'email de test depuis `/admin.html`.

**Production** : mêmes variables sur le service, plus un job planifié équivalent, après validation
sur le staging (`docs/RELEASE_PLAN.md`, activation n° 9).

## Couper et revenir en arrière

- `EMAIL_ENABLED=0`. Plus rien n'est mis en file ni envoyé ; les emails en attente restent en base,
  sans effet.
- Mettre aussi en pause la planification :
  `gcloud scheduler jobs pause xeer-email-staging-schedule --location=europe-west1`.
- Migration 0013 additive. Son annulation supprime la file d'envoi et les préférences de veille
  par email, et rien d'autre.

## Limites

- **Aucune garantie de remise.** « Envoyé » signifie seulement que le serveur SMTP a accepté
  l'email. Les rebonds et les plaintes (signalement en indésirable) ne sont pas suivis : il faut
  les consulter chez le fournisseur.
- **Pas de lien de désinscription en un clic.** Pour les alertes, on se désinscrit sur la page
  Veille, après connexion. Des emails transactionnels à faible volume n'y sont en principe pas
  tenus, mais à vérifier selon le fournisseur et les destinataires.
- **Pas de version HTML** : texte brut seulement, lisible partout, sans pixel de suivi.
- **Français seulement.** L'interface est multilingue, mais les emails ne sont pas encore
  traduits : la langue préférée de l'utilisateur n'est pas stockée.
- **Au-delà de 1 000 alertes en attente pour un même compte**, le décompte de l'objet plafonne.
- **Pas de suppression automatique.** La file conserve les adresses des destinataires : à purger
  selon la politique de conservation d'AMD Digital (non décidée ici).
- **Cloud Scheduler** a besoin de son agent de service Google (créé d'office dans les projets
  récents). S'il manque, la planification échoue : `gcloud scheduler jobs describe` le montre.
