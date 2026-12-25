# Legal Contract Assistant

Create an account with an email and password to use the Legal Assistant. Upload contract PDFs, extract selectable text and tables, OCR text embedded in images or scanned pages, and index the results in ChromaDB. PostgreSQL stores the uploaded PDF and document status. Answers include document, page, and content-type references and are grounded in retrieved excerpts. Generate summaries or evidence-backed potential issue reviews for a selected document, with page references. Open `/compare` to compare any two processed PDFs; comparison findings include traceable source excerpts and page references. Redis optionally caches successful Q&A responses and contract summaries with their source excerpts. Issue reviews and comparisons are generated on request.

> This tool analyzes documents and is not legal advice. Retrieved contract excerpts are sent to Groq to generate answers.

## Project structure

```text
app/
  main.py       FastAPI routes and startup point
  database.py   PostgreSQL storage for uploaded PDFs and status
  rag.py        PDF extraction, chunking, ChromaDB indexing, retrieval, and answers
  schemas.py    Chat request and response schemas
static/         Browser upload and chat interface
data/chroma/    Local ChromaDB data (ignored by Git)
app/gmail.py    Per-user Google OAuth and constrained Gmail MCP send integration
```

## Setup

1. Create a PostgreSQL database and copy `.env.example` to `.env`.
2. Set `DATABASE_URL` in `.env` to your PostgreSQL connection string. For this project use the `postgresql+pg8000://...` format.
3. Set `GROQ_API_KEY` in `.env`. The default answer model is `openai/gpt-oss-120b`; change it with `GROQ_MODEL` if needed.
4. Set `REDIS_URL` (default `redis://localhost:6379/0`) if Redis is not at the local default, and optionally set `ANSWER_CACHE_TTL_SECONDS` (default `3600`). If Redis is unavailable, Q&A and summaries continue without caching.
5. Install dependencies: `pip install -r requirements.txt`.
6. Start the app from this folder: `uvicorn app.main:app --reload`.
7. Open `http://127.0.0.1:8000/register` to create the first account, then sign in. Upload PDFs at `/upload`; wait until a document is `ready` in the library, then use the assistant at `/` or compare two contracts at `/compare`.

Authentication uses Argon2id password hashes and database-backed sessions. Existing documents without an owner are assigned to the first account registered after this upgrade; later accounts see only documents they upload. For production, serve the app over HTTPS and set `APP_ENV=production` so the session and CSRF cookies are Secure. The login limiter is in-memory per application process, so deployments with multiple workers or instances should use a shared rate-limit store.

The database user needs permission to create and write tables. Uploads are limited to 20 MB. ChromaDB persists its local index under `data/chroma/`. The first indexing run may download ChromaDB's default embedding model. OCR uses PyMuPDF's Tesseract integration: install the Tesseract executable and the needed language data on the host, and ensure Tesseract is on `PATH`. Set `OCR_LANGUAGE` (default `eng`) and `OCR_DPI` (default `200`) in `.env` to configure OCR. OCR extracts text from images; it does not interpret visual meaning in diagrams or photos. Table extraction works best when the PDF has clear row and column boundaries.

## Gmail email for potential issue reviews

The potential issues page saves each generated risks summary in PostgreSQL with a summary ID. Its email preview loads the complete saved text by that ID and shows the fixed subject `Potential Legal Risks Report`; the preview is read-only. After explicit confirmation, `POST /email/send` accepts only the recipient, summary ID, and request ID, then loads the body from the database. The exact stored body and fixed subject are passed unchanged to the official Google Gmail MCP server at `https://gmailmcp.googleapis.com/mcp/v1`. A LangChain agent has access to one fixed-argument `send_message` tool, so it cannot rewrite the approved content. The send is recorded with Gmail's returned message ID. Repeated request IDs and repeated identical user/payload combinations are blocked. If a send request fails after reaching Gmail, check Gmail Sent before trying again.

Google OAuth credentials are stored per Legal Assistant user in PostgreSQL, encrypted with `GOOGLE_TOKEN_ENCRYPTION_KEY`. Only the `https://www.googleapis.com/auth/gmail.send` scope is requested. OAuth refresh tokens are needed so each user does not have to reconnect on every access-token expiry. The app requires `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, and a long-lived, private Fernet encryption key in `.env`.

### Google Cloud setup

1. In Google Cloud Console, create or select a project and enable Gmail API and the Gmail MCP server for it.
2. Set up Google Auth Platform: configure the consent screen, add the users who may test the app if it is in Testing, and add only the Gmail send scope (`https://www.googleapis.com/auth/gmail.send`). Publishing or external use may require Google verification because Gmail send is a sensitive scope.
3. Create an OAuth client ID for a **Web application**. Google requires OAuth clients calling Workspace MCP to have **Use this client for an AI-powered agent** enabled in Google Auth Platform > Clients.
4. Add the exact authorized redirect URI `http://127.0.0.1:8000/auth/google/callback` for local development. For a deployed site, use its HTTPS callback URL and set the matching `GOOGLE_REDIRECT_URI`.
5. Copy the client ID and secret into `.env`. Generate the encryption key with the command below and store it outside Git. Back it up securely; changing or losing it makes existing encrypted tokens unreadable.
6. Sign in to the app, open **Potential Issues**, complete a review, choose **Connect Google account**, and approve the requested send-only permission. Then enter a recipient, review the exact subject and message, and explicitly confirm the send.

### Gmail setup commands

```powershell
Copy-Item .env.example .env
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
uvicorn app.main:app --reload
```

Put your existing database and Groq values plus the Google values in `.env` before starting the app. If `.env` already exists, keep it and add the three Google variables rather than replacing your current settings. The database schema is extended on startup with per-user Google credential and send-idempotency tables. No email is sent during setup; sending happens only after the user confirms the preview in the page.
