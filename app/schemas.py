from pydantic import BaseModel, Field
from typing import Literal


class ChatRequest(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    document_id: str


class Source(BaseModel):
    citation: int
    source_id: str
    document_id: str
    document_name: str
    page: int
    content_type: str = "text"
    excerpt: str


class ChatResponse(BaseModel):
    answer: str
    sources: list[Source]


class CompareRequest(BaseModel):
    document_a_id: str
    document_b_id: str


class IssueReviewRequest(BaseModel):
    user_role: Literal["client", "vendor"]


class AuthCredentials(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=1, max_length=128)


class EmailSendRequest(BaseModel):
    recipient: str = Field(min_length=3, max_length=254)
    summary_id: str = Field(min_length=36, max_length=36)
    request_id: str = Field(min_length=16, max_length=100)
