# Logo Xeer AI : fichiers

**Version recommandée : `nouvelle-proposition/`.** Elle contient `logo-*` (nom complet, le X fait partie du mot) et `symbole-*` (le X seul). N’accolez jamais le symbole au logo : le X serait répété.

Les trois dossiers `piste-*` gardent les premières pistes. Dans chacun :

- `symbole-*`, `logotype-*`, `horizontal-*` : SVG vectoriels à fond transparent (couleur sur fond sombre, couleur sur fond blanc, or, blanc, noir). Le texte est converti en tracés.
- `icon.svg`, `icon-maskable.svg` : mêmes noms et même format que dans `frontend/assets/` (512 × 512, coins à 112 ou plein cadre).
- `favicon.svg` : symbole agrandi pour les petites tailles (tracé renforcé pour la piste 2).
- `og-cover.svg` : carte de partage 1200 × 675.
- `png/` : icônes 512 et 192, maskable 512 et 192, favicons 32 et 16, carte de partage.

## Intégration

Depuis le dossier retenu, copier `icon.svg` et `icon-maskable.svg` dans `frontend/assets/`, puis les PNG, et compléter `manifest.webmanifest` :

```json
"icons": [
  { "src": "/assets/icon.svg", "sizes": "any", "type": "image/svg+xml", "purpose": "any" },
  { "src": "/assets/icon-maskable.svg", "sizes": "any", "type": "image/svg+xml", "purpose": "maskable" },
  { "src": "/assets/icon-192.png", "sizes": "192x192", "type": "image/png", "purpose": "any" },
  { "src": "/assets/icon-512.png", "sizes": "512x512", "type": "image/png", "purpose": "any" },
  { "src": "/assets/icon-maskable-192.png", "sizes": "192x192", "type": "image/png", "purpose": "maskable" },
  { "src": "/assets/icon-maskable-512.png", "sizes": "512x512", "type": "image/png", "purpose": "maskable" }
]
```

`index.html` référence `og-cover.jpg` : convertir le PNG en JPG ou modifier la balise `og:image`.
