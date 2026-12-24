# Page d'accueil (phase 11)

Backlog : « Refonte de la landing page : à faire une fois le produit stabilisé, sans clients,
chiffres ni témoignages inventés. »

## Principes
- **Aucun chiffre en dur.** Les volumes affichés (pages et passages du Xeer Ciise, textes et
  articles publiés du droit de Djibouti, date de dernière publication) viennent de
  `GET /api/public/overview`, qui les compte à la source à chaque calcul (cache de 5 minutes).
  Une valeur inconnue vaut `null` et n'est pas affichée. Le bandeau « 131 / 173 / 4 / 100 % »
  a été retiré : 131 et 173 étaient exacts au moment de l'audit mais figés dans le HTML, et
  « 100 % réponses avec page source » n'était pas vérifiable (le Xeer ne passe pas par le
  validateur de citations du moteur Droit).
- **Ne sont annoncées que les fonctions actives sur le serveur.** Chaque bloc `data-feature`
  est masqué (`hidden`) dans le HTML et n'apparaît que si l'API confirme la fonction : moteur
  Droit, comparatif, documents privés, analyse de contrats, rédaction, espaces, veille.
  Sans JavaScript ou si l'API échoue, la page décrit uniquement l'offre Xeer Ciise, toujours
  disponible. Aujourd'hui en production (`LAW_ENGINE_ENABLED=0`), la page ne parle donc pas du
  droit de Djibouti.
- **Aucun client, partenaire, témoignage, certification ni délai promis.** Retirés : « Le plus
  populaire » (non mesuré), « Réponse sous 24 h » (engagement non documenté), « Paiements
  sécurisés » (remplacé par « Moyens de paiement acceptés »), « Authentification chiffrée »
  (les mots de passe sont hachés en PBKDF2, pas chiffrés).
- **Mentions obligatoires** : « Outil d'aide à la recherche. Ne constitue pas un avis
  juridique. » ; le Xeer Ciise est présenté comme droit coutumier, distinct de la loi de l'État ;
  les deux référentiels ne sont jamais fusionnés.
- **Tarifs et paiements inchangés** : mêmes offres, mêmes libellés, mêmes moyens de paiement.
  Le quota gratuit et le prix Premium sont en plus relus depuis `config` par l'API pour rester
  alignés sur la facturation.

## Fichiers
- `frontend/index.html` : contenu refondu, même charte (`assets/xeer.css`), même formulaire
  de devis (`POST /api/billing/org-lead`), mêmes liens PWA / APK.
- `app/routers/public.py` : `GET /api/public/overview`, publique, sans donnée personnelle.
  Le nombre de passages du Xeer est lu sur la collection `xeer_chunks` en lecture seule
  (index déjà chargé, sinon client Chroma sur le même dossier) ; la logique du moteur Xeer
  n'est pas modifiée.
- `frontend/sw.js` : cache `xeer-ai-v8` (la page d'accueil est en cache hors ligne).
- Tests : `tests/test_landing.py`.

## Rollback
Revenir au commit précédent de `frontend/index.html` et `frontend/sw.js`, retirer
`app/routers/public.py` et sa ligne dans `app/main.py`. Aucune migration, aucune donnée.
