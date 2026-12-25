# Accessibilité et performance (phase 17)

Revue interne du 25/12/2026. **Ce n'est pas un audit de conformité** : aucune mention
« conforme WCAG » ou « accessible » ne doit en être tirée. Un audit manuel avec des utilisateurs de
lecteurs d'écran reste nécessaire.

## Méthode

- **Audit automatique.** `scripts/audit_a11y.js` lance [axe-core](https://github.com/dequelabs/axe-core)
  (règles WCAG 2.0/2.1 A et AA, plus les bonnes pratiques) dans Chromium. Il passe sur :
  - les 9 pages, connecté et déconnecté ;
  - les thèmes clair et sombre ;
  - le bureau (1280 px) et le mobile (iPhone 13) ;
  - la consultation avec une réponse affichée.

  Cela fait 46 vérifications.
- **Garde-fous permanents.** `tests/test_accessibility.py` vérifie sans navigateur :
  - langue déclarée, un seul `<main>`, au moins un `h1` ;
  - un lien d'évitement vers une cible existante ;
  - un texte alternatif sur chaque image ;
  - un nom accessible pour chaque champ ;
  - la compression des fichiers statiques et la politique de cache.
- **Poids et temps de chargement.** Playwright en 3G lente simulée (400 ms de latence,
  400 kbit/s), vue mobile.

## Corrigé

| Constat (axe) | Pages | Correctif |
|---|---|---|
| Aucune zone principale (`landmark-one-main`), contenu hors zones (`region`) | toutes sauf la consultation | `<main id="contenu">` sur chaque page ; zone de saisie de la consultation en `<section aria-label>` ; barre d'actions mobile de l'accueil en `<nav>` |
| Pas de lien d'évitement | toutes | « Aller au contenu », visible seulement au clavier |
| Champs sans étiquette (`label`, `select-name`, `label-title-only`) | admin, bibliothèque, organisation | 20 étiquettes reliées (`for`), `aria-label` sur les listes et champs des tableaux |
| Écran de connexion sans `h1` (`page-has-heading-one`) | admin, bibliothèque | titre de l'écran passé en `h1` |
| Consultation sans `h1` une fois une réponse affichée | consultation | `h1` permanent, visuellement masqué ; le titre d'accueil passe en `h2` |
| Ordre des titres (`heading-order`) | accueil, admin | illustration de l'accueil sans faux titres ; graphiques admin en `h2` |
| Nom accessible qui ne contient pas le texte visible (`label-content-name-mismatch`) | admin, bibliothèque | `aria-label` retiré du logo (le nom vient de l'image et de la pastille) |
| Tableaux défilants inaccessibles au clavier (`scrollable-region-focusable`) | admin (mobile) | chaque `.table-wrap` devient une région focalisable et nommée (`api.js`) |

Aucun défaut de contraste n'a été détecté, ni en clair ni en sombre.

## Performance

| Page (mobile, 3G lente) | Octets du site avant → après | Premier affichage avant → après |
|---|---|---|
| Accueil | 80 → 26 ko | 1,9 → 1,2 s |
| Consultation | 103 → 36 ko | 2,2 → 1,2 s |
| Organisation | 75 → 27 ko | 1,8 → 1,1 s |
| Veille | 53 → 21 ko | 1,4 → 1,1 s |
| Conditions | 36 → 13 ko | — |

Ce sont des mesures uniques en local : l'ordre de grandeur compte, pas la décimale.

- **Compression gzip** des fichiers statiques (HTML, CSS, JS, SVG, manifeste).
  - **Jamais sur `/api/`.** Une réponse compressée qui contient à la fois un secret (un jeton)
    et un texte choisi par l'attaquant expose à l'attaque BREACH.
  - Les formats déjà compressés sont exclus : PNG, JPEG, PDF, DOCX.
- **Cache navigateur.**
  - `/assets/*` : `public, max-age=3600`. Un déploiement est visible au plus tard une heure après.
  - Pages HTML, `sw.js` et manifeste : `no-cache`, donc revalidés à chaque visite (réponse 304
    si rien n'a changé).
  - API : `no-store`, inchangé.
- **Police Inter** (Google Fonts) chargée sans bloquer le premier affichage. En attendant, la
  police système s'affiche.
- **Service worker** : cache passé en `xeer-ai-v10`.

## Rejouer l'audit

```bash
XEER_DEMO_MODE=1 XEER_DATABASE_PATH=/tmp/a11y.db XEER_SECRET_KEY=... XEER_ADMIN_EMAIL=... \
  XEER_ADMIN_PASSWORD=... XEER_RATE_LIMIT_ENABLED=0 uvicorn app.main:app --port 8765 &
mkdir -p /tmp/axe && (cd /tmp/axe && npm init -y && npm install axe-core@4)
AXE_DIR=/tmp/axe BASE=http://localhost:8765 ADMIN_EMAIL=... ADMIN_PASSWORD=... node scripts/audit_a11y.js
```

Le script crée un compte de test et une organisation fictive. Il refuse de tourner contre la
production.

## Limites

- **Ce qu'axe ne voit pas.** Il détecte environ un tiers des problèmes WCAG. Restent non
  vérifiés :
  - la pertinence des textes alternatifs ;
  - l'ordre de lecture réel ;
  - la gestion du focus dans les fenêtres modales (changement de moteur, visionneuse) ;
  - les annonces des réponses aux lecteurs d'écran (zones `aria-live`).
- **Arabe et écriture de droite à gauche.** Les champs sont en `dir="auto"`, mais l'interface
  complète en arabe n'a pas été relue par un lecteur arabophone.
- **Écrans non couverts par l'audit automatique.** Seules des étiquettes y ont été ajoutées
  (détectées par le test statique) :
  - la bibliothèque connectée en PostgreSQL ;
  - la relecture d'un document ;
  - l'analyse de contrat ;
  - la rédaction.
- **Police.** Le chargement non bloquant passe par un attribut `onload` en ligne, autorisé par
  la CSP actuelle (`'unsafe-inline'`). Si la CSP est durcie, la police système s'affichera :
  rien ne casse.
- **Cache.** Les fichiers de `/assets/` ne sont pas versionnés (pas d'empreinte dans le nom).
  Après un déploiement, un navigateur peut garder l'ancienne version jusqu'à une heure.
