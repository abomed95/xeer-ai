"""Marqueurs de citation du moteur Droit : [P1], [P2]…

Le modèle reçoit chaque passage récupéré sous un identifiant court (P1, P2…)
et doit citer ces identifiants. Après validation (source_validator), les
marqueurs sont remplacés par une référence lisible : « [Code du travail,
Article 12, p. 4] ». Le modèle ne fabrique donc jamais lui-même une référence.
"""
import re
from dataclasses import dataclass

MARKER_RE = re.compile(r"\[(P\d+(?:\s*[,;]\s*P\d+)*)\]")
_ID_RE = re.compile(r"P(\d+)")


@dataclass(frozen=True)
class SourceRef:
    marker: str              # « P1 »
    passage_id: str          # identifiant du Passage (« law:42 »)
    document_title: str
    article_label: str
    article_number: str | None
    page: int | None
    text: str
    legal_status: str
    chunk_index: int = 0
    chunk_count: int = 1
    amended_by: str = ""     # actes modificatifs enregistrés (phase 4)

    def readable(self) -> str:
        label = self.article_label
        if self.chunk_count > 1:
            label += f", partie {self.chunk_index + 1}/{self.chunk_count}"
        page = f", p. {self.page}" if self.page else ""
        return f"{self.document_title}, {label}{page}"


def markers_in(text: str) -> list[str]:
    """Identifiants cités, dans l'ordre (« P1 », « P3 »…), doublons compris."""
    out: list[str] = []
    for group in MARKER_RE.findall(text):
        out.extend(f"P{n}" for n in _ID_RE.findall(group))
    return out


def render(text: str, refs: dict[str, SourceRef]) -> str:
    """Remplace [P1, P2] par des références lisibles (marqueurs inconnus retirés)."""
    def repl(match: re.Match) -> str:
        ids = [f"P{n}" for n in _ID_RE.findall(match.group(1))]
        labels = [refs[i].readable() for i in dict.fromkeys(ids) if i in refs]
        return "[" + " ; ".join(labels) + "]" if labels else ""
    return MARKER_RE.sub(repl, text)


def escape_passage(text: str) -> str:
    """Un passage ne peut pas refermer lui-même son délimiteur ni imiter un marqueur."""
    text = re.sub(r"</?\s*passage[^>]*>", "", text, flags=re.I)
    return MARKER_RE.sub(lambda m: m.group(0).replace("[", "(").replace("]", ")"), text)


def _attr(value: str) -> str:
    return value.replace('"', "'").replace("<", "(").replace(">", ")")


def context_block(refs: list[SourceRef]) -> str:
    parts = []
    for r in refs:
        status = "" if r.legal_status in ("in_force",) else f' statut="{r.legal_status}"'
        page = f' page="{r.page}"' if r.page else ""
        by = f' modifie_par="{_attr(r.amended_by)}"' if r.amended_by else ""
        parts.append(
            f'<passage id="{r.marker}" document="{r.document_title}" '
            f'article="{r.article_label}"{page}{status}{by}>\n{escape_passage(r.text)}\n</passage>')
    return "\n\n".join(parts)
