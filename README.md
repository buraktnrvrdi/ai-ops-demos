# ai-ops-demos

Uluslararası ticaret / FMCG / lojistik operasyonları için iki **çalışan** yapay zekâ ve otomasyon demosu. Tüm veriler sentetiktir; "Marmara Gıda İthalat A.Ş." ve tedarikçileri uydurmadır.

> **Durum:** Aşama 3/6 tamamlandı (Proje 1: evrak işleme API, onay ekranı, dışa aktarma, eval). Proje 2 sonraki aşamalarda eklenecek. Bkz. [doc-processing/README.md](doc-processing/README.md).

## Problem → Çözüm → Sonuç

| | |
|---|---|
| **Problem** | İthalat/ihracat ekipleri her gün onlarca fatura, packing list ve e-postayı elle okuyup sisteme giriyor; hatalar geç fark ediliyor. |
| **Çözüm** | (1) Ticari evrakları okuyup yapılandıran, doğrulayan ve düşük güvenli alanları insana yönlendiren bir işleme hattı. (2) Gelen e-postaları sınıflandıran, özetleyen ve **taslak** yanıt hazırlayan bir n8n ajanı. Sistem hiçbir e-postayı kendi başına göndermez. |
| **Sonuç** | _Ölçülen sonuçlar ilgili aşamalar bittiğinde `EVAL.md` dosyalarından buraya taşınacak._ |

## Architecture

```mermaid
flowchart LR
    subgraph Mail[Mailpit]
        M[Incoming mail]
    end
    subgraph n8n[n8n workflows]
        T[Triage] --> D[Daily digest]
        T --> A[Attachment router]
    end
    subgraph EA[email-agent service]
        AN["/analyze"]
    end
    subgraph DP[doc-processing service]
        EX[Extract] --> VA[Validate] --> RQ[Review queue] --> DB[(SQL)] --> XL[Excel / CSV]
    end
    M --> T --> AN
    A -->|PDF| EX
    AN -->|draft only| DR[Draft reply]
    LLM[(shared/llm.py<br/>openai | anthropic | mock)] -.-> AN
    LLM -.-> EX
```

## Repository layout

```
shared/          LLM client (OpenAI / Anthropic / mock) and PII masking
doc-processing/  Project 1: document processing (API, review UI, eval)
email-agent/     Project 2 (stage 4-5)
sample-data/     Synthetic invoices, packing lists, e-mails
tests/           Tests for shared code
```

## Quick start

```bash
make setup   # creates .venv (Python 3.12) and installs dependencies, copies .env.example to .env
make test    # pytest
make lint    # ruff
make up      # starts n8n (http://localhost:5678) and Mailpit (http://localhost:8025)
make demo    # Project 1: generate samples, process them, then `make run` -> http://localhost:8000
```

`LLM_PROVIDER=mock` (default) needs no API key. Set `LLM_PROVIDER=openai` or `anthropic` plus the matching key in `.env` to use a real model.

Mock output only exercises the pipeline logic; it says nothing about real model accuracy. Evaluation reports will state which provider produced each number.

## License

MIT
