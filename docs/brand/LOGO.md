# Logo Xeer AI : intégration (phase 14)

Le logo retenu est la « nouvelle proposition » livrée par Claude Design à partir de
`docs/brand/LOGO_PROMPT.md`. Les sources sont archivées dans `docs/brand/logo/` (SVG, PNG, LISEZMOI).
Les trois premières pistes ne sont pas versionnées.

## Fichiers servis

| Usage | Fichier |
|---|---|
| Logo, fond sombre (accueil, pages légales, bibliothèque, admin, barre latérale ; application, organisation et veille en thème sombre) | `frontend/assets/brand/logo-couleur-fond-sombre.svg` |
| Logo, fond clair (application, organisation et veille en thème clair) | `frontend/assets/brand/logo-couleur-fond-blanc.svg` |
| Symbole seul (barre de l'application sur mobile) | `frontend/assets/brand/symbole-couleur-fond-{blanc,sombre}.svg` |
| Monochromes (or, blanc, noir), fond or | `frontend/assets/brand/logo-*.svg`, `symbole-*.svg` |
| Favicon | `frontend/assets/favicon.svg`, `favicon-32.png`, `favicon-16.png` |
| Icônes PWA / APK | `frontend/assets/icon.svg`, `icon-maskable.svg`, `icon-{192,512}.png`, `icon-maskable-{192,512}.png` |
| Écran d'accueil iOS | `frontend/assets/apple-touch-icon.png` (180 × 180, issu de l'icône maskable) |
| Carte de partage | `frontend/assets/og-cover.jpg` (1200 × 675, converti du PNG livré) |
| Exports DOCX / PDF | `app/drafting/assets/logo-xeer-ai.png` (rendu du logo fond blanc) |

## Règles d'usage (reprises du LISEZMOI)
- Le X du symbole fait partie du mot : **ne jamais accoler le symbole au logo** (X répété).
- Le seul texte du logo est « Xeer AI ». Aucun slogan, chiffre ou mention « officiel ».
- Fond sombre : version `fond-sombre` ou blanc ; fond clair : `fond-blanc` ou noir.

## Exports
Le logo est en haut à gauche de chaque page du PDF, et sous le marquage dans l'en-tête du DOCX. Le
marquage « Projet à valider par un avocat » reste sur chaque page, et reste la première ligne de
l'en-tête du DOCX. Si le PNG manque dans l'image, l'export se fait sans logo, sans erreur.

## Application Android (APK / TWA)
L'icône d'un APK déjà installé **ne change qu'avec une nouvelle version de l'APK** :
1. régénérer le projet avec Bubblewrap ou PWABuilder (`docs/MOBILE_APK.md`), qui lit les PNG du manifeste ;
2. incrémenter le `versionCode` ;
3. publier.

La PWA installée depuis le navigateur met son icône à jour d'elle-même, au rythme du navigateur
(parfois plusieurs jours).

## Rollback
Revert de la PR. Les anciennes icônes reviennent avec le code, et le cache du service worker
(`xeer-ai-v9`) est remplacé au déploiement suivant.
