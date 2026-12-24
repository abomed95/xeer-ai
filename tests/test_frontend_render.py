"""Rendu des réponses côté client (frontend/assets/render.js), exécuté sous Node.

Vérifie l'échappement (aucun HTML du modèle interprété), les six sections,
les références cliquables, le bloc comparatif et les métadonnées affichées.
Ignoré si Node n'est pas installé.
"""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

RENDER = Path(__file__).resolve().parents[1] / "frontend" / "assets" / "render.js"
FRONTEND = RENDER.parents[1]
NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(NODE is None, reason="Node.js absent")


def _js(expr: str):
    script = f"const R = require({json.dumps(str(RENDER))}); console.log(JSON.stringify({expr}));"
    out = subprocess.run([NODE, "-e", script], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


LAW_SRC = {"engine": "law", "document": "Code fictif de test", "article": "Article 7",
           "page": "3", "legal_status": "in_force", "official_reference": None,
           "authority": None, "publication_date": None, "effective_from": "2020-05-01"}
SIX = "\n".join(f"### {i}. {t}\nTexte {i}." for i, t in enumerate(
    ["Synthèse", "Analyse", "Fondement documentaire", "Références précises",
     "Points de vigilance", "Limites de l'analyse"], start=1))


def test_six_sections_et_mention():
    html = _js(f"R.renderAnswer({json.dumps(SIX + chr(10) + chr(10) + 'Outil d' + chr(39) + 'aide à la recherche. Ne constitue pas un avis juridique.')}, [], 'law')")
    assert html.count('<div class="sec">') == 6
    assert "<h3>1. Synthèse</h3>" in html and "<h3>6. Limites de l&#39;analyse</h3>" in html
    assert '<p class="disclaimer">' in html


def test_html_du_modele_echappe():
    html = _js("R.renderAnswer('<img src=x onerror=alert(1)> **gras** [<b>x</b>]', [], 'law')")
    assert "<img" not in html and "&lt;img" in html
    assert "<strong>gras</strong>" in html
    assert "<b>" not in html


def test_reference_droit_cliquable():
    text = "Le congé est prévu [Code fictif de test, Article 7, p. 3 ; Autre texte, Article 1]."
    html = _js(f"R.renderAnswer({json.dumps(text)}, [{json.dumps(LAW_SRC)}], 'law')")
    assert '<button type="button" class="ref-link" data-src="0">Code fictif de test, Article 7, p. 3</button>' in html
    assert "Autre texte, Article 1" in html and html.count("ref-link") == 1


def test_page_xeer_cliquable():
    src = {"engine": "xeer", "page": "012"}
    html = _js(f"R.renderAnswer('Xigasho : bogga 12 ; voir aussi page 40.', [{json.dumps(src)}], 'xeer')")
    assert 'data-src="0">bogga 12</button>' in html
    assert 'data-xeer-page="40">page 40</button>' in html


def test_bloc_comparatif_rappel_en_tete():
    text = "Les deux référentiels n'ont pas la même force juridique.\n\n### Convergences\nx"
    html = _js(f"R.renderComparison({json.dumps(text)})")
    assert html.startswith('<div class="notice" role="note">Les deux référentiels')
    assert "<h3>Convergences</h3>" in html


def test_metadonnees_droit_sans_invention():
    fields = dict(_js(f"R.sourceFields({json.dumps(LAW_SRC)})"))
    assert fields["Autorité"] == "non renseignée"
    assert fields["Référence"] == "non renseigné"
    assert fields["Statut"] == "En vigueur"
    assert fields["Date"] == "en vigueur depuis le 1 mai 2020"
    no_date = dict(_js(f"R.sourceFields({json.dumps({**LAW_SRC, 'effective_from': None})})"))
    assert no_date["Date"] == "non renseignée"


def test_metadonnees_xeer():
    fields = dict(_js("R.sourceFields({engine: 'xeer', page: '012'})"))
    assert fields["Page"] == "12"
    assert fields["Chapitre"] == "non indexé dans le corpus"


def test_texte_brut_des_trois_blocs():
    blocks = [{"title": "Analyse Xeer Ciise", "answer": "a"},
              {"title": "Analyse droit djiboutien", "answer": "b"},
              {"title": "Analyse comparative", "answer": "c"}]
    text = _js(f"R.plainText('ignoré', {json.dumps(blocks)})")
    assert text == "Analyse Xeer Ciise\n\na\n\nAnalyse droit djiboutien\n\nb\n\nAnalyse comparative\n\nc"


def test_charte_sans_emoji_ni_degrade():
    """Espace de consultation : pas d'emojis dans l'interface, pas de dégradés."""
    import re

    emoji = re.compile("[\U0001F300-\U0001FAFF\u2600-\u27BF\u2B50\u2728]")
    for name in ("app.html", "assets/theme.css", "assets/render.js"):
        text = (FRONTEND / name).read_text(encoding="utf-8")
        assert not emoji.search(text), name
        assert "gradient" not in text, name
    css = (FRONTEND / "assets/theme.css").read_text(encoding="utf-8")
    for color in ("#101B2D", "#182A43", "#C5A46D", "#F5F7FA", "#FFFFFF", "#202B3C"):
        assert color in css


def test_shell_pwa_a_jour():
    sw = (FRONTEND / "sw.js").read_text(encoding="utf-8")
    assert '"/assets/theme.css"' in sw and '"/assets/render.js"' in sw
    assert "/api/" in sw  # l'API n'est jamais mise en cache


def test_choix_du_moteur_avant_la_question():
    """Pastilles au-dessus de la saisie ; saisie désactivée tant qu'aucun moteur n'est choisi."""
    html = (FRONTEND / "app.html").read_text(encoding="utf-8")
    assert 'id="engine-pills" role="radiogroup"' in html
    assert 'id="question" rows="1" dir="auto"' in html and "disabled></textarea>" in html
    css = (FRONTEND / "assets/theme.css").read_text(encoding="utf-8")
    assert '.engine-pill[aria-checked="true"] { background: var(--navy)' in css


def test_source_document_interne():
    """Phase 6 : un extrait de document privé n'est jamais présenté comme un texte de loi."""
    src = {"engine": "law", "organization_document_id": 7, "document": "Document interne : Bail",
           "article": "extrait 1", "page": "2", "legal_status": "internal"}
    fields = dict(_js(f"R.sourceFields({json.dumps(src)})"))
    assert fields["Nature"] == "document interne de l'organisation (pas un texte de loi)"
    assert "Autorité" not in fields and "Référence" not in fields
    assert _js(f"R.sourceTitle({json.dumps(src)})") == "Document interne : Bail — extrait 1"


def test_case_documents_organisation_et_page_organisation():
    html = (FRONTEND / "app.html").read_text(encoding="utf-8")
    assert 'id="org-docs"' in html and "Inclure les documents de mon organisation" in html
    assert "include_org_documents = true" in html
    org = (FRONTEND / "org.html").read_text(encoding="utf-8")
    for route in ("/api/org/documents", "/api/org/members", "/api/org/invitations",
                  "/api/audit-logs"):
        assert route in org


def test_rendu_analyse_de_contrat():
    """Phase 7 : « présent dans le contrat » et « suggestions de l'IA » séparés ; tout échappé."""
    analysis = {"status": "partial", "result": {
        "document": {"title": "Contrat <fictif>"},
        "found": {"parties": [{"name": "Alpha", "role": "Client", "quote": "la société Alpha",
                               "chunk_index": 0, "page": 1}],
                  "obligations": [], "clauses": [],
                  "deadlines": [{"label": "Fin", "date_text": "31 décembre 2027",
                                 "date_iso": "2027-12-31", "quote": "prend fin le 31 décembre 2027",
                                 "chunk_index": 2, "page": 2}]},
        "suggestions": [{"topic": "clause_absente", "text": "Pas de pénalités <b>.",
                         "quote": None}],
        "limits": ["Limite fictive."], "notice": "Outil d'aide à la recherche."}}
    html = _js(f"R.renderContractAnalysis({json.dumps(analysis)})")
    found = html.index("Présent dans le contrat")
    sugg = html.index("Suggestions de l'IA")
    assert found < sugg
    assert "« la société Alpha »" in html and "extrait 1, p. 1" in html
    assert "31 décembre 2027" in html and "Analyse partielle" in html
    assert html.count("Suggestion de l'IA</span>") == 1
    assert "Pas de pénalités &lt;b&gt;." in html and "Contrat &lt;fictif&gt;" in html
    assert "Aucun élément vérifié." in html   # obligations vides : rien d'inventé
    org = (FRONTEND / "org.html").read_text(encoding="utf-8")
    assert "/api/org/analyses/" in org and "renderContractAnalysis" in org


def test_rendu_projet_genere():
    """Phase 8 : marquage en tête, faits « non vérifiés » échappés, formules du courrier."""
    draft = {"content": {
        "doc_type": "courrier", "title": "Projet de courrier — Congé <fictif>",
        "subject": "Congé annuel", "facts": "Ligne 1\n<img src=x onerror=alert(1)>",
        "recipient": "Société Beta", "sender": "",
        "sections": [{"title": "Objet", "body": "Demande de congé [Code fictif, Article 2]."},
                     {"title": "Corps du courrier", "body": "- point **un**\n- point deux"}],
        "status_notes": ["Code fictif, Article 2 : statut à vérifier."],
        "mark": "Projet à valider par un avocat", "notice": "Outil d'aide à la recherche."}}
    html = _js(f"R.renderDraft({json.dumps(draft)})")
    assert html.index("PROJET À VALIDER PAR UN AVOCAT") < html.index("<h2>")
    assert "Congé &lt;fictif&gt;" in html and "&lt;img src=x" in html and "<img" not in html
    assert "<dt>Expéditeur</dt><dd>[à compléter]</dd>" in html
    assert "Madame, Monsieur," in html and "[signature à compléter]" in html
    assert "<li>point <strong>un</strong></li>" in html
    assert "Faits communiqués par l'utilisateur (non vérifiés)" in html
    org = (FRONTEND / "org.html").read_text(encoding="utf-8")
    assert "/api/org/drafts" in org and "renderDraft" in org


def test_espaces_dans_l_interface():
    """Phase 9 : filtre d'espace dans la consultation, onglet Espace, modèles de rédaction."""
    draft = {"content": {"doc_type": "note", "title": "Note", "subject": "Objet",
                         "template": {"code": "note_rh", "label": "Note <RH>"},
                         "sections": [], "mark": "Projet à valider par un avocat"}}
    html = _js(f"R.renderDraft({json.dumps(draft)})")
    assert "<dt>Modèle</dt><dd>Note &lt;RH&gt;</dd>" in html
    app = (FRONTEND / "app.html").read_text(encoding="utf-8")
    assert 'id="ws-filter"' in app and "body.workspace_filter" in app
    org = (FRONTEND / "org.html").read_text(encoding="utf-8")
    assert "/api/org/workspace" in org and 'id="draft-template"' in org
    admin = (FRONTEND / "admin.html").read_text(encoding="utf-8")
    assert "data-ows" in admin


def test_vocabulaire_suppression_et_invitation_admin():
    """Phase 9 (suite) : domaines en liste fermée, suppression de projet, invitation d'admin."""
    lib = (FRONTEND / "library.html").read_text(encoding="utf-8")
    assert '<select class="input" id="u-domain"' in lib and "ancienne valeur, hors liste" in lib
    org = (FRONTEND / "org.html").read_text(encoding="utf-8")
    assert 'id="btn-draft-delete"' in org and 'method: "DELETE"' in org
    admin = (FRONTEND / "admin.html").read_text(encoding="utf-8")
    assert "/invitations`" in admin and "admin_invitation" in admin


def test_veille_dans_l_interface():
    """Phase 10 : bouton Suivre dans la visionneuse, lien Veille, page watch.html échappée."""
    app = (FRONTEND / "app.html").read_text(encoding="utf-8")
    assert 'id="btn-follow"' in app and 'id="btn-follow-doc"' in app and 'id="link-watch"' in app
    assert "/api/watch/status" in app and 'scope }' in app
    page = (FRONTEND / "watch.html").read_text(encoding="utf-8")
    assert "Ne constitue pas un avis juridique" in page and "<ins>${esc(t)}</ins>" in page


def test_campagnes_dans_la_bibliotheque():
    """Phase 12 : tableau de bord d'élargissement du corpus, valeurs échappées."""
    lib = (FRONTEND / "library.html").read_text(encoding="utf-8")
    assert 'id="campaigns"' in lib and "/api/library/campaigns" in lib
    assert "${esc(t.title)}" in lib and "${esc(m)}" in lib and "data-target-add" in lib
    assert "aucun texte publié n'est masqué" in lib
