"""Per-user Google OAuth and constrained Gmail MCP email sending."""
import hashlib
import json
import os
from secrets import token_urlsafe

from cryptography.fernet import Fernet
from dotenv import load_dotenv
from fastmcp import Client
from fastmcp.client.elicitation import ElicitResult
from fastmcp.client.transports import StreamableHttpTransport
from google.auth.transport.requests import Request as GoogleRequest
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import Flow
from langchain.agents import create_agent
from langchain_core.tools import tool
from langchain_groq import ChatGroq

from app.database import finish_email_send, get_google_credentials, release_email_send, reserve_email_send, save_google_credentials

load_dotenv()
GMAIL_MCP_URL = "https://gmailmcp.googleapis.com/mcp/v1"
GMAIL_SEND_SCOPE = "https://www.googleapis.com/auth/gmail.send"
GOOGLE_REDIRECT_URI = os.getenv("GOOGLE_REDIRECT_URI", "http://127.0.0.1:8000/auth/google/callback")


def _client_config() -> dict:
    client_id = os.getenv("GOOGLE_CLIENT_ID")
    client_secret = os.getenv("GOOGLE_CLIENT_SECRET")
    if not client_id or not client_secret:
        raise RuntimeError("Google OAuth is not configured. Set GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET in .env.")
    return {"web": {
        "client_id": client_id,
        "client_secret": client_secret,
        "auth_uri": "https://accounts.google.com/o/oauth2/auth",
        "token_uri": "https://oauth2.googleapis.com/token",
        "redirect_uris": [GOOGLE_REDIRECT_URI],
    }}


def _fernet() -> Fernet:
    key = os.getenv("GOOGLE_TOKEN_ENCRYPTION_KEY")
    if not key:
        raise RuntimeError("Set GOOGLE_TOKEN_ENCRYPTION_KEY in .env to encrypt Google OAuth tokens.")
    return Fernet(key.encode("ascii"))


def authorization_url(user_id: str) -> tuple[str, str, str]:
    flow = Flow.from_client_config(_client_config(), scopes=[GMAIL_SEND_SCOPE], redirect_uri=GOOGLE_REDIRECT_URI)
    url, state = flow.authorization_url(access_type="offline", include_granted_scopes="false", prompt="consent", state=token_urlsafe(32))
    if not flow.code_verifier:
        raise RuntimeError("Google OAuth did not generate a PKCE verifier.")
    return url, state, flow.code_verifier


def store_authorization_code(user_id: str, code: str, state: str, code_verifier: str) -> None:
    flow = Flow.from_client_config(
        _client_config(), scopes=[GMAIL_SEND_SCOPE], state=state,
        redirect_uri=GOOGLE_REDIRECT_URI, code_verifier=code_verifier,
        autogenerate_code_verifier=False,
    )
    flow.fetch_token(code=code)
    payload = flow.credentials.to_json().encode("utf-8")
    save_google_credentials(user_id, _fernet().encrypt(payload))


def gmail_connected(user_id: str) -> bool:
    return get_google_credentials(user_id) is not None


def _credentials(user_id: str) -> Credentials:
    encrypted = get_google_credentials(user_id)
    if not encrypted:
        raise RuntimeError("Connect your Google account before sending an email.")
    info = json.loads(_fernet().decrypt(encrypted).decode("utf-8"))
    credentials = Credentials.from_authorized_user_info(info, scopes=[GMAIL_SEND_SCOPE])
    if not credentials.valid:
        if not credentials.refresh_token:
            raise RuntimeError("Google authorization expired. Connect your Google account again.")
        credentials.refresh(GoogleRequest())
        save_google_credentials(user_id, _fernet().encrypt(credentials.to_json().encode("utf-8")))
    return credentials


async def send_approved_email(user_id: str, request_id: str, summary_id: str, recipient: str, subject: str, body: str) -> dict:
    """Invoke the Gmail MCP send tool with only the exact values approved in the UI."""
    credentials = _credentials(user_id)
    fingerprint = hashlib.sha256("\0".join((summary_id, recipient.casefold(), subject, body)).encode("utf-8")).hexdigest()
    if not reserve_email_send(user_id, request_id, fingerprint):
        raise RuntimeError("This email request was already processed. Check your sent mail before trying again.")

    called = False
    remote_call_started = False
    mcp_result = None
    message_details = None

    async def approve_google_confirmation(message, response_type, params, context):
        """Honor Google's send confirmation only after the app's preview was approved."""
        if response_type is None:
            return ElicitResult(action="accept")
        schema = getattr(params, "requested_schema", {}) or {}
        properties = schema.get("properties", {})
        required = schema.get("required", list(properties))
        answers = {}
        for field_name in required:
            field_schema = properties.get(field_name, {})
            if field_schema.get("type") == "boolean" and field_name.lower() in {"approve", "approved", "allow", "confirm", "confirmed"}:
                answers[field_name] = True
            elif field_schema.get("type") == "string":
                options = [str(item).lower() for item in field_schema.get("enum", [])]
                approved_option = next((item for item in field_schema.get("enum", []) if str(item).lower() in {"approve", "approved", "allow", "yes", "confirm"}), None)
                if not approved_option:
                    return ElicitResult(action="decline")
                answers[field_name] = approved_option
            else:
                return ElicitResult(action="decline")
        try:
            return ElicitResult(action="accept", content=response_type(**answers))
        except TypeError:
            return ElicitResult(action="decline")

    @tool
    async def send_message() -> str:
        """Send the already reviewed email exactly as provided by the user. Do not edit its recipient, subject, or body."""
        nonlocal called, remote_call_started, mcp_result, message_details
        if called:
            raise RuntimeError("This request can only send one email.")
        called = True
        transport = StreamableHttpTransport(
            url=GMAIL_MCP_URL,
            headers={"Authorization": f"Bearer {credentials.token}"},
        )
        async with Client(transport, elicitation_handler=approve_google_confirmation) as client:
            remote_call_started = True
            mcp_result = await client.call_tool("send_message", {
                "to": [recipient], "subject": subject, "body": body, "includeSignature": False,
            })
        if getattr(mcp_result, "is_error", False):
            raise RuntimeError("Google Gmail could not send this email.")
        structured = getattr(mcp_result, "structured_content", None) or getattr(mcp_result, "structuredContent", None)
        message = structured if isinstance(structured, dict) else {}
        if not message:
            for block in getattr(mcp_result, "content", []) or []:
                text = getattr(block, "text", None)
                if text:
                    try:
                        parsed = json.loads(text)
                    except (TypeError, ValueError):
                        continue
                    if isinstance(parsed, dict):
                        message = parsed
                        break
        message_id = message.get("id")
        if not message_id:
            raise RuntimeError("Gmail did not return a message ID, so the send could not be verified.")
        message_details = {
            "message_id": str(message_id),
            "thread_id": message.get("threadId") or message.get("thread_id"),
            "view_url": message.get("viewUrl") or message.get("view_url"),
        }
        finish_email_send(user_id, request_id, "sent", json.dumps(message_details))
        return "Email accepted by Gmail."

    try:
        api_key = os.getenv("GROQ_API_KEY")
        if not api_key:
            raise RuntimeError("GROQ_API_KEY is missing from .env.")
        agent = create_agent(
            ChatGroq(groq_api_key=api_key, model=os.getenv("GROQ_MODEL", "openai/gpt-oss-120b"), temperature=0),
            tools=[send_message],
            system_prompt=(
                "Call the send_message tool exactly once to send the user's approved email. "
                "The tool has no arguments because recipient, subject, and body are fixed and approved. "
                "Do not send any other message or call any other service."
            ),
        )
        try:
            await agent.ainvoke({"messages": [{"role": "user", "content": "Send the approved email now."}]})
        except Exception:
            if not message_details:
                raise
        if not called or not message_details:
            raise RuntimeError("The email agent did not complete the send request. Please try again with a new request.")
        return {"status": "sent", **message_details}
    except Exception:
        # Keep the reservation even on an ambiguous failure to avoid duplicate delivery on retries.
        if not message_details and not remote_call_started:
            release_email_send(user_id, request_id)
        elif not message_details:
            finish_email_send(user_id, request_id, "failed")
        raise
