"""Web server: upload PDFs, ask questions. Run with: python main.py"""
import logging
import os
import re
import secrets
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

import uvicorn
from fastapi import Depends, FastAPI, File, Header, HTTPException, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

import rag

logging.basicConfig(level=logging.INFO)
APP_PASSWORD = os.getenv("APP_PASSWORD", "")
MAX_MB = int(os.getenv("MAX_UPLOAD_MB", "20"))


@asynccontextmanager
async def lifespan(_):
    rag.load_all()
    yield


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


def check_password(x_password: str = Header(default="")):
    if not APP_PASSWORD:
        if os.getenv("RENDER"):  # Render sets this: never run open to the internet
            raise HTTPException(503, "Set APP_PASSWORD in the Render dashboard first.")
        return
    if not secrets.compare_digest(x_password.encode(), APP_PASSWORD.encode()):
        raise HTTPException(401, "Wrong password.")


auth = [Depends(check_password)]


class Message(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(max_length=8000)


class Question(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    history: list[Message] = Field(default=[], max_length=6)


@app.get("/")
def home():
    return FileResponse(Path(__file__).parent / "index.html")


@app.get("/health")
def health():
    return {"ok": True}


@app.get("/api/documents", dependencies=auth)
def documents():
    return rag.index.listing()


@app.post("/api/documents", dependencies=auth)
def upload(file: UploadFile = File(...)):
    stem = re.sub(r"[^\w .-]", "", Path(file.filename or "").stem).strip(" .")[:100] or "document"
    name = f"{stem}.pdf"
    if any(d["name"] == name and d["permanent"] for d in rag.index.listing()):
        raise HTTPException(409, f"{name} is already built in.")
    data = file.file.read(MAX_MB * 1024 * 1024 + 1)
    if len(data) > MAX_MB * 1024 * 1024:
        raise HTTPException(413, f"The PDF is larger than {MAX_MB} MB.")
    if b"%PDF-" not in data[:1024]:
        raise HTTPException(400, "That file is not a PDF.")
    path = rag.UPLOAD_DIR / name
    path.write_bytes(data)
    rag.index.add(path)
    return {"name": name}


@app.delete("/api/documents/{name}", dependencies=auth)
def delete(name: str):
    if not rag.index.remove(name):
        raise HTTPException(404, "That PDF can't be removed here.")
    return {"ok": True}


@app.post("/api/ask", dependencies=auth)
def ask(q: Question):
    if not any(d["status"] == "ready" for d in rag.index.listing()):
        raise HTTPException(400, "Upload a PDF first, and wait until it says ready.")
    return rag.answer(q.question, [m.model_dump() for m in q.history])


if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0" if os.getenv("RENDER") else "127.0.0.1",
                port=int(os.getenv("PORT", "8000")))
