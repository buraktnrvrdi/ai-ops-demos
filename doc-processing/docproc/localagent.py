"""E-posta servisini HTTP olmadan, aynı konteynerde doğrudan çağıran küçük istemci.

``EmailAgentClient`` ile aynı arayüzü (``process_email``, ``link_attachment``, ``health``) sunar. Örnek veri
yüklemesi için kullanılır; çünkü HTTP uçları kötüye kullanıma karşı hız sınırlıdır ve 60 örnek e-postayı art
arda göndermek bu sınıra takılırdı. Örnek veri her zaman **mock** sağlayıcıyla analiz edilir: açılışta
veya düğmeye her basıldığında gerçek model kotası harcanmaz.
"""

from __future__ import annotations

from emailagent import service as email_service
from emailagent.db import EmailLog, make_session_factory
from emailagent.schemas import (
    AttachmentResult,
    KnowledgeIn,
    ProcessRequest,
    StyleSampleIn,
    StyleSettingsIn,
)
from emailagent.settings import EmailSettings
from shared.llm import LLMClient, get_llm

from .integrations import with_company


class InProcessEmailAgent:
    def __init__(self, settings: EmailSettings | None = None, llm: LLMClient | None = None):
        self._settings = settings or EmailSettings.from_env()
        self._llm = llm or get_llm("mock")
        _, self._sessions = make_session_factory(self._settings.database_url)
        self.company_source = None

    def health(self) -> dict:
        return {"status": "ok", "llm_provider": self._llm.name}

    def process_email(self, payload: dict) -> dict:
        with self._sessions() as session:
            result = email_service.process_email(
                session,
                ProcessRequest(**with_company(self.company_source, payload)),
                self._llm,
                self._settings.draft_dir,
            )
        return result.model_dump()

    def knowledge_list(self) -> list[dict]:
        with self._sessions() as session:
            return email_service.list_knowledge(session)

    def knowledge_add(self, payload: dict) -> dict:
        with self._sessions() as session:
            return email_service.save_knowledge(session, KnowledgeIn(**payload))

    def knowledge_update(self, item_id: int, payload: dict) -> dict:
        with self._sessions() as session:
            return email_service.save_knowledge(session, KnowledgeIn(**payload), item_id)

    def knowledge_delete(self, item_id: int) -> dict:
        with self._sessions() as session:
            if not email_service.delete_knowledge(session, item_id):
                raise LookupError(f"Madde bulunamadı: {item_id}")
            return {"deleted": item_id}

    def add_style_sample(self, payload: dict) -> dict:
        with self._sessions() as session:
            return email_service.add_style_sample(session, StyleSampleIn(**payload))

    def style_profile(self, owner: str, to: str | None = None) -> dict:
        with self._sessions() as session:
            return email_service.style_profile(session, owner.strip().lower(), to).as_dict()

    def style_overview(self) -> dict:
        with self._sessions() as session:
            return email_service.style_overview(session)

    def style_settings(self, payload: dict) -> dict:
        with self._sessions() as session:
            row = email_service.save_style_settings(session, StyleSettingsIn(**payload))
            return {"owner": row.owner, "enabled": row.enabled}

    def delete_style(self, owner: str) -> dict:
        with self._sessions() as session:
            return {"deleted": email_service.delete_style_samples(session, owner)}

    def link_attachment(self, email_id: int, payload: dict) -> dict:
        with self._sessions() as session:
            email = session.get(EmailLog, email_id)
            if email is None:
                raise LookupError(f"E-posta kaydı bulunamadı: {email_id}")
            link = email_service.link_attachment(session, email, AttachmentResult(**payload))
            return {"id": link.id, "email_id": email_id, "document_id": link.document_id}
