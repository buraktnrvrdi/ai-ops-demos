# ai-ops-demos

Uluslararası ticaret / FMCG / lojistik operasyonları için iki **çalışan** yapay zekâ ve otomasyon demosu: ticari evrakları okuyup doğrulayan bir işleme hattı ve gelen e-postaları n8n ile sınıflandırıp yanıt taslağı hazırlayan bir ajan. Tüm veriler sentetiktir; "Marmara Gıda İthalat A.Ş." ve tedarikçileri uydurmadır.

![Evrak inceleme ekranı](docs/ekran-goruntuleri/02-inceleme-ekrani.png)

## Problem → Çözüm → Sonuç

| | |
|---|---|
| **Problem** | İthalat/ihracat ekipleri her gün onlarca fatura, packing list ve e-postayı elle okuyup sisteme giriyor. Toplamı tutmayan faturalar, mükerrer belgeler ve acil müşteri e-postaları geç fark ediliyor. |
| **Çözüm** | **(1) Evrak işleme:** PDF → LLM ile alan bazında değer + güven → kural tabanlı doğrulama → şüpheli belgeler insan onayına → SQL ve Excel. **(2) E-posta ajanı:** n8n gelen kutusunu her dakika kontrol eder; her e-posta için kategori, öncelik, özet ve gönderenin dilinde **taslak** yanıt üretilir; PDF ekleri evrak işlemeye gider; her akşam günlük özet hazırlanır. Sistem müşteriye hiçbir e-posta göndermez. |
| **Sonuç** | 30 sentetik belgede **0 hatalı otomatik onay**: yanlış toplamlı, eksik alanlı, mükerrer ve taranmış 11 kusurlu belgenin tamamı incelemeye düştü, belgelerin %53'ü (16/30) insan eli değmeden geçti. 60 e-postanın tamamı n8n ile uçtan uca işlendi; spam olmayan 54'ü için taslak hazırlandı, 4 PDF eki otomatik olarak evrak işlemeye aktarıldı. |

> **Ölçümler hakkında dürüst not:** Sayılar `LLM_PROVIDER=mock` ile, yani API anahtarı olmadan çalışan sezgisel bir ayrıştırıcıyla ölçüldü. Bunlar doğrulama kurallarının ve inceleme kuyruğunun işe yaradığını gösterir, **gerçek bir LLM'in doğruluğunu göstermez**. E-posta sınıflandırma doğruluğu (%98,3) iyimserdir, çünkü anahtar kelimeler bu veri setine bakılarak yazıldı. Gerçek model için: `.env` içinde `LLM_PROVIDER=openai` + anahtar, ardından `make eval`. Ayrıntılar: [doc-processing/EVAL.md](doc-processing/EVAL.md), [email-agent/EVAL.md](email-agent/EVAL.md).

| Ölçüt (mock, sentetik veri) | Evrak işleme | E-posta ajanı |
|---|---|---|
| Alan / kategori doğruluğu | %89,8 alan (1411/1572) | %98,3 kategori (59/60) |
| Otomatik geçen / insana giden | 16/30 otomatik geçti | 10/60 insana yönlendirildi |
| Kritik hata | **0** hatalı otomatik onay | 0 spam taslağı; zor e-postaların 8/9'u insana gitti |

## Mimari

```mermaid
flowchart LR
    subgraph Mailpit[Mailpit · yerel test e-posta sunucusu]
        IN[Gelen kutusu]
    end
    subgraph N8N[n8n akışları]
        T[01 Triyaj<br/>her dakika]
        A[03 PDF eki]
        D[02 Günlük özet<br/>18:00]
        H[04 Hata akışı]
    end
    subgraph EA[email-agent servisi]
        MASK[Kişisel veri maskeleme] --> AN[LLM analizi] --> G[Taslak güvenlik ağı]
        G --> DBE[(email_log · drafts)]
        G --> EML[.eml taslak<br/>gönderilmez]
    end
    subgraph DP[doc-processing servisi]
        EX[Metin / görüntü çıkarımı] --> VA[Kural tabanlı doğrulama] --> RQ{Güven ≥ 0,80<br/>ve sorun yok?}
        RQ -->|evet| OK[Otomatik onay]
        RQ -->|hayır| UI[İnceleme ekranı<br/>insan onayı]
        OK --> DBD[(documents · line_items · audit_log)]
        UI --> DBD
        DBD --> XL[Excel / CSV]
    end
    IN --> T --> MASK
    T --> A -->|PDF| EX
    A -->|sonuç| DBE
    D --> DBE
    D -->|HTML rapor| IN
    H --> DBE
    LLM[(shared/llm.py<br/>openai · anthropic · mock)] -.-> AN
    LLM -.-> EX
```

## Ekran görüntüleri

Kullanıcı her şeyi **tek adresten** yönetir: http://localhost:8000 (Operasyon Paneli). Mailpit ve n8n arka planda çalışır.

| | |
|---|---|
| ![Genel bakış](docs/ekran-goruntuleri/00-genel-bakis.png) **Genel bakış** — inceleme bekleyen belgeler ve acil e-postalar tek sayfada. | ![E-postalar](docs/ekran-goruntuleri/07-epostalar.png) **E-postalar** — her e-posta sınıflandırılmış, özetlenmiş; acil ve insan gerekenler işaretli. |
| ![E-posta ve yanıt taslağı](docs/ekran-goruntuleri/08-eposta-ve-yanit-taslagi.png) **E-posta ve yanıt taslağı** — analiz, bulunan bilgiler ve düzenlenebilir taslak; `[ONAY GEREKLİ]` alanları vurgulu, sistem göndermez. | ![İnceleme ekranı](docs/ekran-goruntuleri/02-inceleme-ekrani.png) **Belge inceleme** — toplamı tutmayan fatura; hatalı alanlar kırmızı, düzelt → onayla, her değişiklik denetim kaydına. |
| ![Günlük özet](docs/ekran-goruntuleri/06-gunluk-ozet-raporu.png) **Günlük özet** — kategori dağılımı, acil e-postalar, yanıt bekleyenler, önerilen aksiyonlar. | ![Sistem ve demo](docs/ekran-goruntuleri/09-sistem-ve-demo.png) **Sistem ve demo** — servis durumları ve tek tıkla 60 örnek e-posta gönderme. |

## Hızlı başlangıç

Gereksinimler: Docker Desktop. API anahtarı **gerekmez**.

```bash
cp .env.example .env    # isterseniz API_TOKEN'ı değiştirin
make up                 # her şeyi başlatır (ilk seferde imaj derlenir)
```

Sonra yalnızca **http://localhost:8000** adresini açın ve `.env` içindeki `API_TOKEN` ile giriş yapın (varsayılan `change-me`):

1. **Sistem ve demo** sekmesinde "60 örnek e-postayı gönder" düğmesine basın.
2. 1-3 dakika içinde **E-postalar** dolar; bir e-postayı açıp yanıt taslağını düzenleyip onaylayın.
3. E-postalardaki PDF faturalar **Belgeler** sekmesine düşer; hatalı olanları düzeltip onaylayın.
4. **Günlük özet** sekmesinde günün raporunu görün. Kapatmak için: `make down`.

Docker olmadan, sadece Python ile (yalnızca evrak işleme ve testler):

```bash
make setup      # .venv (Python 3.12) + bağımlılıklar
make demo       # 30 örnek PDF'i üretir ve işler
make run        # http://localhost:8000
make test       # tüm testler
make eval       # iki projenin değerlendirmesi -> EVAL.md dosyaları
```

## Depo yapısı

```
shared/             LLM istemcisi (OpenAI varsayılan, Anthropic, mock) ve kişisel veri maskeleme
doc-processing/     Proje 1: çıkarım, doğrulama, API, inceleme ekranı, Excel/CSV, değerlendirme
email-agent/        Proje 2: e-posta analiz servisi, n8n akışları (email-agent/n8n), değerlendirme
sample-data/        Sentetik veri üreticileri: 30 PDF + ground truth, 60 e-posta + etiketler
docs/               Ekran görüntüleri
tests/              Ortak kod testleri
Dockerfile, docker-compose.yml, Makefile, SECURITY.md
```

## Teknoloji

Python 3.12 · FastAPI · Pydantic v2 · SQLAlchemy 2 (SQLite / PostgreSQL uyumlu) · Jinja2 + Tailwind · pdfplumber + pypdfium2 · openpyxl · OpenAI (yapılandırılmış çıktı) / Anthropic · n8n · Mailpit · Docker · pytest · ruff · GitHub Actions

## Güvenlik ve insan onayı

Sistem hiçbir e-postayı göndermez; taslaklar insan onayı bekler. Kişisel veriler LLM'e gitmeden maskelenir, belge ve e-posta içeriği loglara yazılmaz, her evrak değişikliği denetim kaydına girer. Ayrıntılar ve bilinen sınırlar: [SECURITY.md](SECURITY.md).

## Bilinen sınırlar

- Gerçek bir LLM ile ölçüm yapılmadı; tüm sayılar mock moduna aittir.
- Veri setleri küçük ve sentetiktir (30 belge, 60 e-posta); gerçek dünya dağılımını temsil etmez.
- Mailpit'in IMAP desteği olmadığı için n8n gelen kutusunu Mailpit HTTP API'siyle okur; gerçek ortamda ilk düğüm IMAP/Gmail tetikleyicisiyle değiştirilir.
- Yetkilendirme tek bir paylaşımlı token'dır; çok kullanıcılı bir sistem değildir.

## Lisans

MIT
