"""Espaces « Banque », « Cabinet », « Entreprise » (phase 9).

Ce sont des PRÉRÉGLAGES sur le même moteur Droit de Djibouti, pas des modules :
  - `prompt` : un paragraphe d'orientation ajouté au prompt système (public,
    points à mettre en avant). Il ne lève aucune règle : chaque affirmation
    reste sourcée, et le texte le rappelle ;
  - `domains` : filtre de domaines sur le corpus (colonne legal_documents.domain,
    texte libre saisi dans la bibliothèque). Les documents SANS domaine restent
    toujours inclus : le filtre n'écarte que les textes classés dans un autre
    domaine. L'utilisateur peut l'élargir à tout le corpus question par question ;
  - `templates` : modèles de rédaction (phase 8) = un type de document + une
    consigne de structure FIXE (jamais du contenu juridique).

Choisi par organisation (organizations.workspace, migration 0009) par son
administrateur ou un super administrateur. Le moteur Xeer Ciise n'est pas
concerné (on ne modifie pas son prompt).
"""
import unicodedata

DEFAULT = "general"

WORKSPACES: dict[str, dict] = {
    "general": {
        "label": "Généraliste",
        "description": "Aucun préréglage : tout le corpus, consignes par défaut.",
        "prompt": "",
        "domains": None,
        "templates": [],
    },
    "banque": {
        "label": "Banque",
        "description": "Établissements de crédit et services financiers.",
        "prompt": (
            "L'utilisateur travaille dans un établissement bancaire ou financier (conformité, "
            "juridique, engagements). Quand les passages le permettent, mets en avant les "
            "obligations de l'établissement, les garanties et les délais ; signale en points de "
            "vigilance ce qui relève d'une vérification par la conformité."),
        "domains": ["bancaire", "banque", "financier", "monétaire", "commercial", "obligations",
                    "sûretés", "fiscal"],
        "templates": [
            {"code": "note_conformite", "label": "Note de conformité", "doc_type": "note",
             "guidance": "Note interne de conformité : identifie les obligations qui ressortent "
                         "des passages pour l'établissement, puis les points à confirmer avec la "
                         "conformité."},
            {"code": "courrier_client", "label": "Courrier à un client", "doc_type": "courrier",
             "guidance": "Courrier de l'établissement à un client : ton courtois et factuel ; "
                         "aucune information de compte, aucun montant ni aucune date qui ne "
                         "figure dans les faits."},
        ],
    },
    "cabinet": {
        "label": "Cabinet d'avocats",
        "description": "Avocats et conseils juridiques.",
        "prompt": (
            "L'utilisateur est un avocat ou un juriste de cabinet. Sois rigoureux sur les "
            "références, distingue ce que disent les passages de ce qu'ils ne tranchent pas, et "
            "signale en points de vigilance les arguments qu'une partie adverse pourrait tirer "
            "des mêmes passages."),
        "domains": None,   # un cabinet couvre tous les domaines
        "templates": [
            {"code": "consultation_client", "label": "Consultation pour un client",
             "doc_type": "consultation",
             "guidance": "Consultation adressée au client du cabinet : réponse d'abord, puis "
                         "raisonnement, puis ce qu'il faut vérifier avant d'agir."},
            {"code": "mise_en_demeure", "label": "Projet de mise en demeure",
             "doc_type": "courrier",
             "guidance": "Projet de mise en demeure : rappelle les faits communiqués, "
                         "l'obligation en cause d'après les passages, et la demande. Le délai "
                         "accordé est « [à compléter] » sauf s'il figure dans les faits."},
            {"code": "note_dossier", "label": "Note de dossier", "doc_type": "note",
             "guidance": "Note de dossier interne : état des textes applicables d'après les "
                         "passages et questions ouvertes."},
        ],
    },
    "entreprise": {
        "label": "Entreprise",
        "description": "Directions juridiques et ressources humaines.",
        "prompt": (
            "L'utilisateur travaille dans une entreprise (direction juridique ou ressources "
            "humaines). Quand les passages le permettent, mets en avant les obligations de "
            "l'employeur ou de la société, les démarches et les délais ; reste concret."),
        "domains": ["travail", "social", "commercial", "sociétés", "fiscal", "obligations"],
        "templates": [
            {"code": "note_rh", "label": "Note RH", "doc_type": "note",
             "guidance": "Note interne pour les ressources humaines : règles qui ressortent des "
                         "passages, conséquences pratiques, points à confirmer."},
            {"code": "courrier_salarie", "label": "Courrier à un salarié", "doc_type": "courrier",
             "guidance": "Courrier de l'employeur à un salarié : ton neutre ; n'affirme aucune "
                         "faute ni aucun fait qui ne figure dans les faits communiqués."},
        ],
    },
}

PROMPT_RULE = ("Ce contexte oriente la présentation uniquement : il n'autorise aucune "
               "affirmation sans passage.")


class WorkspaceError(ValueError):
    pass


def get(code: str | None) -> dict:
    return WORKSPACES.get(code or DEFAULT) or WORKSPACES[DEFAULT]


def check(code: str) -> str:
    if code not in WORKSPACES:
        raise WorkspaceError(f"Espace inconnu : « {code} ».")
    return code


def fold(text: str) -> str:
    """Minuscules sans accents, espaces réduits (comparaison des domaines)."""
    text = unicodedata.normalize("NFKD", text.strip().lower())
    return " ".join("".join(c for c in text if not unicodedata.combining(c)).split())


def domains_for(code: str | None, enabled: bool = True) -> tuple[str, ...] | None:
    """Domaines (repliés) du filtre, ou None si pas de filtre."""
    domains = get(code)["domains"]
    if not enabled or not domains:
        return None
    return tuple(sorted({fold(d) for d in domains}))


def prompt_block(code: str | None) -> str:
    ws = get(code)
    if not ws["prompt"]:
        return ""
    return f"Contexte d'usage (espace « {ws['label']} ») : {ws['prompt']} {PROMPT_RULE}\n"


def template(code: str | None, template_code: str) -> dict:
    for t in get(code)["templates"]:
        if t["code"] == template_code:
            return t
    raise WorkspaceError("Modèle de document indisponible dans l'espace de votre organisation.")


def public(code: str | None) -> dict:
    """Description affichable (sans le texte du prompt)."""
    c = code if code in WORKSPACES else DEFAULT
    ws = WORKSPACES[c]
    return {"code": c, "label": ws["label"], "description": ws["description"],
            "domains": ws["domains"] or [],
            "templates": [{k: t[k] for k in ("code", "label", "doc_type")} for t in ws["templates"]]}


def catalog() -> list[dict]:
    return [public(code) for code in WORKSPACES]
