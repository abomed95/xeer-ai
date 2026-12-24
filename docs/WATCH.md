# Veille réglementaire (phase 10)

> Outil d'aide à la recherche. Ne constitue pas un avis juridique.

Backlog : « alerte quand un document publié modifie un article suivi ».

## Principe

- Un utilisateur connecté **suit un article** du corpus public publié (moteur Droit de Djibouti),
  depuis la visionneuse de source : « Suivre cet article ». Le suivi porte sur (document, numéro
  d'article) : il survit aux nouvelles versions du document. Un passage sans numéro d'article ne
  peut pas être suivi seul. Limite : 200 suivis par compte.
- Il peut aussi **suivre le texte entier** (« Suivre tout le texte », portée `document`) : une
  alerte récapitulative par nouvelle version publiée (articles modifiés, ajoutés, retirés, avec la
  différence de chacun, 30 au plus dans le détail), une alerte par article visé par un acte
  modificatif publié, une alerte par statut juridique documenté. Suivre un article ET son texte
  donne deux alertes pour une même modification (suivis indépendants).
- Une **alerte** naît d'un événement enregistré dans le corpus, jamais d'une déduction du LLM :

| Événement | Alerte | Condition |
|---|---|---|
| Publication d'une nouvelle version du document | « Texte modifié » ou « Article absent de la nouvelle version » | comparaison avec la version publiée remplacée (espaces ignorés) ; article inchangé = rien |
| Lien d'amendement posé par un éditeur (`record_amendment`, déjà existant en phase 4) | « Modifié par un acte publié » / « Abrogé par un acte publié » | l'acte modificatif doit être **publié** : alerte au lien s'il l'est déjà, sinon à sa publication |
| Statut juridique documenté (`set-status`) | « Statut juridique mis à jour » | version publiée ; justification obligatoire (déjà exigée) |

- Le système **ne détecte pas seul** qu'une loi modifie l'article d'une autre : ce lien reste une
  décision explicite, justifiée et journalisée d'un éditeur de la bibliothèque (pas d'invention).
- Dédoublonnage : une alerte par article suivi et par événement (`UNIQUE (follow_id, event_key)`) ;
  republier l'acte modificatif ne recrée pas d'alerte.
- **Jamais bloquant** : les alertes sont écrites dans la transaction de l'événement, sous un point de
  sauvegarde ; une erreur de la veille est journalisée et la publication continue.
- Détail d'une alerte : ancienne et nouvelle rédaction (versions archivée et publiée, corpus public)
  et différence mot à mot (`difflib`, bibliothèque standard).
- Pas d'e-mail (aucun service d'envoi dans le projet) : alertes dans l'application, page
  `watch.html`, lien « Veille » avec le nombre d'alertes non lues dans l'en-tête de `app.html`.

## API (utilisateur connecté, filtrée par compte côté serveur)

| Méthode | Route | Rôle |
|---|---|---|
| GET | `/api/watch/status` | disponibilité + nombre d'alertes non lues |
| GET / POST | `/api/watch/follows` | suivis / suivre (`article_id` d'un article publié, `scope` = `article` ou `document`) |
| GET | `/api/watch/follows/by-article/{article_id}` | `follow_id` (article) et `document_follow_id` (texte entier) |
| DELETE | `/api/watch/follows/{id}` | ne plus suivre |
| GET | `/api/watch/alerts?unread=1` | alertes |
| GET | `/api/watch/alerts/{id}` | détail (marque lue) |
| POST | `/api/watch/alerts/read-all` | tout marquer lu |

## Schéma

Migration `0010_regulatory_watch` (PostgreSQL, additive) : `legal_article_follows` (`scope`
article/document, numéro NULL pour un texte entier, unicité par index partiels),
`regulatory_alerts` (`new_version` pour les textes entiers). Corpus public uniquement : pas de RLS, filtre `user_id` côté serveur.
Le moteur Xeer n'est pas concerné.

## Activation

`REGULATORY_WATCH_ENABLED=1` (staging : `STAGING_REGULATORY_WATCH="1"` dans `config.env`).
Les alertes sont enregistrées dès que les tables existent, même drapeau coupé : l'activation
ultérieure ne perd pas d'événement pour les suivis existants (il n'y en a pas tant que le drapeau
est coupé, l'API étant fermée).

## Limites et risques

- Un texte entier n'est comparé que sur ses articles NUMÉROTÉS : une modification d'un passage
  sans numéro (préambule, annexe) ne déclenche pas d'alerte « nouvelle version ».
- Une alerte dépend de la qualité de l'ingestion : un article mal découpé ou renuméroté dans la
  nouvelle version apparaît « absent » (et le nouveau numéro n'est pas suivi). La renumérotation
  n'est pas détectée.
- Les modifications par un autre texte ne déclenchent une alerte que si un éditeur a posé le lien
  d'amendement : sans ce travail éditorial, la veille ne voit rien.
- Le délai entre la parution au Journal officiel et l'alerte = délai de dépôt et de publication dans
  la bibliothèque. La veille ne remplace pas la lecture du JO.
- Pas de notification hors de l'application.

## Rollback

- Code : `rollback.sh` (l'ancien code ignore les tables).
- Neutraliser : `REGULATORY_WATCH_ENABLED=0` (API fermée ; les tables restent).
- Schéma : `alembic downgrade 0009_organization_workspace` supprime les suivis et alertes, rien
  d'autre.
