import logging
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from secrets import compare_digest, token_urlsafe
from threading import RLock

from fastapi import BackgroundTasks, FastAPI, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
#from openai import APIError
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from app.answer_cache import cache_answer, cache_summary, get_cached_answer, get_cached_summary
from app.auth import (
    COOKIE_SECURE,
    CSRF_COOKIE,
    SESSION_COOKIE,
    SESSION_TTL_SECONDS,
    csrf_token_for_session,
    hash_password,
    hash_session_token,
    is_valid_email,
    is_valid_registration_password,
    login_rate_limiter,
    new_session_token,
    normalize_email,
    password_hash_needs_rehash,
    verify_password,
)
from app.database import (
    close_database,
    create_session,
    create_user,
    delete_document,
    delete_session,
    get_document,
    get_document_content,
    get_issue_report,
    get_session_user,
    get_user_by_email,
    initialize_database,
    list_documents as query_documents,
    list_user_ids,
    save_document,
    save_issue_report,
    set_document_status,
    update_user_password_hash,
)
from app.gmail import authorization_url, gmail_connected, send_approved_email, store_authorization_code
from app.rag import (
    APIError,
    CHUNKING_VERSION,
    answer_question,
    clear_index,
    compare_documents,
    highlight_source_pdf,
    index_pdf,
    indexed_document_ids,
    migrate_shared_index,
    outdated_chunk_document_ids,
    review_document_issues,
    summarize_document,
)
from app.schemas import AuthCredentials, ChatRequest, ChatResponse, CompareRequest, EmailSendRequest, IssueReviewRequest

logger = logging.getLogger(__name__)
PROJECT_ROOT = Path(__file__).resolve().parent.parent
STATIC_DIR = PROJECT_ROOT / "static"
MAX_MB = 20
INDEX_LOCK = RLock()


def _activate_document(user_id: str, document_id: str) -> dict:
    document = get_document_content(document_id, user_id)
    if not document:
        raise HTTPException(404, "Document not found")
    if document["status"] != "ready":
        raise HTTPException(409, "The document must finish processing before it can be selected")
    if document_id not in indexed_document_ids(user_id):
        index_pdf(user_id, document_id, document["name"], document["content"])
    return document


@asynccontextmanager
async def lifespan(_app: FastAPI):
    try:
        initialize_database()
    except SQLAlchemyError as exc:
        raise RuntimeError("Could not initialize PostgreSQL. Check DATABASE_URL and database access.") from exc
    try:
        with INDEX_LOCK:
            available = query_documents()
            document_owners = {document["id"]: document["owner_id"] for document in available}
            migration_succeeded = True
            try:
                migrate_shared_index(document_owners)
            except Exception:
                migration_succeeded = False
                logger.exception("Could not migrate the legacy shared Chroma index")
            ready = [document for document in available if document["status"] == "ready"]
            ready_by_owner: dict[str, list[dict]] = {}
            for row in ready:
                if row["owner_id"]:
                    ready_by_owner.setdefault(row["owner_id"], []).append(row)
            all_user_ids = set(list_user_ids()) | set(ready_by_owner)
            for user_id in all_user_ids:
                owner_ready = ready_by_owner.get(user_id, [])
                indexed_ids = indexed_document_ids(user_id)
                outdated_ids = outdated_chunk_document_ids(user_id)
                ready_ids = {row["id"] for row in owner_ready}
                # Remove stale user-scoped vectors, then restore ready documents
                # missing from that user's persistent collection.
                for stale_id in indexed_ids - ready_ids:
                    clear_index(user_id, stale_id)
                for row in owner_ready:
                    if not migration_succeeded or row["id"] not in indexed_ids or row["id"] in outdated_ids:
                        document = get_document_content(row["id"], user_id)
                        if document:
                            index_pdf(user_id, document["id"], document["name"], document["content"])
    except Exception:
        logger.exception("Could not reconcile persistent Chroma index at startup")
    yield
    close_database()


app = FastAPI(title="Legal Contract Assistant", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

PUBLIC_PATHS = {
    "/login",
    "/register",
    "/auth/csrf",
    "/auth/login",
    "/auth/register",
    "/auth/logout",
}
AUTH_PAGES = {"/", "/upload", "/compare", "/documents/library", "/summary", "/potential-issues"}
GUEST_CSRF_PATHS = {"/auth/login", "/auth/register"}


@app.middleware("http")
async def authenticate_requests(request: Request, call_next):
    path = request.url.path
    if path == "/static" or path.startswith("/static/"):
        # HTML entry points must only be served through the protected routes
        # below; the static mount is intentionally public for CSS and JS.
        if path.lower().endswith((".html", ".htm")):
            return Response(status_code=404)
        return await call_next(request)

    session_token = request.cookies.get(SESSION_COOKIE)
    authenticated_user_id = None
    if path not in PUBLIC_PATHS:
        if session_token:
            authenticated_user_id = get_session_user(hash_session_token(session_token))
        if not authenticated_user_id:
            if path in AUTH_PAGES and request.method == "GET":
                response = RedirectResponse("/login", status_code=303)
            else:
                response = JSONResponse(
                    status_code=401,
                    content={"detail": "Sign in to access the Legal Assistant."},
                )
            response.delete_cookie(SESSION_COOKIE, path="/", secure=COOKIE_SECURE, httponly=True, samesite="lax")
            return response
        request.state.user_id = authenticated_user_id

    if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
        if path in GUEST_CSRF_PATHS:
            expected_csrf = request.cookies.get(CSRF_COOKIE, "")
        else:
            expected_csrf = csrf_token_for_session(session_token) if session_token else ""
        supplied_csrf = request.headers.get("X-CSRF-Token", "")
        if not expected_csrf or not compare_digest(expected_csrf, supplied_csrf):
            return JSONResponse(status_code=403, content={"detail": "CSRF validation failed. Refresh the page and try again."})

    response = await call_next(request)
    if path not in {"/static"} and not path.startswith("/static/"):
        response.headers["Cache-Control"] = "no-store"
    return response


@app.get("/login")
def login_page(request: Request):
    token = request.cookies.get(SESSION_COOKIE)
    if token and get_session_user(hash_session_token(token)):
        return RedirectResponse("/", status_code=303)
    return FileResponse(STATIC_DIR / "login.html", headers={"Cache-Control": "no-store"})


@app.get("/register")
def registration_page(request: Request):
    token = request.cookies.get(SESSION_COOKIE)
    if token and get_session_user(hash_session_token(token)):
        return RedirectResponse("/", status_code=303)
    return FileResponse(STATIC_DIR / "register.html", headers={"Cache-Control": "no-store"})


@app.get("/auth/csrf")
def issue_csrf_token(request: Request):
    session_token = request.cookies.get(SESSION_COOKIE)
    if session_token and get_session_user(hash_session_token(session_token)):
        return {"csrf_token": csrf_token_for_session(session_token)}
    csrf_token = request.cookies.get(CSRF_COOKIE) or token_urlsafe(32)
    response = JSONResponse({"csrf_token": csrf_token})
    response.set_cookie(
        CSRF_COOKIE,
        csrf_token,
        httponly=False,
        secure=COOKIE_SECURE,
        samesite="strict",
        max_age=SESSION_TTL_SECONDS,
        path="/",
    )
    return response


def _start_user_session(response: Response, user_id: str) -> None:
    session_token = new_session_token()
    expires_at = datetime.now(timezone.utc) + timedelta(seconds=SESSION_TTL_SECONDS)
    create_session(user_id, hash_session_token(session_token), expires_at)
    response.set_cookie(
        SESSION_COOKIE,
        session_token,
        httponly=True,
        secure=COOKIE_SECURE,
        samesite="lax",
        max_age=SESSION_TTL_SECONDS,
        path="/",
    )
    response.delete_cookie(CSRF_COOKIE, path="/", secure=COOKIE_SECURE, samesite="strict")


@app.post("/auth/register")
def register_user(credentials: AuthCredentials):
    email = normalize_email(credentials.email)
    if not is_valid_email(email):
        raise HTTPException(422, "Enter a valid email address.")
    if not is_valid_registration_password(credentials.password):
        raise HTTPException(422, "Password must be between 12 and 128 characters.")
    password_hash = hash_password(credentials.password)
    try:
        user_id = create_user(email, password_hash)
    except IntegrityError as exc:
        raise HTTPException(409, "An account with this email already exists.") from exc
    except SQLAlchemyError as exc:
        raise HTTPException(503, "Could not create the account in PostgreSQL.") from exc
    return {"user_id": user_id, "status": "registered"}


@app.post("/auth/login")
def login_user(credentials: AuthCredentials, request: Request):
    email = normalize_email(credentials.email)
    if not is_valid_email(email):
        raise HTTPException(401, "Email or password is incorrect.")
    ip_address = request.client.host if request.client else "unknown"
    retry_after = login_rate_limiter.retry_after(ip_address, email)
    if retry_after:
        raise HTTPException(
            429,
            "Too many failed sign-in attempts. Wait before trying again.",
            headers={"Retry-After": str(retry_after)},
        )
    try:
        user = get_user_by_email(email)
    except SQLAlchemyError as exc:
        raise HTTPException(503, "Could not load account details from PostgreSQL.") from exc
    if not verify_password(user["password_hash"] if user else None, credentials.password):
        login_rate_limiter.record_failure(ip_address, email)
        raise HTTPException(401, "Email or password is incorrect.")

    login_rate_limiter.clear_identity(ip_address, email)
    if password_hash_needs_rehash(user["password_hash"]):
        try:
            update_user_password_hash(user["id"], hash_password(credentials.password))
        except SQLAlchemyError as exc:
            logger.exception("Could not rehash password for user %s", user["id"])
            raise HTTPException(503, "Could not complete sign-in. Please try again.") from exc

    response = JSONResponse({"status": "authenticated"})
    try:
        _start_user_session(response, user["id"])
    except SQLAlchemyError as exc:
        raise HTTPException(503, "Could not create a sign-in session.") from exc
    return response


@app.post("/auth/logout")
def logout_user(request: Request):
    session_token = request.cookies.get(SESSION_COOKIE)
    if session_token:
        try:
            delete_session(hash_session_token(session_token))
        except SQLAlchemyError as exc:
            raise HTTPException(503, "Could not end the session. Please try again.") from exc
    response = JSONResponse({"status": "signed_out"})
    response.delete_cookie(SESSION_COOKIE, path="/", secure=COOKIE_SECURE, httponly=True, samesite="lax")
    response.delete_cookie(CSRF_COOKIE, path="/", secure=COOKIE_SECURE, samesite="strict")
    return response


def process_document(user_id: str, document_id: str, filename: str, content: bytes) -> None:
    try:
        with INDEX_LOCK:
            # A queued upload may be deleted before this background task starts.
            if not get_document_content(document_id, user_id):
                return
            index_pdf(user_id, document_id, filename, content)
            set_document_status(document_id, "ready")
    except Exception:
        logger.exception("Failed to extract or index document %s", document_id)
        try:
            set_document_status(document_id, "failed")
        except SQLAlchemyError:
            logger.exception("Failed to update status for document %s", document_id)


@app.get("/")
def home():
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/upload")
def upload_page():
    return FileResponse(STATIC_DIR / "upload.html", headers={"Cache-Control": "no-store"})


@app.post("/documents")
def upload_document(background_tasks: BackgroundTasks, request: Request, file: UploadFile = File(...)):
    if not file.filename or not file.filename.lower().endswith(".pdf"):
        file.file.close()
        raise HTTPException(400, "Only PDF files are allowed")

    try:
        content = file.file.read(MAX_MB * 1024 * 1024 + 1)
        if len(content) > MAX_MB * 1024 * 1024:
            raise HTTPException(413, f"File is too large (max {MAX_MB} MB)")
        try:
            document_id, _uploaded_at = save_document(file.filename, content, request.state.user_id)
        except SQLAlchemyError as exc:
            raise HTTPException(503, "Could not save the document to PostgreSQL") from exc
    finally:
        file.file.close()

    background_tasks.add_task(process_document, request.state.user_id, document_id, file.filename, content)
    return {"doc_id": document_id, "name": file.filename, "status": "processing"}


@app.get("/documents")
def get_documents(request: Request):
    try:
        rows = query_documents(request.state.user_id)
    except SQLAlchemyError as exc:
        raise HTTPException(503, "Could not load documents from PostgreSQL") from exc
    try:
        active_ids = indexed_document_ids(request.state.user_id)
    except Exception:
        logger.exception("Could not determine active document index")
        active_ids = set()
    active_id = next(iter(active_ids)) if len(active_ids) == 1 else None
    return [
        {
            "id": row["id"],
            "name": row["name"],
            "size": row["size"],
            "status": row["status"],
            "active": row["id"] == active_id,
            "uploaded_at": row["uploaded_at"].astimezone().strftime("%H:%M:%S %Z"),
        }
        for row in rows
    ]


@app.delete("/documents/{document_id}")
def remove_document(document_id: str, request: Request):
    try:
        with INDEX_LOCK:
            deleted = delete_document(document_id, request.state.user_id)
            if not deleted:
                raise HTTPException(404, "Document not found")
            try:
                clear_index(request.state.user_id, document_id)
            except Exception:
                # It is no longer accessible through the account-owned API. Startup
                # reconciliation will retry stale vector cleanup if needed.
                logger.exception("Could not remove Chroma chunks for deleted document %s", document_id)
        return {"document_id": document_id, "status": "deleted"}
    except HTTPException:
        raise
    except SQLAlchemyError as exc:
        raise HTTPException(503, "Could not delete the document from PostgreSQL") from exc


@app.get("/documents/library")
def document_library():
    return FileResponse(
        STATIC_DIR / "documents.html",
        headers={"Cache-Control": "no-store"},
    )


@app.get("/summary")
def summary_page(document_id: str, request: Request):
    try:
        document = get_document(document_id, request.state.user_id)
    except SQLAlchemyError as exc:
        raise HTTPException(503, "Could not load the document from PostgreSQL") from exc
    if not document:
        raise HTTPException(404, "Document not found")
    return FileResponse(STATIC_DIR / "summary.html", headers={"Cache-Control": "no-store"})


@app.get("/auth/google/start")
def start_google_authorization(request: Request, return_to: str = "/"):
    try:
        url, state, code_verifier = authorization_url(request.state.user_id)
    except RuntimeError as exc:
        raise HTTPException(503, str(exc)) from exc
    response = RedirectResponse(url, status_code=303)
    response.set_cookie("gmail_oauth_state", state, httponly=True, secure=COOKIE_SECURE, samesite="lax", max_age=600, path="/")
    response.set_cookie("gmail_oauth_verifier", code_verifier, httponly=True, secure=COOKIE_SECURE, samesite="lax", max_age=600, path="/")
    safe_return_to = return_to if return_to.startswith("/potential-issues?document_id=") and "\r" not in return_to and "\n" not in return_to else "/"
    response.set_cookie("gmail_oauth_return", safe_return_to, httponly=True, secure=COOKIE_SECURE, samesite="lax", max_age=600, path="/")
    return response


@app.get("/auth/google/callback")
def finish_google_authorization(request: Request, code: str = "", state: str = "", error: str = ""):
    expected = request.cookies.get("gmail_oauth_state", "")
    code_verifier = request.cookies.get("gmail_oauth_verifier", "")
    return_to = request.cookies.get("gmail_oauth_return", "/")
    safe_return_to = return_to if return_to.startswith("/potential-issues?document_id=") and "\r" not in return_to and "\n" not in return_to else "/"
    response = RedirectResponse(f"{safe_return_to}&gmail=connected" if "?" in safe_return_to else safe_return_to, status_code=303)
    response.delete_cookie("gmail_oauth_state", path="/", secure=COOKIE_SECURE, httponly=True, samesite="lax")
    response.delete_cookie("gmail_oauth_verifier", path="/", secure=COOKIE_SECURE, httponly=True, samesite="lax")
    response.delete_cookie("gmail_oauth_return", path="/", secure=COOKIE_SECURE, httponly=True, samesite="lax")
    if error:
        response.headers["location"] = f"{safe_return_to}&gmail=denied" if "?" in safe_return_to else safe_return_to
        return response
    if not code or not state or not expected or not code_verifier or not compare_digest(expected, state):
        raise HTTPException(400, "Google authorization state did not match. Start Gmail authorization again.")
    try:
        store_authorization_code(request.state.user_id, code, state, code_verifier)
    except Exception as exc:
        logger.exception("Google OAuth callback failed")
        raise HTTPException(502, "Could not finish Google authorization. Please try again.") from exc
    return response


@app.get("/auth/google/status")
def google_authorization_status(request: Request):
    return {"connected": gmail_connected(request.state.user_id)}


@app.get("/issue-summaries/{summary_id}")
def get_saved_issue_summary(summary_id: str, request: Request):
    try:
        summary = get_issue_report(summary_id, request.state.user_id)
    except SQLAlchemyError as exc:
        raise HTTPException(503, "Could not load the saved issue review from PostgreSQL.") from exc
    if not summary:
        raise HTTPException(404, "Saved issue review not found.")
    return {"summary_id": summary_id, "subject": "Potential Legal Risks Report", **summary}


@app.post("/email/send")
async def send_email(payload: EmailSendRequest, request: Request):
    recipient = payload.recipient.strip()
    if not is_valid_email(recipient):
        raise HTTPException(422, "Enter a valid recipient email address.")
    try:
        report = get_issue_report(payload.summary_id, request.state.user_id)
    except SQLAlchemyError as exc:
        raise HTTPException(503, "Could not load the saved issue review from PostgreSQL.") from exc
    if not report:
        raise HTTPException(404, "Saved issue review not found.")
    subject = "Potential Legal Risks Report"
    body = report["summary"]
    try:
        return await send_approved_email(
            request.state.user_id, payload.request_id, payload.summary_id, recipient, subject, body,
        )
    except RuntimeError as exc:
        message = str(exc)
        code = 409 if "already processed" in message else 400
        raise HTTPException(code, message) from exc
    except Exception as exc:
        logger.exception("Gmail MCP send failed for user %s", request.state.user_id)
        raise HTTPException(502, "Gmail could not confirm the send. Check your Sent folder before retrying.") from exc


@app.get("/potential-issues")
def potential_issues_page(document_id: str, request: Request):
    try:
        document = get_document(document_id, request.state.user_id)
    except SQLAlchemyError as exc:
        raise HTTPException(503, "Could not load the document from PostgreSQL") from exc
    if not document:
        raise HTTPException(404, "Document not found")
    return FileResponse(STATIC_DIR / "issues.html", headers={"Cache-Control": "no-store"})


@app.get("/compare")
def comparison_page():
    return FileResponse(STATIC_DIR / "compare.html", headers={"Cache-Control": "no-store"})


@app.post("/compare")
def compare_uploaded_documents(payload: CompareRequest, request: Request):
    try:
        document_a = get_document_content(payload.document_a_id, request.state.user_id)
        document_b = get_document_content(payload.document_b_id, request.state.user_id)
    except SQLAlchemyError as exc:
        raise HTTPException(503, "Could not load documents from PostgreSQL") from exc
    if not document_a or not document_b:
        raise HTTPException(404, "One or both documents were not found")
    if document_a["status"] != "ready" or document_b["status"] != "ready":
        raise HTTPException(409, "Both documents must finish processing before comparison")
    try:
        return {
            "document_a_name": document_a["name"],
            "document_b_name": document_b["name"],
            **compare_documents(document_a, document_b),
        }
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(503, str(exc)) from exc
    except APIError as exc:
        logger.exception("Groq comparison failed")
        provider_status = getattr(exc, "status_code", None)
        if provider_status == 413:
            detail = (
                "The comparison exceeded Groq's input token limit. The excerpt selection has been reduced; "
                "if this persists, choose shorter documents or increase the Groq service tier."
            )
        else:
            detail = f"Groq rejected the comparison request (HTTP {provider_status}). Check the server log for details."
        raise HTTPException(502, detail) from exc


@app.post("/documents/{document_id}/select")
def select_document(document_id: str, request: Request):
    try:
        with INDEX_LOCK:
            document = _activate_document(request.state.user_id, document_id)
        return {"document_id": document_id, "document_name": document["name"], "status": "ready"}
    except SQLAlchemyError as exc:
        raise HTTPException(503, "Could not load the selected document") from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(503, str(exc)) from exc


@app.get("/documents/{document_id}/sources/{source_id}/highlight")
def open_highlighted_source(document_id: str, source_id: str, request: Request):
    try:
        with INDEX_LOCK:
            document = _activate_document(request.state.user_id, document_id)
            pdf_content = highlight_source_pdf(
                request.state.user_id,
                document_id,
                source_id,
                document["content"],
            )
        return Response(
            content=pdf_content,
            media_type="application/pdf",
            headers={
                "Content-Disposition": 'inline; filename="contract-source.pdf"',
                "Cache-Control": "no-store",
            },
        )
    except HTTPException:
        raise
    except SQLAlchemyError as exc:
        raise HTTPException(503, "Could not load the selected document") from exc
    except ValueError as exc:
        raise HTTPException(404, str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(503, str(exc)) from exc


@app.post("/documents/{document_id}/summary")
def summarize_uploaded_document(document_id: str, request: Request):
    try:
        document = get_document_content(document_id, request.state.user_id)
    except SQLAlchemyError as exc:
        raise HTTPException(503, "Could not load the document from PostgreSQL") from exc
    if not document:
        raise HTTPException(404, "Document not found")
    if document["status"] != "ready":
        raise HTTPException(409, "The document must finish processing before it can be summarized")
    try:
        summary_result = get_cached_summary(request.state.user_id, document_id, document["content"], CHUNKING_VERSION)
        if summary_result is None:
            with INDEX_LOCK:
                _activate_document(request.state.user_id, document_id)
                summary_result = summarize_document(request.state.user_id, document_id)
            cache_summary(request.state.user_id, document_id, document["content"], CHUNKING_VERSION, summary_result)
        return {
            "document_id": document_id,
            "document_name": document["name"],
            **summary_result,
        }
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except SQLAlchemyError as exc:
        raise HTTPException(503, "Could not load the selected document") from exc
    except RuntimeError as exc:
        raise HTTPException(503, str(exc)) from exc
    except APIError as exc:
        logger.exception("Groq summary request failed for document %s", document_id)
        raise HTTPException(502, "The summary service could not complete the request") from exc


@app.post("/documents/{document_id}/issues")
def review_uploaded_document_issues(document_id: str, payload: IssueReviewRequest, request: Request):
    try:
        document = get_document(document_id, request.state.user_id)
    except SQLAlchemyError as exc:
        raise HTTPException(503, "Could not load the document from PostgreSQL") from exc
    if not document:
        raise HTTPException(404, "Document not found")
    if document["status"] != "ready":
        raise HTTPException(409, "The document must finish processing before issue review")
    try:
        with INDEX_LOCK:
            _activate_document(request.state.user_id, document_id)
            issues = review_document_issues(request.state.user_id, document_id, payload.user_role)
        summary_id = save_issue_report(
            request.state.user_id, document_id, document["name"], payload.user_role, issues,
        )
        return {
            "summary_id": summary_id,
            "document_id": document_id,
            "document_name": document["name"],
            "issues": issues,
        }
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except SQLAlchemyError as exc:
        raise HTTPException(503, "Could not load the selected document") from exc
    except RuntimeError as exc:
        raise HTTPException(503, str(exc)) from exc
    except APIError as exc:
        logger.exception("Groq issue review failed for document %s", document_id)
        raise HTTPException(502, "The issue review service could not complete the request") from exc


@app.post("/chat", response_model=ChatResponse)
def chat(payload: ChatRequest, request: Request):
    question = payload.question.strip()
    if not question:
        raise HTTPException(422, "Question cannot be blank")
    if not payload.document_id:
        raise HTTPException(422, "Select a PDF before asking a question")
    try:
        with INDEX_LOCK:
            document = _activate_document(request.state.user_id, payload.document_id)
            cached_answer = get_cached_answer(
                request.state.user_id,
                payload.document_id,
                document["content"],
                question,
            )
            if cached_answer is not None:
                return cached_answer
            answer = answer_question(request.state.user_id, question, document_id=payload.document_id)
            cache_answer(
                request.state.user_id,
                payload.document_id,
                document["content"],
                question,
                answer,
            )
            return answer
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except SQLAlchemyError as exc:
        raise HTTPException(503, "Could not load the selected document") from exc
    except RuntimeError as exc:
        raise HTTPException(503, str(exc)) from exc
    except APIError as exc:
        logger.exception("Groq request failed")
        raise HTTPException(502, "The answer service could not complete the request") from exc


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("app.main:app", host="127.0.0.1", port=8000, reload=True)
