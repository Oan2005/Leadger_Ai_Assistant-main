import uuid
import logging
from concurrent.futures import ThreadPoolExecutor

from .route_services import HTTPException
from .route_services import get_current_user
from .route_services import APIRouter, Depends
from ..RAG.vector_database.llm_response.LLM import LLM_response
from ..RAG.vector_database.query import pinecone_query
from ..analysis.conversation_analysis import analysis_process
from ..database.crud.company_crud import get_namespace_by_company_id
from ..database.crud.conversation_crud import create_conversation
from ..database.crud.conversation_document_crud import create_documents_from_pinecone
from ..database.crud.users_crud import get_user_by_id
from .route_services import time
from .route_services import json

logger = logging.getLogger(__name__)

# Single shared thread pool — avoids spawning a thread per request while
# keeping analysis off the hot path.
_analysis_pool = ThreadPoolExecutor(max_workers=4, thread_name_prefix="analysis")

_NO_DOCS_ANSWER = (
    "I couldn't find relevant information in the available company HR documents "
    "to answer your question. Please contact the HR department directly for further assistance."
)
_NO_DOCS_CONFIDENCE = 0.0

employee_router = APIRouter(tags=["chat"])


@employee_router.post("/employee/question")
async def employee_chat(
    question: str,
    session_id: str | None = None,
    current_user=Depends(get_current_user)
):
    session_id = session_id or str(uuid.uuid4())

    # --- 1. Resolve user & company info ---
    requested_info = get_user_by_id(current_user.id)
    if not requested_info:
        raise HTTPException(status_code=404, detail="User not found")

    company_id = requested_info["company_id"]
    user_id = requested_info["user_id"]

    namespace_result = get_namespace_by_company_id(company_id)
    if not namespace_result.get("success"):
        raise HTTPException(status_code=404, detail="Company not found")

    company_namespace = str(namespace_result["namespace"]).lower()

    # --- 2. Retrieve relevant documents ---
    pinecone_documents = pinecone_query(
        employee_question=question,
        top_k=5,
        employee_namespace=company_namespace,
    )

    # --- 3. Handle no-document case without calling the LLM ---
    if not pinecone_documents:
        insert_request = create_conversation(
            company_id=company_id,
            session_id=session_id,
            user_id=user_id,
            question=question,
            answer=_NO_DOCS_ANSWER,
            response_time_ms=0.0,
            confidence=_NO_DOCS_CONFIDENCE,
            prompt_tokens=0,
            completion_tokens=0,
            cached=False,
        )
        if insert_request is False or not insert_request.get("success"):
            logger.error("Failed to persist no-docs conversation")
        elif insert_request.get("conversation_id"):
            _analysis_pool.submit(
                analysis_process,
                insert_request["conversation_id"],
                question,
                _NO_DOCS_ANSWER,
                _NO_DOCS_CONFIDENCE,
            )

        return {
            "answer": _NO_DOCS_ANSWER,
            "confidence": _NO_DOCS_CONFIDENCE,
            "session_id": session_id,
        }

    # --- 4. Generate LLM answer ---
    start_time = time.perf_counter()
    chat_response = LLM_response(
        employee_question=question,
        docs=pinecone_documents,
    )
    response_time_ms = round((time.perf_counter() - start_time) * 1000, 3)

    llm_response = json.loads(chat_response["response"])
    answer = llm_response["answer"]
    confidence = llm_response["confidence"]

    # --- 5. Persist conversation (blocking — needed for the conversation_id) ---
    insert_request = create_conversation(
        company_id=company_id,
        session_id=session_id,
        user_id=user_id,
        question=question,
        answer=answer,
        response_time_ms=response_time_ms,
        confidence=confidence,
        prompt_tokens=chat_response["usage"].prompt_tokens,
        completion_tokens=chat_response["usage"].completion_tokens,
        cached=False,
    )
    if insert_request is False or not insert_request.get("success"):
        raise HTTPException(status_code=400, detail="Failed to create conversation")

    conversation_id = insert_request["conversation_id"]

    # --- 6. Fire-and-forget: save retrieved docs + run analysis ---
    def _post_chat(conv_id: str, docs: list, q: str, ans: str, conf: float) -> None:
        try:
            create_documents_from_pinecone(conversation_id=conv_id, pinecone_documents=docs)
        except Exception:
            logger.exception("Failed to save conversation documents for %s", conv_id)
        try:
            analysis_process(conv_id, question=q, answer=ans, confidence=conf)
        except Exception:
            logger.exception("Analysis failed for conversation %s", conv_id)

    _analysis_pool.submit(_post_chat, conversation_id, pinecone_documents, question, answer, confidence)

    return {
        "answer": answer,
        "confidence": confidence,
        "session_id": session_id,
    }





