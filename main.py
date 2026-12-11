import os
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
from app.auth.password_reset import password_router


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Sync endpoints and dependencies run in anyio's threadpool (40 threads by default). Uploads
    # use their own worker instead, so they never hold one of these threads.
    if os.getenv("THREADPOOL_TOKENS"):
        anyio.to_thread.current_default_thread_limiter().total_tokens = int(os.environ["THREADPOOL_TOKENS"])
    # Opens database connections in the background; the app accepts requests immediately.
    start_pool_warmup()
    yield
    # Gracefully drain the background analysis thread pool on shutdown
    _analysis_pool.shutdown(wait=True, cancel_futures=False)
    close_pool()


app = FastAPI(lifespan=lifespan)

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





