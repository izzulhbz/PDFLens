"""Question answering and provider status. Both require a logged-in user.

POST /api/ask        {"document_id", "question", "provider"?, "prefer"?} -> 200 answer
GET  /api/providers  -> which LLM providers can be used right now

The optional "provider" and "prefer" are checked against allowlists (see
provider_choice.py).
"""

import logging
from typing import Any

from flask import Blueprint, Response, current_app, jsonify, request

from app.api.documents import answer_json
from app.api.provider_choice import read_provider_choice
from app.db import get_session
from app.embeddings.base import EmbeddingError
from app.errors import ApiError
from app.llm.base import LLMError
from app.llm.router import LLMRouter
from app.models import DocumentStatus
from app.rag.qa import answer_question
from app.security.access import owned_document
from app.security.rate_limit import limit_from_settings, limiter, user_or_ip
from app.security.sessions import current_user, login_required

logger = logging.getLogger(__name__)

bp = Blueprint("ask", __name__, url_prefix="/api")

MAX_QUESTION_LENGTH = 2000


@bp.post("/ask")
@limiter.limit(limit_from_settings("rate_limit_ask"), key_func=user_or_ip)
@login_required
def ask() -> Response:
    document_id, question, provider, prefer = _read_ask_request()
    document = owned_document(document_id)
    if document.status != DocumentStatus.READY:
        raise ApiError(409, "document_not_ready", f"This document is {document.status}.")

    settings = current_app.extensions["settings"]
    try:
        answer = answer_question(
            get_session(),
            user_id=current_user().id,
            document_id=document.id,
            question=question,
            embedder=current_app.extensions["embedder"],
            router=current_app.extensions["llm_router"],
            requested_provider=provider,
            prefer=prefer,
            top_k=settings.retrieval_top_k,
        )
    except EmbeddingError as exc:
        raise ApiError(503, "embedding_unavailable", exc.user_message) from None
    except LLMError as exc:
        logger.warning("ask.failed document_id=%s error=%r", document.id, str(exc))
        raise ApiError(
            503,
            "llm_unavailable",
            "The AI provider couldn't answer right now. Try again, or pick another provider.",
        ) from None

    return jsonify(answer_json(answer))


@bp.get("/providers")
@login_required
def providers() -> Response:
    router: LLMRouter = current_app.extensions["llm_router"]
    settings = current_app.extensions["settings"]
    anthropic_ok, anthropic_detail = router.anthropic.availability()
    if router.ollama_gpu is not None:
        gpu_ok, gpu_detail = router.ollama_gpu.availability()
    else:
        gpu_ok, gpu_detail = False, "Not configured (set OLLAMA_GPU_BASE_URL)"
    if router.gpt_oss is not None:
        gpt_oss_ok, gpt_oss_detail = router.gpt_oss.availability()
    else:
        gpt_oss_ok, gpt_oss_detail = False, "Not configured (set OLLAMA_GPU_BASE_URL)"
    ollama_ok, ollama_detail = router.ollama.availability()
    return jsonify(
        default=router.default,
        providers=[
            {
                "name": "anthropic",
                "model": settings.anthropic_model,
                "available": anthropic_ok,
                "detail": anthropic_detail,
            },
            {
                "name": "gpt_oss",
                "model": settings.gpt_oss_model if router.gpt_oss else None,
                "available": gpt_oss_ok,
                "detail": gpt_oss_detail,
            },
            {
                "name": "ollama_gpu",
                "model": settings.ollama_gpu_chat_model if router.ollama_gpu else None,
                "available": gpu_ok,
                "detail": gpu_detail,
            },
            {
                "name": "ollama",
                "model": settings.ollama_chat_model,
                "available": ollama_ok,
                "detail": ollama_detail,
            },
            {
                "name": "auto",
                "model": None,
                "available": anthropic_ok or gpu_ok or ollama_ok,
                "detail": _auto_detail(
                    [("Anthropic", anthropic_ok), ("Ollama GPU", gpu_ok), ("Ollama", ollama_ok)]
                ),
            },
        ],
    )


def _auto_detail(providers: list[tuple[str, bool]]) -> str:
    """The order auto mode will try, e.g. "Anthropic, then Ollama".

    gpt-oss isn't listed: auto mode only uses it when it's the user's
    default model, which the frontend knows and this endpoint doesn't.
    """
    usable = [name for name, ok in providers if ok]
    return ", then ".join(usable) if usable else "No provider available"


def _read_ask_request() -> tuple[int, str, str | None, str | None]:
    data: Any = request.get_json(silent=True)
    if not isinstance(data, dict):
        raise ApiError(400, "invalid_request", "Send a JSON object.")

    document_id = data.get("document_id")
    # bool is a subclass of int in Python, so rule it out explicitly.
    if not isinstance(document_id, int) or isinstance(document_id, bool) or document_id < 1:
        raise ApiError(400, "invalid_request", "document_id must be a positive integer.")

    question = data.get("question")
    if not isinstance(question, str) or not question.strip():
        raise ApiError(400, "invalid_request", "question is required.")
    question = question.strip()
    if len(question) > MAX_QUESTION_LENGTH:
        raise ApiError(
            400, "invalid_request", f"Keep questions under {MAX_QUESTION_LENGTH} characters."
        )

    provider, prefer = read_provider_choice(data)
    return document_id, question, provider, prefer
