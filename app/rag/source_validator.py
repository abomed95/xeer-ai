"""Contrôle d'une réponse du moteur Droit contre les passages RÉCUPÉRÉS.

Règles (CLAUDE.md, « Pas de source = pas d'affirmation ») :
  1. Tout marqueur [Pn] désigne un passage effectivement récupéré.
  2. Tout texte cité entre guillemets (≥ 4 mots) existe mot pour mot dans le
     passage cité sur la même ligne (à défaut de marqueur sur la ligne : dans
     l'un des passages récupérés). Seuls les espaces, la casse et les
     apostrophes/guillemets typographiques sont normalisés.
  3. Tout « article N » mentionné correspond à un article récupéré.
  4. Dans les sections Analyse, Fondement documentaire et Références, chaque
     paragraphe porte au moins un marqueur.

`strip_invalid` retire les phrases fautives ; le moteur décide ensuite de
régénérer une fois ou de répondre prudemment.
"""
import re
import unicodedata
from dataclasses import dataclass, field

from app.rag.citations import MARKER_RE, SourceRef, markers_in

QUOTE_RE = re.compile(r"«\s*([^»]+?)\s*»|“([^”]+)”|\"([^\"]+)\"")
ARTICLE_MENTION_RE = re.compile(
    r"\b(?:article|art\.?)\s*(premier|1er|\d+(?:\s*[-.]\s*\d+)*)"
    r"(?:\s*(bis|ter|quater|quinquies|sexies)\b)?", re.I)
SECTION_RE = re.compile(r"^#{1,4}\s*([1-6])\s*[.)]", re.M)
CITED_SECTIONS = {2, 3, 4}
MIN_QUOTE_WORDS = 4


@dataclass
class Issue:
    kind: str          # unknown_marker | quote_not_found | unknown_article | uncited_claim | no_citation
    detail: str
    sentence: str = ""


@dataclass
class ValidationResult:
    issues: list[Issue] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.issues


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFKC", text)
    text = (text.replace("’", "'").replace("‘", "'").replace("ʼ", "'")
            .replace("\u00a0", " ").replace("\u202f", " "))
    text = re.sub(r"[«»“”\"]", "", text)
    return re.sub(r"\s+", " ", text).strip().casefold()


def _sections(answer: str) -> dict[int, str]:
    """{numéro de section: contenu} d'après les titres « ### 1. … »."""
    out: dict[int, str] = {}
    matches = list(SECTION_RE.finditer(answer))
    for i, m in enumerate(matches):
        end = matches[i + 1].start() if i + 1 < len(matches) else len(answer)
        body = answer[m.end():end]
        body = body.split("\n", 1)[1] if "\n" in body else ""
        out[int(m.group(1))] = body
    return out


def _paragraphs(text: str) -> list[str]:
    return [p.strip() for p in re.split(r"\n\s*\n|\n(?=\s*[-*•]|\s*\d+[.)]\s)", text) if p.strip()]


def validate(answer: str, refs: dict[str, SourceRef]) -> ValidationResult:
    from app.ingest.law_parser import normalize_article_number

    result = ValidationResult()
    known_articles = {r.article_number for r in refs.values() if r.article_number}
    passages_norm = {k: normalize(r.text) for k, r in refs.items()}

    cited = markers_in(answer)
    for marker in dict.fromkeys(cited):
        if marker not in refs:
            result.issues.append(Issue("unknown_marker", marker, _sentence_with(answer, marker)))
    if not any(m in refs for m in cited):
        result.issues.append(Issue("no_citation", "aucun passage récupéré n'est cité"))

    for line in answer.splitlines():
        line_markers = [m for m in markers_in(line) if m in refs]
        for q in QUOTE_RE.finditer(line):
            quote = next(g for g in q.groups() if g)
            if len(quote.split()) < MIN_QUOTE_WORDS:
                continue
            pool = line_markers or list(refs)
            if not any(normalize(quote) in passages_norm[m] for m in pool):
                result.issues.append(Issue("quote_not_found", quote, _sentence_with(line, quote)))
        for m in ARTICLE_MENTION_RE.finditer(line):
            number = normalize_article_number(m.group(1), m.group(2))
            if number not in known_articles:
                result.issues.append(Issue("unknown_article", f"article {number}",
                                           _sentence_with(line, m.group(0))))

    for number, body in _sections(answer).items():
        if number not in CITED_SECTIONS:
            continue
        for para in _paragraphs(body):
            if len(para.split()) >= 6 and not MARKER_RE.search(para):
                result.issues.append(Issue("uncited_claim", f"section {number}", para))
    return result


def _split_sentences(text: str) -> list[str]:
    return re.split(r"(?<=[.!?;])\s+(?=[A-ZÀ-Ý«\"“\[\u0600-\u06FF])", text)


def _sentence_with(text: str, needle: str) -> str:
    for sentence in _split_sentences(text):
        if needle in sentence:
            return sentence.strip()
    return needle


def strip_invalid(answer: str, issues: list[Issue]) -> str:
    """Retire les phrases (ou paragraphes non sourcés) visées par les anomalies."""
    cleaned = answer
    for issue in issues:
        if issue.kind == "no_citation" or not issue.sentence:
            continue
        cleaned = cleaned.replace(issue.sentence, "")
    cleaned = re.sub(r"[ \t]+\n", "\n", cleaned)
    return re.sub(r"\n{3,}", "\n\n", cleaned).strip()
