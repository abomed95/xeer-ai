# Espace de consultation et mode comparatif (phase 5)

## Parcours

1. **Nouvelle consultation** : trois cartes (Xeer Ciise, Droit de Djibouti, Mode
   comparatif). Une carte est grisée tant que son moteur n'est pas disponible
   (`GET /api/engines`). La saisie reste bloquée tant qu'aucun moteur n'est choisi.
   **Pastilles au-dessus de la zone de saisie** (« Xeer Ciise », « Droit de Djibouti »,
   « Comparer les deux ») : le référentiel se choisit AVANT d'écrire. La pastille choisie
   devient foncée (navy ; or en mode sombre). Rien n'est présélectionné.
2. Le **moteur actif** reste affiché dans la barre sous l'en-tête, pendant toute la
   consultation. L'historique indique le moteur de chaque consultation.
3. **Changer de moteur** ouvre une nouvelle consultation. Si la consultation en cours
   contient déjà des échanges, une confirmation explicite est demandée. Le serveur
   refuse de toute façon (409) une question adressée à un autre moteur dans une
   conversation existante.

## Rendu des réponses

- Markdown réduit (`frontend/assets/render.js`). Le texte est **échappé avant**
  toute mise en forme : aucun HTML venant du modèle ou du corpus n'est interprété.
- Chaque titre `### …` ouvre une section, ce qui affiche les 6 sections du moteur Droit.
  La mention « Outil d'aide à la recherche… » est mise en forme à part.
- **Références cliquables** :
  - Droit : les références `[Titre, Article N, p. X]` écrites par le serveur
    (`SourceRef.readable`) sont reliées à la source correspondante.
  - Xeer : `bogga N` et `page N` ouvrent la page N du corpus.
- **Sources** :
  - Droit : texte, référence officielle, article, date, autorité, statut et page.
  - Xeer : corpus et page.
  - Un champ absent du corpus s'affiche « non renseigné(e) ». Rien n'est déduit.
- **Copier** copie le texte brut (les trois blocs, titrés, en mode comparatif).
  **Exporter en PDF** passe par l'impression du navigateur, avec la mention légale ;
  c'est le même mécanisme qu'avant la phase 5, sans dépendance nouvelle.

## Visionneuse de sources (`/api/sources/...`)

| Route | Contenu | Accès |
|---|---|---|
| `GET /api/sources/xeer/pages/{n}` | texte de la page du corpus (`data/pages/clean`) | utilisateur connecté |
| `GET /api/sources/xeer/pages/{n}.png` | image de la page du PDF source | si `XEER_SOURCE_PDF` existe |
| `GET /api/sources/law/articles/{id}` | article + métadonnées | article **publié** du corpus public |
| `GET /api/sources/law/versions/{v}/pages/{n}.png` | image de la page de l'original | version portant un article publié public |

- Les images sont des PNG rendus par le serveur (pypdfium2). La CSP interdit les
  cadres et les objets ; `img-src blob:` est déjà autorisé.
- Un brouillon, un document rejeté ou un document d'organisation n'est jamais servi
  ici. La bibliothèque (phase 4) reste le seul accès à ces contenus.
- `data/raw` est exclu de l'image Docker (`.dockerignore`). Le PDF est **monté** depuis un bucket
  privé : `deploy/gcp/xeer-source-pdf.sh` crée le bucket (accès uniforme, accès public interdit),
  copie le PDF, donne `roles/storage.objectViewer` sur CE bucket au compte de service, puis :
  - staging : `STAGING_XEER_SOURCE_PDF="1"` dans `config.env`, et `staging-deploy.sh` monte le
    volume Cloud Storage en lecture seule (`/mnt/xeer-sources`, environnement gen2) ;
  - production (`--production --apply`) : nouvelle révision **sans trafic** (tag `pdf`) avec le
    montage et `XEER_SOURCE_PDF`, à tester puis basculer (`update-traffic --to-tags=pdf=100`).
  Sans montage, la visionneuse affiche la page texte du corpus (comportement de repli).

## Moteur comparatif (`app/engines/comparison_engine.py`)

```
question ──┬─> XeerEngine.answer(question, [], ctx)   ─┐   (threads parallèles,
           └─> LawEngine.answer(question, [], ctx)    ─┤    aucun état partagé)
                                                       v
             3e appel LLM : <analyse_xeer>réponse finale</analyse_xeer>
                            <analyse_droit>réponse finale</analyse_droit>
                            (jamais les passages bruts)
                                                       v
             [rappel FIXE de force juridique] + synthèse contrôlée + mention
```

- **Isolation** :
  - Chaque moteur lit son seul corpus, avec son propre prompt.
  - L'historique de la conversation n'est transmis à **aucun** des deux, car il mêlerait les deux référentiels.
  - Le moteur comparatif n'a aucune collection (`collections = frozenset()`).
- **Synthèse** :
  - Elle reçoit uniquement les deux réponses finales, entre délimiteurs, comme données non fiables.
  - Elle est contrôlée : une citation « … » absente des deux analyses, ou un article absent de l'analyse Droit, déclenche une régénération, puis un texte prudent.
- **Rappel de force juridique** : texte fixe écrit par le code, en tête du bloc comparatif. Il dit que les deux référentiels n'ont pas la même force juridique, que le Xeer Ciise est un droit coutumier et non une loi étatique, et que la loi étatique prévaut devant les juridictions de Djibouti.
- **Sans base** côté Droit (ou Xeer) : aucune synthèse (2 appels au lieu de 3), message « Comparaison impossible ».
- **Somali** : message de redirection court (somali et français), sans aucun appel, comme le moteur Droit.
- **LLM** : `registry.get_provider("comparison")` (`LLM_PROVIDER_COMPARISON`, par défaut celui du moteur Droit) ; `LLM_THINKING_COMPARISON` active le mode thinking de Qwen.
- **Disponibilité** : enregistré dès que les moteurs Xeer et Droit le sont. Sinon `POST /api/comparison/chat` répond 501.

## Quota

- Migration `0005_questions_llm_calls` : colonne `questions_log.llm_calls`, par défaut 1.
  Les quotas comptent désormais `SUM(llm_calls)` au lieu de `COUNT(*)`, ce qui est identique pour toutes les lignes existantes.
- Une question comparative **réserve 3** unités avant l'appel. Si le quota ne le permet pas,
  la réponse est 402 avec un message explicite et rien n'est consommé.
- Le poids est ensuite ajusté au nombre réel d'appels : 2 sans synthèse, 0 pour une
  redirection somalie, avec un plancher à 1.
- Le plafond journalier (`DAILY_QUESTION_CAP`) compte aussi les unités.
- Compatibilité : l'ancienne révision de l'application (qui n'écrit pas `llm_calls`) fonctionne
  sur le nouveau schéma. Elle compterait une question comparative pour 1, mais elle ne
  connaît pas ce mode.

## PWA et Android (TWA)

- `POST /api/chat/ask` est inchangé. La réponse gagne seulement des champs (`blocks`,
  `llm_calls`, métadonnées de sources), que les anciens clients ignorent.
- Service worker `xeer-ai-v2` : `theme.css` et `render.js` ajoutés au shell. La stratégie est
  « réseau d'abord » : une PWA déjà installée charge la nouvelle page au prochain lancement en ligne.
- Le manifeste reprend la couleur navy de la charte. Le splash de l'APK est fixé à la
  construction de l'APK (bubblewrap) : il ne change qu'à la prochaine construction.
- Testé dans Chromium (Playwright) en 1280×860, Pixel 5 et Galaxy S8, en mode clair et en mode sombre :
  pas de défilement horizontal, moteur actif visible, bouton d'envoi dans l'écran, service worker enregistré.

## Limites connues

- Le **chapitre** du Xeer n'est pas indexé : les métadonnées des chunks ne contiennent que
  la page. Il n'est donc pas affiché (« non indexé »), plutôt qu'inventé. L'ajouter demanderait
  une ré-indexation de `xeer_chunks`, interdite sans accord (règle de non-modification du moteur Xeer).
- Les réponses Xeer gardent les pictogrammes que leur prompt impose (« 📌 bogga »). Le
  prompt Xeer n'est pas modifiable ; seule l'interface est sans emoji.
- Les autres pages (accueil, admin, bibliothèque) gardent l'ancienne charte : la phase 5
  porte sur l'espace de consultation.
- L'export PDF dépend de l'impression du navigateur (`window.open` puis `window.print`), comme
  avant la phase 5. Le comportement dans la TWA Android n'a pas été vérifié sur un appareil réel
  (pas d'appareil dans cet environnement) : à tester sur l'APK.
