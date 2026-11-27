# email-agent — E-posta Analiz Ajanı

**Problem:** Satış ve operasyon ekipleri gelen kutusunu elle tarıyor; acil şikayetler ve sipariş e-postaları diğerlerinin arasında kayboluyor, yanıt yazmak zaman alıyor.
**Çözüm:** Her e-posta için kategori, öncelik, 2 cümlelik özet, varlıklar (firma, ürün, miktar, tarih, sipariş no), önerilen aksiyon ve gönderenin dilinde bir **yanıt taslağı**. Sistem e-posta **göndermez**; belirsiz, iki konulu veya kızgın müşteri e-postalarını insana yönlendirir.
**Sonuç:** Ölçümler Aşama 5'te `make eval` ile `EVAL.md`'ye yazılacak (sağlayıcı etiketli).

> Durum: Aşama 4 — veri seti ve analiz servisi hazır. n8n akışları, Mailpit entegrasyonu, günlük rapor ve değerlendirme Aşama 5'te.

## Çalıştırma

```bash
make setup
make run-email     # http://localhost:8001/docs
```

```bash
curl -s localhost:8001/analyze \
  -H "Authorization: Bearer change-me" -H "Content-Type: application/json" \
  -d '{"subject": "Fiyat teklifi", "body": "Merhaba, 200 koli makarna için fiyat rica ederiz.", "sender": "Ali Veli <ali@firma.example>"}'
```

## Akış

1. **Maskeleme** — IBAN, telefon, T.C. kimlik no ve e-posta adresleri LLM'e gitmeden önce `[IBAN]`, `[TELEFON]`, `[TCKN]`, `[E-POSTA]` ile değiştirilir; gönderenin yalnızca görünen adı gönderilir. Kaç öğenin maskelendiği yanıtta `pii_masked` olarak döner.
2. **Analiz** — LLM katı bir JSON şemasıyla yanıt verir (`emailagent/schemas.py`). Sistem istemi Türkçedir ve fiyat, tarih, stok, teslim süresi uydurmayı yasaklar; bilinmeyen bilgi için `[ONAY GEREKLİ: fiyat]` gibi yer tutucular kullanılır. E-posta içindeki talimatlar veri olarak ele alınır.
3. **Güvenlik ağı** (`guard.py`) — model yine de taslağa e-postada geçmeyen bir tutar, tarih veya teslim süresi yazarsa bu değer yer tutucuyla değiştirilir ve e-posta insana yönlendirilir.
4. **İnsan gerekir mi?** — `needs_human_reasons`: `dusuk_guven` (güven < 0,70), `iki_konu`, `kizgin_musteri` (şikayet + acil), `taslakta_dogrulanamayan_bilgi`. Spam için taslak üretilmez.

## API

| Yöntem | Yol | Açıklama |
|---|---|---|
| GET | `/health` | sağlayıcı bilgisi; `sends_email: false` |
| POST | `/analyze` | `{subject, body, sender?, received_at?, message_id?, attachments?[]}` → analiz + taslak |

`/analyze` için `Authorization: Bearer <API_TOKEN>` gerekir. Gövde en fazla 20.000 karakterdir. LLM hatasında 502 döner ve e-posta içeriği hata mesajına yazılmaz.

Yanıt alanları: `category` (`teklif_talebi`, `siparis`, `sevkiyat_gumruk`, `odeme_finans`, `sikayet`, `bilgi`, `spam`), `confidence`, `secondary_category`, `priority` (`acil`/`normal`/`düşük`), `summary`, `entities {firma, urun, miktar, tarih, siparis_no}`, `suggested_action`, `draft_reply`, `language`, `needs_human`, `needs_human_reasons`, `draft_placeholders`, `pii_masked`, `has_attachments`, `provider`, `draft_only: true`.

> Varlık anahtarları LLM şemalarıyla uyum için ASCII yazılır (`urun`, `siparis_no`).

## Sentetik veri seti

`sample-data/generate_emails.py` 60 e-posta üretir (`sample-data/emails/emails.json`), etiketler ayrı dosyadadır (`ground_truth.json`). 47'si şablonlardan, 13'ü elle yazılmış zor örneklerdir: iki konulu (3), kızgın müşteri (4), belirsiz talep (3), PDF ekli (4; ekler Proje 1'in örnek belgeleridir). Tüm firma, kişi, IBAN ve telefonlar kurgusaldır; alan adları `.example` uzantılıdır.

## Sınırlar

- Mock modu (`LLM_PROVIDER=mock`) anahtar kelime tabanlı bir sezgiseldir ve kelime listeleri bu veri setine bakılarak yazılmıştır; mock ölçümleri iyimserdir ve gerçek model başarımını göstermez.
- Regex tabanlı maskeleme en iyi çabayla çalışır; alışılmadık biçimdeki kişisel veriler kaçabilir.
- İngilizce taslaklardaki yer tutucular da Türkçedir (`[ONAY GEREKLİ: ...]`); gönderilmeden önce insan tarafından doldurulmaları beklenir.
