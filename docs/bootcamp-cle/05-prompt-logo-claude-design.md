# 05 — Prompt Claude Design : logo Xeer AI

Copiez **tout le bloc ci-dessous** dans Claude Design. Il fixe le concept, la palette et les
déclinaisons ; Claude Design proposera des variantes que vous affinerez.

> Les couleurs et polices sont celles de la **nouvelle interface** (`frontend/assets/xeer.css`) :
> si vous en changez dans Claude Design, reportez-les dans les variables `--x-*` du fichier CSS.

---

```text
Rôle : tu es directeur artistique d'un grand laboratoire d'IA. Crée l'identité visuelle complète
(logo + déclinaisons) de « Xeer AI ».

## Le produit
Xeer AI est un assistant d'intelligence artificielle qui rend consultable le Xeer Ciise, le droit
coutumier de la communauté Ciise (Djibouti, Éthiopie, Somaliland). Le Xeer est historiquement
débattu par les anciens assis en cercle à l'ombre d'un acacia ; le mot « xeer » signifie
« pacte, accord commun ». L'application répond en somali, arabe, français et anglais, et cite
toujours la page source. Créé par AMD Digital, Djibouti.

## Le concept du symbole : un « X » qui est un pacte
Le X est l'élément central et doit être reconnaissable seul, même à 16 px.
- Construis le X avec DEUX traits qui se croisent :
  1. un trait organique, légèrement courbé, évoquant une branche d'acacia / une racine
     → la tradition, les anciens, la parole transmise ;
  2. un trait net et géométrique, terminé par de petits nœuds de réseau neuronal
     → l'intelligence artificielle.
- Au point de croisement : un point (ou losange) doré = « l'accord », le pacte commun, la règle
  partagée. C'est le cœur du logo.
- Optionnel : un cercle très fin, ouvert, autour du X = le cercle des anciens (le « shir »).
  Il doit rester discret et disparaître dans les petites tailles.
- Les 4 extrémités du X peuvent suggérer les 4 langues (variation subtile d'épaisseur ou de
  terminaison), sans ajout de texte.

## Contraintes
- Moderne, minimal, premium, « géant de l'IA » (niveau OpenAI, Anthropic, Microsoft Copilot,
  Apple Intelligence) MAIS reconnaissable comme africain/est-africain par la matière, pas par le cliché.
- INTERDIT : balance de la justice, marteau de juge, drapeau, carte de pays, symbole religieux ou
  clanique, chameau, silhouette d'arbre réaliste, cerveau en circuit imprimé, robot, ampoule.
- Lisible en une seule couleur. Fonctionne sur fond sombre ET clair.
- Aucune ressemblance avec le logo X (ex-Twitter) ni avec un logo existant : le X doit être
  asymétrique (un trait organique, un trait géométrique) précisément pour s'en distinguer.
- Construction sur grille, courbes propres, épaisseurs optiquement compensées.

## Palette (à respecter)
- Nuit (fond principal) : #0A0F1F
- Lagune (turquoise mer Rouge) : #19D3C5
- Ciel (bleu d'Afrique de l'Est) : #5AA9FF
- Ambre acacia (or chaud, l'accord) : #F5B544
- Ivoire (fond clair) : #F7F4EC
- Dégradé signature du X : Lagune → Ciel (135°), point central en Ambre.

## Typographie du logotype
- « Xeer » en Sora SemiBold (géométrique, tech), interlettrage −2 %.
- « AI » en Sora Regular, couleur Ciel ou dégradé.
- Version arabe du nom (« حير AI » ou translittération validée) en IBM Plex Sans Arabic —
  propose-la mais signale qu'elle doit être validée par un locuteur.
- Slogan optionnel : « La sagesse des anciens, à portée de question. »

## Livrables (toutes dimensions)
1. Symbole seul (le X) : couleur, monochrome blanc, monochrome nuit.
2. Logotype horizontal (symbole + « Xeer AI ») et version empilée (symbole au-dessus).
3. Favicon : 16×16, 32×32, 48×48 (version simplifiée : X plein + point, sans cercle).
4. Apple touch icon : 180×180.
5. PWA : 192×192 et 512×512, + versions « maskable » avec le symbole dans la zone de
   sécurité centrale de 80 % (fond Nuit plein, pas de transparence).
6. Android adaptive icon : premier plan 108×108 dp, symbole dans les 72 dp centraux, arrière-plan Nuit séparé.
7. Icône App Store / Play Store : 1024×1024 et 512×512.
8. Image de partage (Open Graph) : 1200×630 — X géant à gauche avec lueur douce, logotype et
   slogan à droite, fond Nuit avec léger grain.
9. Écran de démarrage mobile : 1242×2688 (fond Nuit, symbole centré).
10. Avatar réseaux sociaux : 400×400 (cercle).
11. Animation de chargement : le trait « acacia » et le trait « réseau » se dessinent puis se
    croisent, le point ambre s'allume (1,2 s, boucle douce) — fournis-la en SVG animé ou Lottie.
12. Mini charte : zone de protection (= hauteur du point central × 2), taille minimale (16 px
    symbole / 80 px logotype), usages interdits (déformer, changer les couleurs, ajouter une ombre).

Exporte en SVG (vectoriel, chemins vectorisés) + PNG. Présente 3 pistes différentes du concept
avant de finaliser, et explique en 2 lignes le sens de chacune.
```

---

## Après Claude Design : intégration dans le projet

| Fichier exporté | Où le mettre |
|---|---|
| Symbole SVG couleur | `frontend/assets/xeer-mark.svg` (remplace la version provisoire) |
| Icône 512 (SVG) | `frontend/assets/icon.svg` |
| Icône maskable | `frontend/assets/icon-maskable.svg` |
| Open Graph 1200×630 | `frontend/assets/og-cover.jpg` |
| PNG 192 / 512 | `frontend/assets/icon-192.png`, `icon-512.png` + ajouter dans `manifest.webmanifest` |

**Limites** : un générateur de design produit des propositions, pas un dépôt de marque. Avant
d'imprimer, vérifiez l'absence de logo similaire (recherche d'images inversée) et, si vous visez la
protection, déposez la marque auprès de l'**ODPIC** (Office djiboutien de la propriété industrielle et commerciale).
