<div align="center">

# Operasyon Paneli — Yapay Zekâ ile Evrak ve E-posta Otomasyonu

**Dış ticaret, FMCG ve lojistik ekipleri için iki çalışan yapay zekâ sistemi:**
ticari evrakları okuyup doğrulayan bir işleme hattı ve gelen e-postaları sınıflandırıp yanıt taslağı hazırlayan bir n8n ajanı.

![CI](https://github.com/buraktnrvrdi/ai-ops-demos/actions/workflows/ci.yml/badge.svg)
![Python](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white)
![n8n](https://img.shields.io/badge/n8n-EA4B71?logo=n8n&logoColor=white)
![Docker](https://img.shields.io/badge/Docker-2496ED?logo=docker&logoColor=white)
![Lisans](https://img.shields.io/badge/lisans-MIT-green)

</div>

![Genel bakış](docs/ekran-goruntuleri/00-genel-bakis.png)

> Tüm veriler sentetiktir. "Marmara Gıda İthalat A.Ş." ve tedarikçileri uydurmadır; vergi numaraları, IBAN'lar ve telefonlar kurgusaldır.

## Öne çıkanlar

- 📄 **Evrak işleme:** Fatura, packing list ve proforma PDF'lerinden alanlar yapay zekâyla çıkarılır, kurallarla kontrol edilir. Sorunsuz belgeler otomatik onaylanır, şüpheliler insana gider.
- ✉️ **E-posta ajanı:** Gelen kutusu her dakika taranır. Her e-posta sınıflandırılır, önceliklendirilir, özetlenir ve gönderenin dilinde yanıt taslağı hazırlanır. PDF ekleri otomatik olarak evrak işlemeye gider.
- 🧑‍💼 **İnsan onayı:** Sistem müşteriye **hiçbir e-posta göndermez**. Bilinmeyen fiyat/tarih uydurulmaz, `[ONAY GEREKLİ: fiyat]` olarak bırakılır.
- 🔒 **Gizlilik:** IBAN, telefon, T.C. kimlik no ve e-posta adresleri yapay zekâya gitmeden maskelenir. Her belge değişikliği denetim kaydına yazılır.
- 🖥️ **Tek panel:** Belgeler, e-postalar, yanıt taslakları, günlük rapor ve sistem durumu tek adreste: `http://localhost:8000`.
- 🧪 **Ölçülebilir:** Sentetik ground truth ile `make eval`; 195 test, GitHub Actions ile CI.

## Problem → Çözüm → Sonuç

| | |
|---|---|
| **Problem** | İthalat/ihracat ekipleri her gün onlarca fatura, packing list ve e-postayı elle okuyup sisteme giriyor. Toplamı tutmayan faturalar, mükerrer belgeler ve acil müşteri e-postaları geç fark ediliyor. |
| **Çözüm** | PDF → yapay zekâ ile alan bazında değer + güven → kural tabanlı doğrulama → şüpheli belgeler insan onayına → SQL ve Excel. Paralelde n8n gelen kutusunu tarar; her e-posta için kategori, öncelik, özet ve **taslak** yanıt üretilir; her akşam günlük rapor hazırlanır. |
| **Sonuç** | 30 sentetik belgede **0 hatalı otomatik onay**: yanlış toplamlı, eksik alanlı, mükerrer ve taranmış 11 kusurlu belgenin tamamı incelemeye düştü; belgelerin %53'ü (16/30) insan eli değmeden geçti. 60 e-postanın tamamı uçtan uca işlendi; spam olmayan 54'ü için taslak hazırlandı, 4 PDF eki otomatik olarak evrak işlemeye aktarıldı. |

| Ölçüt (mock mod, sentetik veri) | Evrak işleme | E-posta ajanı |
|---|---|---|
| Doğruluk | %89,8 alan (1411/1572) | %98,3 kategori (59/60) |
| Otomatik / insana giden | 16/30 otomatik geçti | 10/60 insana yönlendirildi |
| Kritik hata | **0** hatalı otomatik onay | 0 spam taslağı; zor e-postaların 8/9'u insana gitti |

> **Dürüst not:** Sayılar `LLM_PROVIDER=mock` ile, yani API anahtarı olmadan çalışan sezgisel bir ayrıştırıcıyla ölçüldü. Doğrulama kurallarının ve inceleme kuyruğunun işe yaradığını gösterirler, **gerçek bir LLM'in doğruluğunu göstermezler**. E-posta doğruluğu iyimserdir, çünkü anahtar kelimeler bu veri setine bakılarak yazıldı. Ayrıntılar: [doc-processing/EVAL.md](doc-processing/EVAL.md), [email-agent/EVAL.md](email-agent/EVAL.md).

## Ekran görüntüleri

<table>
<tr>
<td width="50%"><img src="docs/ekran-goruntuleri/07-epostalar.png" alt="E-postalar"><br><b>E-postalar</b> — her e-posta sınıflandırılmış ve özetlenmiş; acil ve insan gerekenler işaretli.</td>
<td width="50%"><img src="docs/ekran-goruntuleri/08-eposta-ve-yanit-taslagi.png" alt="E-posta ve yanıt taslağı"><br><b>Yanıt taslağı</b> — analiz, bulunan bilgiler ve düzenlenebilir taslak; sistem göndermez.</td>
</tr>
<tr>
<td><img src="docs/ekran-goruntuleri/02-inceleme-ekrani.png" alt="Belge inceleme"><br><b>Belge inceleme</b> — toplamı tutmayan fatura; hatalı alanlar kırmızı, düzelt → onayla.</td>
<td><img src="docs/ekran-goruntuleri/06-gunluk-ozet-raporu.png" alt="Günlük özet"><br><b>Günlük özet</b> — kategori dağılımı, acil e-postalar, yanıt bekleyenler, önerilen aksiyonlar.</td>
</tr>
<tr>
<td><img src="docs/ekran-goruntuleri/09-sistem-ve-demo.png" alt="Sistem ve demo"><br><b>Sistem ve demo</b> — servis durumları ve tek tıkla 60 örnek e-posta.</td>
<td><img src="docs/ekran-goruntuleri/00-genel-bakis.png" alt="Genel bakış"><br><b>Genel bakış</b> — önce bakılması gereken belgeler ve acil e-postalar.</td>
</tr>
</table>

## Hızlı başlangıç

Gereksinim: [Docker Desktop](https://www.docker.com/products/docker-desktop/). API anahtarı **gerekmez**.

```bash
git clone https://github.com/buraktnrvrdi/ai-ops-demos.git
cd ai-ops-demos
cp .env.example .env
make up
```

Ardından **http://localhost:8000** adresini açın ve `.env` içindeki `API_TOKEN` ile giriş yapın (varsayılan: `change-me`).

1. **Sistem ve demo** sekmesinde **"60 örnek e-postayı gönder"** düğmesine basın.
2. 1-3 dakika içinde **E-postalar** dolar. Bir e-postayı açın, yanıt taslağını düzenleyip onaylayın.
3. E-postalardaki PDF faturalar **Belgeler** sekmesine düşer. Hatalı olanları düzeltip onaylayın; Excel'e aktarın.
4. **Günlük özet** sekmesinde günün raporunu görün.

Kapatmak için: `make down`. Gerçek bir yapay zekâ modeli için `.env` içinde `LLM_PROVIDER=openai` ve `OPENAI_API_KEY` ayarlayın.

<details>
<summary><b>Docker olmadan (yalnızca Python)</b></summary>

```bash
make setup      # .venv (Python 3.12) + bağımlılıklar
make demo       # 30 örnek PDF'i üretir ve işler
make run        # http://localhost:8000 (e-posta sekmeleri için e-posta servisi de gerekir: make run-email)
make test       # tüm testler
make eval       # iki projenin değerlendirmesi -> EVAL.md dosyaları
```

</details>

## Nasıl çalışır?

```mermaid
flowchart LR
    subgraph Mailpit[Gelen kutusu · demoda Mailpit]
        IN[E-postalar]
    end
    subgraph N8N[n8n akışları]
        T[01 Triyaj<br/>her dakika]
        A[03 PDF eki]
        D[02 Günlük özet<br/>18:00]
        H[04 Hata akışı]
    end
    subgraph EA[E-posta servisi]
        MASK[Kişisel veri maskeleme] --> AN[LLM analizi] --> G[Taslak güvenlik ağı]
        G --> DBE[(e-posta kayıtları<br/>yanıt taslakları)]
    end
    subgraph DP[Evrak işleme]
        EX[Metin / görüntü çıkarımı] --> VA[Kural tabanlı doğrulama] --> RQ{Güven ≥ 0,80<br/>ve sorun yok?}
        RQ -->|evet| OK[Otomatik onay]
        RQ -->|hayır| UI[İnsan incelemesi]
        OK --> DBD[(belgeler · kalemler · denetim kaydı)]
        UI --> DBD
        DBD --> XL[Excel / CSV]
    end
    P[["Operasyon Paneli<br/>localhost:8000"]]
    IN --> T --> MASK
    T --> A -->|PDF| EX
    A -->|sonuç| DBE
    D --> DBE
    H --> DBE
    P --- DBD
    P --- DBE
    LLM[(LLM katmanı<br/>OpenAI · Anthropic · mock)] -.-> AN
    LLM -.-> EX
```

| Proje | Ne yapar | Ayrıntı |
|---|---|---|
| **Evrak işleme** | PDF → alanlar + güven → doğrulama (toplamlar, KDV, tarih, para birimi, HS kodu, mükerrer) → otomatik onay veya inceleme → SQL / Excel | [doc-processing/README.md](doc-processing/README.md) |
| **E-posta ajanı** | Gelen kutusu → maskeleme → kategori, öncelik, özet, varlıklar, taslak yanıt → kayıt → PDF ekleri evrak işlemeye → günlük rapor | [email-agent/README.md](email-agent/README.md) |

## Teknoloji

Python 3.12 · FastAPI · Pydantic v2 · SQLAlchemy 2 (SQLite / PostgreSQL uyumlu) · Jinja2 + Tailwind · pdfplumber · pypdfium2 · openpyxl · OpenAI (yapılandırılmış çıktı) / Anthropic · n8n · Mailpit · Docker Compose · pytest · ruff · GitHub Actions

## Depo yapısı

```
shared/             LLM istemcisi (OpenAI varsayılan, Anthropic, mock) ve kişisel veri maskeleme
doc-processing/     Evrak işleme + Operasyon Paneli (API, arayüz, Excel/CSV, değerlendirme)
email-agent/        E-posta analiz servisi, n8n akışları (email-agent/n8n), değerlendirme
sample-data/        Sentetik veri üreticileri: 30 PDF + ground truth, 60 e-posta + etiketler
docs/               Ekran görüntüleri
tests/              Ortak kod testleri
Dockerfile · docker-compose.yml · Makefile · SECURITY.md
```

## Güvenlik ve sınırlar

Sistem hiçbir e-postayı göndermez; taslaklar insan onayı bekler. Kişisel veriler yapay zekâya gitmeden maskelenir, belge ve e-posta içeriği loglara yazılmaz, her belge değişikliği denetim kaydına girer. Ayrıntılar: [SECURITY.md](SECURITY.md).

Bilinen sınırlar:

- Gerçek bir LLM ile ölçüm yapılmadı; tüm sayılar mock moduna aittir.
- Veri setleri küçük ve sentetiktir (30 belge, 60 e-posta).
- Demo gelen kutusu Mailpit'tir; gerçek ortamda n8n'in ilk düğümü IMAP/Gmail/Outlook tetikleyicisiyle değiştirilir.
- Tek paylaşımlı erişim şifresi vardır; kullanıcı hesapları ve roller yoktur.

## Lisans

MIT
