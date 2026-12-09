from pydantic import BaseModel, Field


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


class AuthCredentials(BaseModel):
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=1, max_length=128)
