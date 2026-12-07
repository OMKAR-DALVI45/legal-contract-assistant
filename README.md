# Legal Contract Assistant

Upload contract PDFs, extract selectable text and tables, OCR text embedded in images or scanned pages, and index the results in ChromaDB. PostgreSQL stores the uploaded PDF and document status. Answers include document, page, and content-type references and are grounded in retrieved excerpts. Generate summaries or evidence-backed potential issue reviews for a selected document, with page references. Open `/compare` to compare any two processed PDFs; comparison findings include traceable source excerpts and page references.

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
```

## Setup

1. Create a PostgreSQL database and copy `.env.example` to `.env`.
2. Set `DATABASE_URL` in `.env` to your PostgreSQL connection string. For this project use the `postgresql+pg8000://...` format.
3. Set `GROQ_API_KEY` in `.env`. The default answer model is `openai/gpt-oss-120b`; change it with `GROQ_MODEL` if needed.
4. Install dependencies: `pip install -r requirements.txt`.
5. Start the app from this folder: `uvicorn app.main:app --reload`.
6. Open `http://127.0.0.1:8000/upload` to upload PDFs. Wait until a document is `ready` in the library, then use the assistant at `/` or compare two contracts at `/compare`.

The database user needs permission to create and write tables. Uploads are limited to 20 MB. ChromaDB persists its local index under `data/chroma/`. The first indexing run may download ChromaDB's default embedding model. OCR uses PyMuPDF's Tesseract integration: install the Tesseract executable and the needed language data on the host, and ensure Tesseract is on `PATH`. Set `OCR_LANGUAGE` (default `eng`) and `OCR_DPI` (default `200`) in `.env` to configure OCR. OCR extracts text from images; it does not interpret visual meaning in diagrams or photos. Table extraction works best when the PDF has clear row and column boundaries.
