"""Schémas Pydantic de l'API."""
from typing import Literal

from pydantic import BaseModel, EmailStr, Field


# --- Auth ---
class RegisterRequest(BaseModel):
    email: EmailStr
    # Plafond : PBKDF2 hache tout le mot de passe, un envoi géant coûte du CPU.
    password: str = Field(min_length=8, max_length=128)
    full_name: str = Field(default="", max_length=80)


class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(max_length=128)


class UpdateProfileRequest(BaseModel):
    full_name: str = Field(min_length=1, max_length=80)


class ChangePasswordRequest(BaseModel):
    current_password: str = Field(max_length=128)
    new_password: str = Field(min_length=8, max_length=128)


class UserOut(BaseModel):
    id: int
    email: str
    full_name: str
    role: str
    plan: str
    plan_expires_at: str | None = None
    org_name: str | None = None
    quota: int | None = None          # None = illimité
    questions_used: int = 0
    questions_remaining: int | None = None


class AuthResponse(BaseModel):
    token: str
    user: UserOut


# --- Chat ---
class AskRequest(BaseModel):
    # Bornes : la question part vers l'embedding puis vers OpenAI, facturés à
    # la longueur. Sans limite, un seul message de plusieurs Mo suffit à nuire.
    question: str = Field(max_length=2000)
    top_k: int = Field(default=5, ge=1, le=10)
    conversation_id: str | None = Field(default=None, max_length=64)
    # Moteur visé, toujours explicite. Absent : « xeer », le contrat historique
    # de /api/chat/ask (PWA et APK Android). Une valeur inconnue est refusée
    # (422), jamais remplacée en silence par un autre moteur.
    engine: Literal["xeer", "law", "comparison"] | None = None
    # Phase 6 : moteur Droit seulement. L'organisation n'est JAMAIS fournie par
    # le client : c'est celle de l'appartenance du compte, lue côté serveur.
    include_org_documents: bool = False
    # Phase 9 : appliquer le filtre de domaines de l'espace de l'organisation
    # (moteur Droit). Sans organisation ou en espace « Généraliste » : sans effet.
    workspace_filter: bool = True


class SourceItem(BaseModel):
    id: str
    page: str
    chunk_index: int | None = None
    source_file: str | None = None
    distance: float
    score: int
    excerpt: str
    # Moteur Droit uniquement ; null pour Xeer. Champs AJOUTÉS : la PWA et
    # l'APK ignorent les clés qu'elles ne connaissent pas.
    article: str | None = None
    document: str | None = None
    legal_status: str | None = None
    warnings: list[str] | None = None
    # Phase 5 (champs AJOUTÉS, ignorés par les anciens clients) : moteur
    # d'origine, et pour le Droit : référence, autorité, dates CONNUES (jamais
    # déduites), version et article pour ouvrir la source à la bonne page.
    engine: str | None = None
    official_reference: str | None = None
    document_type: str | None = None
    authority: str | None = None
    publication_date: str | None = None
    effective_from: str | None = None
    version_id: int | None = None
    article_id: int | None = None
    viewer: bool = False
    # Extrait d'un document privé de l'organisation (phase 6)
    organization_document_id: int | None = None


class AnswerBlock(BaseModel):
    engine: str                        # xeer | law | comparison
    title: str
    answer: str
    sources: list[SourceItem] = []


class AskResponse(BaseModel):
    conversation_id: str
    message_id: int                    # id du message assistant (pour le feedback)
    question: str
    answer: str
    sources: list[SourceItem]
    questions_remaining: int | None = None
    engine: str = "xeer"
    # Mode comparatif : trois blocs (Xeer, Droit, comparatif). None sinon.
    blocks: list[AnswerBlock] | None = None
    # Poids de la question dans le quota (3 en mode comparatif).
    llm_calls: int = 1


class FeedbackRequest(BaseModel):
    rating: int                        # 1 = 👍, -1 = 👎


# --- Facturation ---
class CheckoutRequest(BaseModel):
    provider: str = Field(max_length=20)             # waafi | cacbank | card
    method: str = Field(default="", max_length=20)   # visa | mastercard | waafi | cacpay
    phone: str = Field(default="", max_length=20, pattern=r"^[0-9+ ()-]*$")  # requis pour waafi
    plan: str = Field(default="premium", max_length=20)


class ConfirmPaymentRequest(BaseModel):
    reference: str = Field(max_length=40)


class OrgLeadRequest(BaseModel):
    # Formulaire public : chaque champ est borné (stockage, spam).
    name: str = Field(min_length=1, max_length=120)
    email: EmailStr
    organization: str = Field(min_length=1, max_length=160)
    message: str = Field(default="", max_length=2000)


# --- Admin ---
class SetPlanRequest(BaseModel):
    plan: str = Field(max_length=20)   # free | premium | organization
    days: int = Field(default=30, ge=0, le=3650)
    custom_quota: int | None = Field(default=None, ge=1, le=1_000_000)
    org_name: str | None = Field(default=None, max_length=160)


class LeadStatusRequest(BaseModel):
    status: str = Field(max_length=20)                        # new | contacted | closed
