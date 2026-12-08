import logging
from contextlib import asynccontextmanager
from pathlib import Path
from threading import RLock

from fastapi import BackgroundTasks, FastAPI, File, HTTPException, UploadFile
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
#from openai import APIError
from sqlalchemy.exc import SQLAlchemyError

from app.database import (
    close_database,
    get_document,
    get_document_content,
    initialize_database,
    list_documents as query_documents,
    save_document,
    set_document_status,
)
from app.rag import (
    APIError,
    answer_question,
    clear_index,
    compare_documents,
    highlight_source_pdf,
    index_pdf,
    indexed_document_ids,
    review_document_issues,
    summarize_document,
)
from app.schemas import ChatRequest, ChatResponse, CompareRequest

logger = logging.getLogger(__name__)
PROJECT_ROOT = Path(__file__).resolve().parent.parent
STATIC_DIR = PROJECT_ROOT / "static"
MAX_MB = 20
INDEX_LOCK = RLock()


def _activate_document(document_id: str) -> dict:
    document = get_document_content(document_id)
    if not document:
        raise HTTPException(404, "Document not found")
    if document["status"] != "ready":
        raise HTTPException(409, "The document must finish processing before it can be selected")
    if indexed_document_ids() != {document_id}:
        index_pdf(document_id, document["name"], document["content"])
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
            ready = [document for document in available if document["status"] == "ready"]
            indexed_ids = indexed_document_ids()
            active_is_ready = len(indexed_ids) == 1 and any(
                document["id"] in indexed_ids for document in ready
            )
            if not active_is_ready:
                if ready:
                    document = get_document_content(ready[0]["id"])
                    index_pdf(document["id"], document["name"], document["content"])
                else:
                    clear_index()
    except Exception:
        logger.exception("Could not restore a single active document index")
        with INDEX_LOCK:
            clear_index()
    yield
    close_database()


app = FastAPI(title="Legal Contract Assistant", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


def process_document(document_id: str, filename: str, content: bytes) -> None:
    try:
        with INDEX_LOCK:
            index_pdf(document_id, filename, content)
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
def upload_document(background_tasks: BackgroundTasks, file: UploadFile = File(...)):
    if not file.filename or not file.filename.lower().endswith(".pdf"):
        file.file.close()
        raise HTTPException(400, "Only PDF files are allowed")

    try:
        content = file.file.read(MAX_MB * 1024 * 1024 + 1)
        if len(content) > MAX_MB * 1024 * 1024:
            raise HTTPException(413, f"File is too large (max {MAX_MB} MB)")
        try:
            document_id, _uploaded_at = save_document(file.filename, content)
        except SQLAlchemyError as exc:
            raise HTTPException(503, "Could not save the document to PostgreSQL") from exc
    finally:
        file.file.close()

    background_tasks.add_task(process_document, document_id, file.filename, content)
    return {"doc_id": document_id, "name": file.filename, "status": "processing"}


@app.get("/documents")
def get_documents():
    try:
        rows = query_documents()
    except SQLAlchemyError as exc:
        raise HTTPException(503, "Could not load documents from PostgreSQL") from exc
    try:
        active_ids = indexed_document_ids()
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


@app.get("/documents/library")
def document_library():
    return FileResponse(
        STATIC_DIR / "documents.html",
        headers={"Cache-Control": "no-store"},
    )


@app.get("/compare")
def comparison_page():
    return FileResponse(STATIC_DIR / "compare.html", headers={"Cache-Control": "no-store"})


@app.post("/compare")
def compare_uploaded_documents(request: CompareRequest):
    try:
        document_a = get_document_content(request.document_a_id)
        document_b = get_document_content(request.document_b_id)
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
def select_document(document_id: str):
    try:
        with INDEX_LOCK:
            document = _activate_document(document_id)
        return {"document_id": document_id, "document_name": document["name"], "status": "ready"}
    except SQLAlchemyError as exc:
        raise HTTPException(503, "Could not load the selected document") from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(503, str(exc)) from exc


@app.get("/documents/{document_id}/sources/{source_id}/highlight")
def open_highlighted_source(document_id: str, source_id: str):
    try:
        with INDEX_LOCK:
            document = _activate_document(document_id)
            pdf_content = highlight_source_pdf(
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
def summarize_uploaded_document(document_id: str):
    try:
        document = get_document(document_id)
    except SQLAlchemyError as exc:
        raise HTTPException(503, "Could not load the document from PostgreSQL") from exc
    if not document:
        raise HTTPException(404, "Document not found")
    if document["status"] != "ready":
        raise HTTPException(409, "The document must finish processing before it can be summarized")
    try:
        with INDEX_LOCK:
            _activate_document(document_id)
            summary = summarize_document(document_id)
        return {"document_id": document_id, "document_name": document["name"], "summary": summary}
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
def review_uploaded_document_issues(document_id: str):
    try:
        document = get_document(document_id)
    except SQLAlchemyError as exc:
        raise HTTPException(503, "Could not load the document from PostgreSQL") from exc
    if not document:
        raise HTTPException(404, "Document not found")
    if document["status"] != "ready":
        raise HTTPException(409, "The document must finish processing before issue review")
    try:
        with INDEX_LOCK:
            _activate_document(document_id)
            issues = review_document_issues(document_id)
        return {"document_id": document_id, "document_name": document["name"], "issues": issues}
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
def chat(request: ChatRequest):
    question = request.question.strip()
    if not question:
        raise HTTPException(422, "Question cannot be blank")
    if not request.document_id:
        raise HTTPException(422, "Select a PDF before asking a question")
    try:
        with INDEX_LOCK:
            _activate_document(request.document_id)
            return answer_question(question, document_id=request.document_id)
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
