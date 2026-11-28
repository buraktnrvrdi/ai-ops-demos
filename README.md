# ai-ops-demos

Uluslararası ticaret / FMCG / lojistik operasyonları için iki **çalışan** yapay zekâ ve otomasyon demosu. Tüm veriler sentetiktir; "Marmara Gıda İthalat A.Ş." ve tedarikçileri uydurmadır.

> **Durum:** Aşama 5/6 tamamlandı. İki proje de uçtan uca çalışıyor: evrak işleme ve n8n ile e-posta ajanı. Son aşama: README cilası, SECURITY.md, ekran görüntüleri. Bkz. [doc-processing/README.md](doc-processing/README.md), [email-agent/README.md](email-agent/README.md).

## Problem → Çözüm → Sonuç

| | |
|---|---|
| **Problem** | İthalat/ihracat ekipleri her gün onlarca fatura, packing list ve e-postayı elle okuyup sisteme giriyor; hatalar geç fark ediliyor. |
| **Çözüm** | (1) Ticari evrakları okuyup yapılandıran, doğrulayan ve düşük güvenli alanları insana yönlendiren bir işleme hattı. (2) Gelen e-postaları sınıflandıran, özetleyen ve **taslak** yanıt hazırlayan bir n8n ajanı. Sistem hiçbir e-postayı kendi başına göndermez. |
| **Sonuç** | _Ölçülen sonuçlar ilgili aşamalar bittiğinde `EVAL.md` dosyalarından buraya taşınacak._ |

## Mimari

```mermaid
flowchart LR
    subgraph Mail[Mailpit]
        M[Gelen e-posta]
    end
    subgraph n8n[n8n akışları]
        T[Triyaj] --> D[Günlük özet]
        T --> A[Ek yönlendirici]
    end
    subgraph EA[email-agent servisi]
        AN["/analyze"]
    end
    subgraph DP[doc-processing servisi]
        EX[Çıkarım] --> VA[Doğrulama] --> RQ[İnceleme kuyruğu] --> DB[(SQL)] --> XL[Excel / CSV]
    end
    M --> T --> AN
    A -->|PDF| EX
    AN -->|yalnızca taslak| DR[Yanıt taslağı]
    LLM[(shared/llm.py<br/>openai | anthropic | mock)] -.-> AN
    LLM -.-> EX
```

## Depo yapısı

```
shared/          LLM istemcisi (OpenAI / Anthropic / mock) ve kişisel veri maskeleme
doc-processing/  Proje 1: evrak işleme (API, inceleme ekranı, değerlendirme)
email-agent/     Proje 2: e-posta analiz servisi + n8n akışları (email-agent/n8n)
sample-data/     Sentetik faturalar, packing list'ler, e-postalar
tests/           Ortak kod testleri
```

## Hızlı başlangıç

```bash
make setup   # .venv oluşturur (Python 3.12), bağımlılıkları kurar, .env.example dosyasını .env olarak kopyalar
make test    # pytest
make lint    # ruff
make demo    # Proje 1: örnekleri üretir ve işler; ardından `make run` -> http://localhost:8000
make eval    # iki projenin değerlendirmesi -> doc-processing/EVAL.md, email-agent/EVAL.md
```

Uçtan uca (Docker: Mailpit + n8n + iki servis):

```bash
make up            # http://localhost:8025 Mailpit, :5678 n8n, :8000 evrak işleme, :8001 e-posta servisi
make n8n-import    # akışları içe aktarır ve aktif eder
make seed-mail     # 60 örnek e-postayı Mailpit'e gönderir; n8n her dakika işler
```

`LLM_PROVIDER=mock` (varsayılan) API anahtarı gerektirmez. Gerçek bir model için `.env` içinde `LLM_PROVIDER=openai` veya `anthropic` ile ilgili anahtarı ayarlayın.

Mock çıktısı yalnızca işleme hattının mantığını çalıştırır; gerçek model doğruluğu hakkında hiçbir şey söylemez. Değerlendirme raporları her sayının hangi sağlayıcıyla üretildiğini belirtir.

## Lisans

MIT
