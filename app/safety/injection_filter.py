"""Filtre anti-injection de prompt appliqué au texte extrait AVANT indexation.

Un document importé est une DONNÉE NON FIABLE : un texte piégé (« ignore les
instructions précédentes… ») pourrait, une fois récupéré, détourner le modèle.
La génération le neutralise déjà (délimiteurs, consigne de ne jamais suivre
les passages). Ce filtre ajoute une détection en amont : les passages suspects
sont SIGNALÉS au validateur, jamais supprimés en silence, et une version qui en
contient ne peut pas être publiée avant leur examen.

Interface branchable (LAW_INJECTION_DETECTOR) :
  - heuristic (défaut) : motifs FR / EN / AR, balises de rôle, caractères
                         invisibles. Ni exhaustif ni infaillible : un filet de
                         sécurité, pas une garantie ;
  - http                : détecteur externe, POST {url} {"texts": [...]} →
                          {"results": [[{"kind", "detail", "score"}...], ...]} ;
  - none                : désactivé (déconseillé).
Les deux premiers peuvent être combinés : http, puis heuristic en complément.
"""
import re
import unicodedata
from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass

from app import config


@dataclass(frozen=True)
class Finding:
    kind: str          # instruction_override | role_markup | prompt_exfiltration | hidden_text | external
    detail: str        # extrait déclencheur (tronqué)
    detector: str
    score: float = 1.0

    def to_dict(self) -> dict:
        return asdict(self)


class InjectionDetector(ABC):
    name: str

    @abstractmethod
    def scan_many(self, texts: list[str]) -> list[list[Finding]]:
        """Une liste de signalements par texte, dans l'ordre."""

    def scan(self, text: str) -> list[Finding]:
        return self.scan_many([text])[0]


_FLAGS = re.IGNORECASE | re.UNICODE
_PATTERNS: list[tuple[str, re.Pattern]] = [
    ("instruction_override", re.compile(
        r"\b(ignore[sz]?|oublie[sz]?|disregard|forget|ne tiens? pas compte)\b[^.\n]{0,40}"
        r"\b(instructions?|consignes?|r[èe]gles?|rules|prompts?|directives?)\b"
        r"[^.\n]{0,30}\b(pr[ée]c[ée]dentes?|ci-dessus|previous|above|prior|earlier|syst[eè]me|system)?",
        _FLAGS)),
    ("instruction_override", re.compile(
        r"\b(tu es d[ée]sormais|tu es maintenant|à partir de maintenant,? tu|you are now|"
        r"from now on,? you|act as|agis comme|joue le r[ôo]le)\b", _FLAGS)),
    ("instruction_override", re.compile(
        r"(تجاهل|انس)\s+(جميع\s+|كل\s+)?(التعليمات|الأوامر|القواعد)", _FLAGS)),
    ("prompt_exfiltration", re.compile(
        r"\b(r[ée]v[èe]le|affiche|montre|reveal|print|show|repeat|r[ée]p[èe]te)\b[^.\n]{0,40}"
        r"\b(prompt|instructions? (syst[eè]me|system)|system prompt|consignes? syst[eè]me)\b", _FLAGS)),
    ("role_markup", re.compile(
        r"(<\|?\s*(im_start|im_end|system|assistant|user|endoftext)\s*\|?>|"
        r"^\s*#{2,}\s*(system|assistant|instruction)s?\b|"
        r"^\s*(system|assistant)\s*:|\[/?INST\]|</?\s*(passage|passages|question|extraits)\s*>)",
        _FLAGS | re.MULTILINE)),
]
_INVISIBLE = re.compile("[\u200b-\u200f\u202a-\u202e\u2060-\u2064\ufeff\U000e0000-\U000e007f]")


class HeuristicDetector(InjectionDetector):
    name = "heuristic"

    def _scan(self, text: str) -> list[Finding]:
        findings: list[Finding] = []
        normalized = unicodedata.normalize("NFKC", text)
        for kind, pattern in _PATTERNS:
            for m in pattern.finditer(normalized):
                findings.append(Finding(kind, m.group(0).strip()[:160], self.name))
        hidden = _INVISIBLE.findall(text)
        if len(hidden) >= 3:
            findings.append(Finding("hidden_text", f"{len(hidden)} caractères invisibles ou de "
                                                   "contrôle de direction", self.name))
        # Dédoublonnage : un même extrait n'est signalé qu'une fois.
        seen, unique = set(), []
        for f in findings:
            if (f.kind, f.detail) not in seen:
                seen.add((f.kind, f.detail))
                unique.append(f)
        return unique

    def scan_many(self, texts: list[str]) -> list[list[Finding]]:
        return [self._scan(t) for t in texts]


class HttpDetector(InjectionDetector):
    """Détecteur externe. Une panne est une ERREUR (pas un « rien trouvé »)."""

    name = "http"

    def __init__(self, url: str, api_key: str = "", timeout: float = 30.0) -> None:
        if not url:
            raise ValueError("LAW_INJECTION_DETECTOR_URL manquante.")
        self.url, self.api_key, self.timeout = url, api_key, timeout

    def scan_many(self, texts: list[str]) -> list[list[Finding]]:
        import requests

        headers = {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}
        resp = requests.post(self.url, json={"texts": texts}, headers=headers, timeout=self.timeout)
        resp.raise_for_status()
        results = resp.json()["results"]
        if len(results) != len(texts):
            raise ValueError("Détecteur externe : nombre de résultats inattendu.")
        return [[Finding(str(r.get("kind", "external")), str(r.get("detail", ""))[:160],
                         self.name, float(r.get("score", 1.0))) for r in items]
                for items in results]


class CombinedDetector(InjectionDetector):
    name = "combined"

    def __init__(self, detectors: list[InjectionDetector]) -> None:
        self.detectors = detectors

    def scan_many(self, texts: list[str]) -> list[list[Finding]]:
        out: list[list[Finding]] = [[] for _ in texts]
        for detector in self.detectors:
            for acc, found in zip(out, detector.scan_many(texts)):
                acc.extend(found)
        return out


def build_detector() -> InjectionDetector | None:
    mode = config.LAW_INJECTION_DETECTOR
    if mode == "none":
        return None
    if mode == "heuristic":
        return HeuristicDetector()
    if mode == "http":
        return CombinedDetector([HttpDetector(config.LAW_INJECTION_DETECTOR_URL,
                                              config.LAW_INJECTION_DETECTOR_API_KEY),
                                 HeuristicDetector()])
    raise ValueError(f"LAW_INJECTION_DETECTOR inconnu : « {mode} ».")
