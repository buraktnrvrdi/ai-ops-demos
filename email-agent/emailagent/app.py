"""E-posta ajanı yardımcı servisi (FastAPI).

``uvicorn emailagent.app:create_app --factory --port 8001`` ile çalıştırın (bkz. ``make run-email``).
Servis hiçbir e-posta göndermez; yalnızca analiz ve yanıt taslağı üretir.
"""

from __future__ import annotations

import os
import secrets

from fastapi import Depends, FastAPI, HTTPException, Request

from shared.llm import LLMClient, LLMError, get_llm

from .analyze import analyze_email
from .schemas import AnalyzeRequest, AnalyzeResponse


def create_app(api_token: str | None = None, llm: LLMClient | None = None) -> FastAPI:
    token = api_token if api_token is not None else os.environ.get("API_TOKEN", "")
    if not token:
        raise RuntimeError("API_TOKEN tanımlı olmalı (bkz. .env.example).")
    llm_client = llm or get_llm()
    app = FastAPI(title="Marmara Gıda — E-posta Analiz Servisi", version="0.4.0")

    def auth(request: Request) -> None:
        header = request.headers.get("authorization", "")
        supplied = header[7:].strip() if header.lower().startswith("bearer ") else ""
        if not supplied or not secrets.compare_digest(supplied, token):
            raise HTTPException(401, "Geçersiz veya eksik token", headers={"WWW-Authenticate": "Bearer"})

    @app.get("/health")
    def health():
        return {"status": "ok", "llm_provider": llm_client.name, "sends_email": False}

    @app.post("/analyze", response_model=AnalyzeResponse, dependencies=[Depends(auth)])
    def analyze(req: AnalyzeRequest) -> AnalyzeResponse:
        try:
            return analyze_email(req, llm_client)
        except LLMError as exc:
            raise HTTPException(502, f"LLM hatası: {exc}") from exc

    return app
