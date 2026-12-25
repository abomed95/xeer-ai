"""Parcours commun d'une question, quel que soit le moteur.

Quota, conversation, appel au moteur, enregistrement : extrait tel quel de
l'ancienne route /api/chat/ask pour être partagé par /api/chat/ask (alias
historique) et /api/<moteur>/chat. Le moteur est toujours désigné
explicitement par l'appelant.
"""
import logging

from fastapi import HTTPException

from app import config
from app.engines.base import EngineUnavailableError, UnknownEngineError, UserContext
from app.engines.orchestrator import orchestrator
from app.schemas import AnswerBlock, AskRequest, AskResponse, SourceItem
from app.services import conversations, rag
from app.services.accounts import (
    effective_plan,
    log_question,
    questions_used_this_month,
    questions_used_today,
    quota_for,
    release_question,
    set_question_weight,
)

log = logging.getLogger("xeer.chat")


def resolve_engine(name: str):
    """Moteur demandé, ou erreur HTTP explicite (aucun repli sur un autre)."""
    try:
        return orchestrator.get(name)
    except UnknownEngineError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except EngineUnavailableError as exc:
        raise HTTPException(status_code=501, detail=str(exc))


def ask(user: dict, payload: AskRequest, engine_name: str) -> AskResponse:
    question = payload.question.strip()
    if not question:
        raise HTTPException(status_code=400, detail="Question vide.")

    # Le moteur est vérifié AVANT de réserver la question : demander un moteur
    # indisponible ne consomme pas de quota.
    engine = resolve_engine(engine_name)

    # La question est RÉSERVÉE avant d'être traitée, puis comptée : deux
    # requêtes simultanées ne peuvent plus passer ensemble sous le quota
    # (vérifier puis consommer laissait une fenêtre entre les deux).
    # Poids réservé : 1, ou 3 pour le mode comparatif (3 appels LLM).
    weight = max(1, getattr(engine, "llm_calls", 1))

    # Phase 6 : rôle et organisation lus en base (jamais fournis par le client).
    from app import permissions

    member = permissions.membership(user)
    if member is not None and not permissions.is_super_admin(user):
        if member.status != "active":
            raise HTTPException(status_code=403, detail="Organisation suspendue.")
        if not permissions.org_allows(member, "chat.ask"):
            raise HTTPException(status_code=403,
                                detail="Votre rôle (lecture seule) ne permet pas de poser "
                                       "de question.")
    include_org = bool(payload.include_org_documents)
    if include_org:
        if engine.name != "law":
            raise HTTPException(status_code=400,
                                detail="Les documents de l'organisation ne s'interrogent "
                                       "qu'avec le moteur Droit de Djibouti.")
        if member is None or not permissions.org_allows(member, "org.documents.search"):
            raise HTTPException(status_code=403,
                                detail="Documents de l'organisation non accessibles avec "
                                       "votre compte.")

    quota = quota_for(user)
    if (member is not None and member.status == "active"
            and effective_plan(user) != "organization"):
        # Compte entré par invitation (plan individuel gratuit, p. ex.) : c'est
        # l'organisation qui le couvre. Plafond = quota PARTAGÉ de l'organisation
        # (vérifié ci-dessous) ; aucun plafond individuel. Les comptes au plan
        # « organization » gardent leur quota individuel (custom_quota) inchangé.
        quota = None
    reservation = log_question(user["id"], question, weight)
    used = questions_used_this_month(user["id"])
    if member is not None and member.monthly_quota is not None:
        from app.orgs.service import org_questions_used_this_month

        org_used = org_questions_used_this_month(member.organization_id)
        if org_used > member.monthly_quota:
            release_question(reservation)
            raise HTTPException(
                status_code=402,
                detail=(f"Quota mensuel de votre organisation atteint "
                        f"({member.monthly_quota} questions). Contactez l'administrateur "
                        "de votre organisation."),
            )
    if quota is not None and used > quota:
        release_question(reservation)
        if weight > 1:
            raise HTTPException(
                status_code=402,
                detail=(
                    f"Le mode comparatif compte pour {weight} questions et votre quota "
                    f"({quota} questions/mois) ne le permet plus. "
                    "Passez à Xeer AI Premium (10 $/mois) pour un accès illimité."
                ),
            )
        raise HTTPException(
            status_code=402,
            detail=(
                f"Quota gratuit atteint ({quota} questions/mois). "
                "Passez à Xeer AI Premium (10 $/mois) pour un accès illimité."
            ),
        )
    if questions_used_today(user["id"]) > config.DAILY_QUESTION_CAP:
        release_question(reservation)
        raise HTTPException(
            status_code=429,
            detail=(
                f"Limite quotidienne atteinte ({config.DAILY_QUESTION_CAP} "
                "questions par jour). Réessayez demain."
            ),
        )

    try:
        # conversation existante (vérifiée) ou nouvelle
        conv_id = (payload.conversation_id or "").strip()
        if conv_id:
            conv = conversations.get_conversation(conv_id, user["id"])
            if conv is None:
                raise HTTPException(status_code=404, detail="Conversation introuvable.")
            # Changer de moteur = nouvelle conversation : un historique Xeer ne
            # doit jamais servir de contexte au moteur Droit, et inversement.
            if conv.get("engine", "xeer") != engine.name:
                raise HTTPException(
                    status_code=409,
                    detail="Cette conversation utilise un autre moteur. "
                           "Ouvrez une nouvelle conversation pour changer de moteur.",
                )
        else:
            conv_id = conversations.create_conversation(
                user["id"], title=question, engine=engine.name
            )

        history = conversations.history_for_llm(conv_id, config.MAX_HISTORY_MESSAGES)
        from app.services import llm_usage

        # Suivi des appels LLM (phase 16) : attribution seulement, aucun texte.
        with llm_usage.attribute(user["id"], member.organization_id if member else None):
            result = engine.answer(
                question, history,
                UserContext(user_id=user["id"], top_k=payload.top_k,
                            organization_id=member.organization_id if member else None,
                            include_org_documents=include_org,
                            workspace=member.workspace if member else "general",
                            workspace_filter=payload.workspace_filter),
            )
    except HTTPException:
        release_question(reservation)
        raise
    except Exception:  # noqa: BLE001 — RAG indisponible, OpenAI en erreur…
        # Une question sans réponse n'est pas décomptée. Le détail technique
        # (clé invalide, modèle introuvable…) va dans les journaux : le
        # renvoyer au client exposait la configuration du déploiement.
        release_question(reservation)
        log.exception("Question sans réponse",
                      extra={"user_id": user["id"], "engine": engine.name})
        raise HTTPException(
            status_code=503,
            detail="Le service de réponse est momentanément indisponible. "
                   "Réessayez dans un instant.",
        )

    if result.llm_calls is not None and result.llm_calls != weight:
        # Ex. comparaison sans synthèse (un moteur sans base) : 2 appels, pas 3.
        weight = max(1, result.llm_calls)
        set_question_weight(reservation, weight)
        used = questions_used_this_month(user["id"])

    sources = [source_item(p, result.engine if not result.blocks else None)
               for p in result.citations]
    blocks = None
    if result.blocks:
        blocks = [AnswerBlock(engine=b["engine"], title=b["title"], answer=b["text"],
                              sources=[source_item(p, b["engine"]) for p in b["citations"]])
                  for b in result.blocks]
        sources = [s for b in blocks for s in b.sources]

    conversations.add_message(conv_id, "user", question)
    message_id = conversations.add_message(
        conv_id, "assistant", result.text, sources=[s.model_dump() for s in sources]
    )

    from app.engines.comparison_engine import readable
    from app.services import audit

    # Journal : identifiants seulement, jamais le texte de la question.
    audit.record("consultation", user=user,
                 organization_id=member.organization_id if member else None,
                 org_from_user=False, target_type="conversation", target_id=conv_id,
                 details={"engine": engine.name, "message_id": message_id,
                          "include_org_documents": include_org})

    return AskResponse(
        conversation_id=conv_id,
        message_id=message_id,
        question=question,
        answer=readable(result.text) if blocks else result.text,
        sources=sources,
        questions_remaining=None if quota is None else max(0, quota - used),
        engine=engine.name,
        blocks=blocks,
        llm_calls=weight,
    )


def _engine_of(p) -> str:
    return "law" if p.collection in ("djibouti_law", "org_documents") else "xeer"


def source_item(p, engine: str | None = None) -> SourceItem:
    """Passage → source affichable. Le moteur se déduit de la collection d'origine."""
    from app.services import sources as source_viewer

    engine = engine or _engine_of(p)
    meta = p.metadata
    article_id = None
    if engine == "law" and str(p.id).startswith("law:"):
        article_id = int(str(p.id).split(":", 1)[1])
    page = str(meta.get("page", p.source_ref))
    return SourceItem(
        id=p.id,
        # Xeer : metadata['page'] == source_ref. Droit : source_ref est l'article.
        page=page,
        chunk_index=meta.get("chunk_index"),
        source_file=meta.get("source_file") if engine == "xeer" else None,
        distance=p.distance if p.distance is not None else 0.0,
        score=int(p.score),
        excerpt=rag.clean_excerpt(p.text),
        article=meta.get("article_label"),
        document=meta.get("document_title"),
        legal_status=meta.get("legal_status"),
        warnings=meta.get("warnings") or None,
        engine=engine,
        official_reference=meta.get("official_reference"),
        document_type=meta.get("document_type"),
        authority=meta.get("issuing_authority"),
        publication_date=meta.get("publication_date"),
        effective_from=meta.get("effective_from"),
        version_id=meta.get("version_id"),
        article_id=article_id,
        viewer=(False if p.collection == "org_documents"
                else source_viewer.can_view(engine, page, meta.get("file_format"))),
        organization_document_id=meta.get("organization_document_id"),
    )
