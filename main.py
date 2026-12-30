import logging
import os
import threading
import time
from contextlib import asynccontextmanager

import anyio.to_thread
from fastapi import FastAPI

from app.auth.Auth_endpoint import auth_router
from app.database.db_connection import close_pool, start_pool_warmup
from app.routes.employee_assistant_route import employee_router, _analysis_pool
from app.routes.namespace_state_route import namespace_route
from app.routes.users_route import users_route
from app.routes.company_route import company_route
from app.routes.Admin_document_operations import admin_router
from app.routes.analysis_metrics_route import analysis_chat_route
from app.routes.invitations_route import invitations_route
from app.routes.hr_requests_route import hr_requests_route
from app.routes.plan_route import plan_route
from app.routes.policy_gaps_route import policy_gaps_route
from app.routes.exports_route import exports_route
from app.routes.notifications_route import notifications_route
from app.routes.document_review_route import document_review_route
from app.routes.approved_answers_route import approved_answers_route
from app.routes.departments_route import departments_route
from app.routes.audit_route import audit_route
from app.auth.sso import sso_router
from app.chat_apps import slack
from app.routes.slack_route import slack_route
from app.audit import RequestContextMiddleware
from app.notifications import runner as scheduled_emails
from app.auth.password_reset import password_router
from app.RAG.embedding.embedding_model import encoder_model


def _warm_up_encoder() -> None:
    # The first encode() in a process takes ~8 s (measured in the Docker image) vs <1.5 s after;
    # pay it at startup instead of on the first employee's question after a deploy or restart.
    started = time.perf_counter()
    try:
        encoder_model.encode("warm up")
        logging.getLogger(__name__).info("Embedding model warmed up in %.1f s", time.perf_counter() - started)
    except Exception:  # noqa: BLE001 -- best effort: a real question still works, just slower
        logging.getLogger(__name__).warning("Embedding warm-up failed", exc_info=True)


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Sync endpoints and dependencies run in anyio's threadpool (40 threads by default). Uploads
    # use their own worker instead, so they never hold one of these threads.
    if os.getenv("THREADPOOL_TOKENS"):
        anyio.to_thread.current_default_thread_limiter().total_tokens = int(os.environ["THREADPOOL_TOKENS"])
    # Opens database connections in the background; the app accepts requests immediately.
    start_pool_warmup()
    # In the background, so the app accepts requests immediately (like the pool warm-up).
    threading.Thread(target=_warm_up_encoder, name="encoder-warm-up", daemon=True).start()
    # Weekly HR reports and document review reminders, checked every few minutes in a background thread.
    scheduled_emails.start()
    yield
    scheduled_emails.stop()
    # Before the analysis pool: an answer being prepared for Slack still saves its question there.
    slack.stop()
    # Gracefully drain the background analysis thread pool on shutdown
    _analysis_pool.shutdown(wait=True, cancel_futures=False)
    close_pool()


# Swagger UI / OpenAPI schema: on for local development, off in production (serve.py sets
# API_DOCS=false) so the full API map isn't published.
_docs = os.getenv("API_DOCS", "true").lower() != "false"
app = FastAPI(
    lifespan=lifespan,
    docs_url="/docs" if _docs else None,
    redoc_url="/redoc" if _docs else None,
    openapi_url="/openapi.json" if _docs else None,
)

# The client's IP address and browser, for the audit log (app/audit.py).
app.add_middleware(RequestContextMiddleware)

app.include_router(analysis_chat_route)
# auth endpoints



#Endpoint belong to the Admin to Alter Documents from uploading till deleting
app.include_router(admin_router) #DONE

#Endpoint belong to all companies that support login,signup etc..
app.include_router(auth_router) # DONE

#Endpoint enables Admins,Employee to change data such as (Name,Role,Phone) weather it belong to admin or employee him self
app.include_router(users_route) #DONE

#Endpoint for every company to access their AI assistant
app.include_router(employee_router) # DONE

#Endpoint belong to companies to access their company namspace,change company name,delete the company
app.include_router(company_route)

app.include_router(namespace_route)

#Endpoint for admins to list their company's invitations and revoke pending ones
app.include_router(invitations_route)

#Employees send questions to HR; HR and admins reply (HR escalation)
app.include_router(hr_requests_route)

# Forgot / reset password (emailed link)
app.include_router(password_router)

# The company's plan and its usage (admin "Plan & usage" page)
app.include_router(plan_route)

# Missing-policy suggestions and CSV exports (Pro and Max plans)
app.include_router(policy_gaps_route)
app.include_router(exports_route)

# Weekly HR report emails and document review reminders (Pro and Max plans)
app.include_router(notifications_route)
app.include_router(document_review_route)
# HR's approved answers, reused by the assistant (Pro and Max plans)
app.include_router(approved_answers_route)
# Departments and documents only some of them can see (Max plan)
app.include_router(departments_route)
# Sign in with Google or Microsoft, and the company's sign-in settings (Max plan)
app.include_router(sso_router)
# Who did what in the workspace (Max plan)
app.include_router(audit_route)
# Asking from Slack: connecting a workspace (Max plan) and the messages Slack sends
app.include_router(slack_route)




# backend status
@app.get("/")
async def health():  # no I/O: answered on the event loop, so it never waits for a free thread
    """
    Basic health check endpoint.

    Returns:
        dict: `{"status": "healthy"}` on success, or
        `{"message": <error string>}` if an exception occurs.
    """
    try:
        return {
            "status": "healthy"
        }
    except Exception as e:
        return {"message": str(e)}





