"""Découpage structurel d'un texte juridique français : une unité = un article.

Fonctions pures (aucune E/S) : testables sans PDF, sans base, sans modèle.

Entrée : les pages du document (numéro, texte). Sortie : les articles, avec
leur fil d'Ariane (Livre > Titre > Chapitre > Section), leurs pages, et un
rapport qui signale ce qui ressemble à une erreur d'OCR ou de découpage
(numéros manquants ou en double, pages sans texte). Le parseur ne déduit
JAMAIS un statut juridique : une mention « abrogé » est seulement signalée.
"""
import math
import re
from collections import Counter
from dataclasses import dataclass, field

# --- Motifs ------------------------------------------------------------------

_NUM = r"(?:premier|première|1er|1re|\d+(?:\s*[-–.]\s*\d+)*)"
_SUFFIX = r"(?:\s*(?P<suf>bis|ter|quater|quinquies|sexies)\b)?"
# « Article 1er : », « ARTICLE 12. - », « Art. 12 », « Article 3 » seul sur sa ligne.
# Un séparateur (ou la fin de ligne) est exigé après le numéro : « Article 12 de
# la loi… » en début de ligne est une RÉFÉRENCE coupée, pas un nouvel article.
ARTICLE_RE = re.compile(
    rf"^\s*(?P<kw>article|art\.)\s*(?P<num>{_NUM}){_SUFFIX}\s*(?:[.:\-–—]+\s*|$)(?P<rest>.*)$",
    re.IGNORECASE,
)
_ROMAN = r"[IVXLCDM]+"
_HEADING_NUM = rf"(?:{_ROMAN}|premier|première|préliminaire|preliminaire|unique|\d+)"
HEADING_RES = [
    ("book", re.compile(rf"^\s*livre\s+(?P<num>{_HEADING_NUM})\b\s*[.:\-–—]?\s*(?P<rest>.*)$", re.I)),
    ("title_heading", re.compile(rf"^\s*titre\s+(?P<num>{_HEADING_NUM})\b\s*[.:\-–—]?\s*(?P<rest>.*)$", re.I)),
    ("chapter", re.compile(rf"^\s*chapitre\s+(?P<num>{_HEADING_NUM})\b\s*[.:\-–—]?\s*(?P<rest>.*)$", re.I)),
    ("section", re.compile(rf"^\s*section\s+(?P<num>{_HEADING_NUM})\b\s*[.:\-–—]?\s*(?P<rest>.*)$", re.I)),
]
_LEVELS = ["book", "title_heading", "chapter", "section"]
_LEVEL_WORD = {"book": "Livre", "title_heading": "Titre", "chapter": "Chapitre", "section": "Section"}
PREAMBLE_RE = re.compile(r"^\s*pr[ée]ambule\s*$", re.I)
AMENDMENT_RE = re.compile(
    r"\((?:[^()]*?\b(?:modifi[ée]e?s?|abrog[ée]e?s?|compl[ée]t[ée]e?s?|remplac[ée]e?s?|"
    r"ins[ée]r[ée]e?s?|cr[ée][ée]e?s?)\b[^()]*)\)", re.I)
PAGE_NUMBER_RE = re.compile(r"^\s*[-–—]?\s*(?:page\s*)?\d{1,4}\s*(?:/\s*\d{1,4})?\s*[-–—]?\s*$", re.I)
_ALINEA_START_RE = re.compile(r"^\s*(?:\d+\s*[°º.)]|[a-z]\)|[-–—•]\s)", re.I)
MAX_HEADING_WORDS = 15


@dataclass
class Article:
    position: int
    article_number: str | None
    article_label: str
    text: str
    page_number: int | None
    page_end: int | None
    book: str | None = None
    title_heading: str | None = None
    chapter: str | None = None
    section: str | None = None
    amendment_references: list[str] = field(default_factory=list)
    chunk_index: int = 0
    chunk_count: int = 1

    def breadcrumb(self, document_title: str) -> str:
        parts = [document_title, self.book, self.title_heading, self.chapter, self.section]
        label = self.article_label
        if self.chunk_count > 1:
            label = f"{label} (partie {self.chunk_index + 1}/{self.chunk_count})"
        parts.append(label)
        return " > ".join(p for p in parts if p)

    def indexed_text(self, document_title: str) -> str:
        # Le fil d'Ariane est DANS le texte indexé : « article 12 du Code du
        # travail, chapitre des congés » doit retrouver ce passage.
        return f"{self.breadcrumb(document_title)}\n{self.text}"


@dataclass
class ParseResult:
    articles: list[Article]
    report: dict


# --- Utilitaires ---------------------------------------------------------------

def normalize_article_number(raw: str, suffix: str | None = None) -> str:
    num = raw.strip().lower()
    if num in ("premier", "première", "1er", "1re"):
        num = "1"
    num = re.sub(r"\s*([-–.])\s*", lambda m: "-" if m.group(1) in "-–" else ".", num)
    if suffix:
        num = f"{num} {suffix.lower()}"
    return num


def estimate_tokens(text: str) -> int:
    """Estimation grossière : un token par mot et par signe de ponctuation.

    Les tokenizers de bge-m3 ou Qwen découpent souvent davantage les mots
    longs : la limite de 1 500 reste loin des 8 192 tokens de bge-m3.
    """
    return len(re.findall(r"\w+|[^\w\s]", text))


def _norm_line(line: str) -> str:
    return re.sub(r"\d+", "#", re.sub(r"\s+", " ", line.strip().lower()))


def repeated_lines(pages: list[tuple[int, str]]) -> set[str]:
    """Lignes répétées sur beaucoup de pages : en-têtes et pieds de page."""
    if len(pages) < 3:
        return set()
    counts: Counter[str] = Counter()
    for _, text in pages:
        counts.update({_norm_line(l) for l in text.splitlines() if l.strip()})
    threshold = max(3, math.ceil(0.3 * len(pages)))
    return {line for line, n in counts.items() if n >= threshold and len(line) < 120}


def join_lines(lines: list[str]) -> str:
    """Recolle les lignes coupées par la mise en page, garde les alinéas.

    Un alinéa commence quand la ligne précédente finit par . : ; et que la
    suivante commence par une majuscule ou une puce (1°, a), -).
    """
    paragraphs: list[str] = []
    current = ""
    for raw in lines:
        line = raw.strip()
        if not line:
            if current:
                paragraphs.append(current)
                current = ""
            continue
        if not current:
            current = line
            continue
        new_paragraph = (current.endswith((".", ":", ";"))
                         and (line[:1].isupper() or _ALINEA_START_RE.match(line)))
        if new_paragraph or _ALINEA_START_RE.match(line):
            paragraphs.append(current)
            current = line
        elif current.endswith("-") and line[:1].islower():
            current = current[:-1] + line          # césure « tra-\nvail »
        else:
            current = f"{current} {line}"
    if current:
        paragraphs.append(current)
    return "\n".join(paragraphs)


def split_long(text: str, max_tokens: int) -> list[str]:
    """Découpe un article trop long en groupes d'alinéas (≤ max_tokens chacun)."""
    if estimate_tokens(text) <= max_tokens:
        return [text]
    chunks: list[str] = []
    current: list[str] = []
    for paragraph in text.split("\n"):
        candidate = "\n".join(current + [paragraph])
        if current and estimate_tokens(candidate) > max_tokens:
            chunks.append("\n".join(current))
            current = [paragraph]
        else:
            current.append(paragraph)
    if current:
        chunks.append("\n".join(current))
    # Un alinéa seul plus long que la limite : coupé aux phrases.
    out: list[str] = []
    for chunk in chunks:
        if estimate_tokens(chunk) <= max_tokens:
            out.append(chunk)
            continue
        sentences = re.split(r"(?<=[.;:])\s+", chunk)
        buf = ""
        for s in sentences:
            if buf and estimate_tokens(f"{buf} {s}") > max_tokens:
                out.append(buf)
                buf = s
            else:
                buf = f"{buf} {s}".strip()
        if buf:
            out.append(buf)
    return out


def _heading(line: str) -> tuple[str, str] | None:
    if len(line.split()) > MAX_HEADING_WORDS:
        return None
    for level, regex in HEADING_RES:
        m = regex.match(line)
        if m:
            num = m.group("num")
            label = f"{_LEVEL_WORD[level]} {num.upper() if re.fullmatch(_ROMAN, num, re.I) else num}"
            rest = m.group("rest").strip(" .:-–—")
            return level, f"{label} — {rest}" if rest else label
    return None


# --- Parseur -------------------------------------------------------------------

def parse(pages: list[tuple[int, str]], *, max_tokens: int = 1500) -> ParseResult:
    noise = repeated_lines(pages)
    empty_pages = [n for n, t in pages if len(t.strip()) < 20]

    # (numéro de page, ligne) sans en-têtes, pieds de page ni numéros de page.
    lines: list[tuple[int, str]] = []
    for number, text in pages:
        for line in text.splitlines():
            if not line.strip() or PAGE_NUMBER_RE.match(line) or _norm_line(line) in noise:
                if not line.strip():
                    lines.append((number, ""))
                continue
            lines.append((number, line))

    context: dict[str, str | None] = dict.fromkeys(_LEVELS)
    raw_articles: list[dict] = []
    current: dict | None = None
    preamble: dict = {"label": "Préambule", "lines": [], "page": None, "page_end": None,
                      "explicit": False}

    i = 0
    while i < len(lines):
        page, line = lines[i]
        heading = _heading(line) if line else None
        article = ARTICLE_RE.match(line) if line else None
        if heading:
            level, label = heading
            # Intitulé sur la ligne suivante (« TITRE II » puis « DES CONGÉS »).
            if "—" not in label and i + 1 < len(lines):
                nxt = lines[i + 1][1].strip()
                if (nxt and len(nxt.split()) <= MAX_HEADING_WORDS
                        and not ARTICLE_RE.match(nxt) and not _heading(nxt)):
                    label = f"{label} — {nxt}"
                    i += 1
            context[level] = label
            for lower in _LEVELS[_LEVELS.index(level) + 1:]:
                context[lower] = None
            if current is not None:
                raw_articles.append(current)
                current = None
        elif article:
            if current is not None:
                raw_articles.append(current)
            num = normalize_article_number(article.group("num"), article.group("suf"))
            suffix = f" {article.group('suf').lower()}" if article.group("suf") else ""
            raw_num = article.group("num").strip()
            label = f"Article {raw_num}{suffix}"
            current = {"number": num, "label": label, "lines": [],
                       "page": page, "page_end": page, **context}
            rest = article.group("rest").strip()
            if rest:
                current["lines"].append(rest)
        elif current is not None:
            current["lines"].append(line)
            if line:
                current["page_end"] = page
        elif line:
            if PREAMBLE_RE.match(line):
                preamble["explicit"] = True
            else:
                preamble["lines"].append(line)
                preamble["page"] = preamble["page"] or page
                preamble["page_end"] = page
        i += 1
    if current is not None:
        raw_articles.append(current)

    articles: list[Article] = []
    position = 0
    leading_text = join_lines(preamble["lines"]) if preamble["lines"] else ""
    # Quelques mots avant le premier article sans « PRÉAMBULE » : titre du
    # document, en-tête du Journal officiel… Pas indexé, mais signalé.
    ignored_leading = bool(leading_text) and not preamble["explicit"] and len(leading_text.split()) < 30
    if leading_text and not ignored_leading:
        text = leading_text
        label = "Préambule" if preamble["explicit"] else "Texte précédant le premier article"
        for idx, chunk in enumerate(split := split_long(text, max_tokens)):
            articles.append(Article(position=position, article_number=None, article_label=label,
                                    text=chunk, page_number=preamble["page"],
                                    page_end=preamble["page_end"], chunk_index=idx,
                                    chunk_count=len(split),
                                    amendment_references=AMENDMENT_RE.findall(chunk)))
            position += 1

    empty_articles = []
    for raw in raw_articles:
        text = join_lines(raw["lines"])
        if not text.strip():
            empty_articles.append(raw["label"])
            continue
        split = split_long(text, max_tokens)
        for idx, chunk in enumerate(split):
            articles.append(Article(
                position=position, article_number=raw["number"], article_label=raw["label"],
                text=chunk, page_number=raw["page"], page_end=raw["page_end"],
                book=raw["book"], title_heading=raw["title_heading"], chapter=raw["chapter"],
                section=raw["section"], chunk_index=idx, chunk_count=len(split),
                amendment_references=AMENDMENT_RE.findall(chunk)))
            position += 1

    report = build_report(raw_articles, articles, empty_pages, empty_articles)
    report["ignored_leading_text"] = leading_text if ignored_leading else None
    return ParseResult(articles=articles, report=report)


def build_report(raw_articles: list[dict], articles: list[Article],
                 empty_pages: list[int], empty_articles: list[str]) -> dict:
    numbers = [r["number"] for r in raw_articles]
    duplicates = sorted({n for n, c in Counter(numbers).items() if c > 1}, key=_sort_key)
    plain = sorted({int(n) for n in numbers if n.isdigit()})
    missing: list[int] = []
    if plain:
        seen = set(plain)
        missing = [n for n in range(1, plain[-1] + 1) if n not in seen]
    amended = sorted({a.article_label for a in articles if a.amendment_references},
                     key=lambda s: _sort_key(s.split(" ", 1)[-1]))
    mentions_repeal = sorted({a.article_label for a in articles
                              if any(re.search(r"abrog", ref, re.I) for ref in a.amendment_references)},
                             key=lambda s: _sort_key(s.split(" ", 1)[-1]))
    split_articles = sorted({a.article_label for a in articles if a.chunk_count > 1},
                            key=lambda s: _sort_key(s.split(" ", 1)[-1]))
    return {
        "articles_detected": len(raw_articles),
        "units_indexed": len(articles),
        "first_article": numbers[0] if numbers else None,
        "last_article": numbers[-1] if numbers else None,
        "missing_numbers": missing,
        "duplicate_numbers": duplicates,
        "empty_articles": empty_articles,
        "pages_without_text": empty_pages,
        "split_articles": split_articles,
        "articles_with_amendment_mentions": amended,
        "articles_mentioning_repeal": mentions_repeal,
        "has_preamble": any(a.article_number is None for a in articles),
    }


def _sort_key(num: str):
    m = re.match(r"(\d+)", num)
    return (int(m.group(1)) if m else 10**9, num)
