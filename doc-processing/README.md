# doc-processing — Ticari Evrak İşleme

**Problem:** Fatura, packing list ve proforma PDF'lerini elle okuyup sisteme girmek yavaş ve hataya açık.
**Çözüm:** PDF → metin (taramaysa görüntü + vision destekli LLM) → alan bazında `value + confidence` → kural tabanlı doğrulama → düşük güvenli veya hatalı belgeler **İnceleme Kuyruğu**'na → insan onayı → SQL → Excel/CSV.
**Sonuç:** Gerçek model (Gemini) ile 30 sentetik belgede alan doğruluğu %99,9 ve 0 hatalı otomatik onay; yanlış toplamlı, eksik alanlı, mükerrer ve taranmış belgelerin tamamı incelemeye düştü. İlk ölçümde bulunan 3 sessiz hata kaynak-doğrulama kontrolleriyle kapatıldı (aynı veri setinde ölçüldü, bkz. ana README). Ayrıntı: [EVAL.md](EVAL.md).

![İnceleme ekranı](../docs/ekran-goruntuleri/02-inceleme-ekrani.png)

## Çalıştırma

```bash
make setup     # sanal ortam + bağımlılıklar + .env
make demo      # 30 sentetik PDF üretir, işler, demo veritabanını doldurur
make run       # http://localhost:8000  (.env içindeki API_TOKEN ile giriş yapın)
make eval      # ground truth ile doğruluk ölçümü -> doc-processing/EVAL.md
make test
```

`LLM_PROVIDER=mock` (varsayılan) anahtar gerektirmez. Gerçek model için `.env` içinde `LLM_PROVIDER=openai`, `anthropic`, `gemini` (ücretsiz katman) veya `ollama` (yerel) ve ilgili anahtarı ayarlayın. `make demo` demo veritabanını sıfırlar.

## İşleme hattı

1. **Çıkarım** — `pdfplumber` ile metin katmanı okunur; katman yoksa (tarama) sayfalar görüntüye çevrilip vision destekli modele gönderilir. LLM her alan için `value` + `confidence` döndürmek zorundadır (katı JSON şeması).
2. **Doğrulama** (`validation.py`) — kalem toplamları, ara toplam, ara toplam + KDV = genel toplam, KDV oranı makullüğü, ISO tarih / para birimi, Incoterms, HS kodu biçimi, belge türüne göre zorunlu alanlar, mükerrer (belge no + satıcı). Başarısız kural alanın güvenini 0,4 ile sınırlar; böylece kendinden emin ama yanlış bir model bile incelemeye düşer.
3. **Karar** — herhangi bir sorun veya güveni 0,80'in altında alan varsa `pending_review`; yoksa `auto_approved`.
4. **İnceleme** — bir insan alanları düzeltir, onaylar veya reddeder. Her değişiklik `audit_log` tablosuna yazılır (kim, ne zaman, hangi alan, eski → yeni).
5. **Dışa aktarma** — onaylı ve otomatik onaylı belgeler SQL tablolarına (`documents`, `line_items`), Excel'e (`Belgeler`, `Kalemler`, `İnceleme Gerekenler`) ve CSV'ye aktarılır.

## API

`/health` dışındaki tüm uç noktalar `Authorization: Bearer <API_TOKEN>` ister (inceleme ekranı aynı token'ı HttpOnly, SameSite=Strict çerezle kullanır). İsteğe bağlı `X-Actor` başlığı denetim kaydına yazılacak adı belirler.

| Yöntem | Yol | Amaç |
|---|---|---|
| POST | `/documents` | PDF yükle (en fazla 10 MB) ve işle |
| GET | `/documents?status=` | liste (önce bekleyenler, en düşük güvenli başta) |
| GET | `/documents/{id}` | ayrıntı: değerler, güvenler, sorunlar |
| GET | `/documents/{id}/pdf`, `/documents/{id}/preview.png`, `/documents/{id}/audit` | özgün dosya, ilk sayfa önizlemesi, denetim kaydı |
| PATCH | `/documents/{id}/fields` | `{"changes": {"subtotal": "1234.50", "items[0].unit": "kg"}}`, yeniden doğrular |
| POST | `/documents/{id}/approve`, `/reject` | insan kararı (yalnızca `pending_review` durumundan) |
| GET | `/stats` | işlenen belge, otomatik onay oranı, ortalama süre, kuyruk boyutu |
| GET | `/export.xlsx`, `/export.csv` | dışa aktarma |
| POST | `/webhooks/document` | multipart `file` + isteğe bağlı `source_ref` (e-posta kimliği); n8n için |

## Prompt injection savunması

PDF güvenilmez veridir. Modele PDF'in metin katmanı değil, **sayfada görünen metin** verilir ([visible.py](docproc/visible.py)): beyaz renkli, `3` puntodan küçük veya sayfa dışındaki karakterler atılır ve gizli metin bulunan belge `hidden_text` nedeniyle insan incelemesine düşer. Modele hitap eden talimatlar ([shared/injection.py](../shared/injection.py)) temizlenir ve belge `possible_injection` ile işaretlenir; çıkarılan tutarlar belgenin metninde geçmiyorsa `not_in_source` ile insana gider. Ölçüm: `make eval-doc-injection` (sonuç: [INJECTION_EVAL.md](INJECTION_EVAL.md)); mock ile sessiz bozulma %30,8 → %0, ama mock talimat izlemediği için talimat izleyen gerçek bir modelin davranışı henüz ölçülmedi.

## Notlar ve sınırlar

- Elektronik tablo çıktılarında `= + - @` ile başlayan hücrelerin başına `'` eklenir (formül enjeksiyonu koruması).
- Yüklenen dosyalar rastgele adlarla saklanır; özgün dosya adı temizlenir ve yalnızca etiket olarak tutulur.
- Loglar kişisel veri maskeleme filtresinden geçer; belge metni hiçbir zaman log veya hata mesajına yazılmaz.
- Yetkilendirme tek bir paylaşımlı token'dır: demo için yeterli, çok kullanıcılı bir sistem değildir.
- Mock "LLM" bir regex sezgiselidir: taramaları okuyamaz ve model kalitesi ölçütü değildir.
