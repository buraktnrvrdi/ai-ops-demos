# email-agent — n8n ile E-posta Analiz Ajanı

**Problem:** Satış ve operasyon ekipleri gelen kutusunu elle tarıyor; acil şikayetler ve sipariş e-postaları diğerlerinin arasında kayboluyor, yanıt yazmak zaman alıyor, ekli faturalar ayrıca elle sisteme giriliyor.
**Çözüm:** n8n gelen kutusunu her dakika kontrol eder; yardımcı servis her e-posta için kategori, öncelik, 2 cümlelik özet, varlıklar ve gönderenin dilinde bir **yanıt taslağı** üretir, kaydeder; PDF ekleri Proje 1'e (evrak işleme) gider; her akşam 18:00'de günlük özet hazırlanır. Sistem müşteriye **hiçbir e-posta göndermez**.
**Sonuç:** 60 e-postanın tamamı n8n ile uçtan uca işlendi; spam olmayan 54'ü için taslak hazırlandı, 4 PDF eki evrak işlemeye aktarıldı, zor e-postaların 8/9'u insana yönlendirildi. Ölçümler [EVAL.md](EVAL.md)'de: gerçek model (Gemini) ile 60 sentetik e-postanın 60'ında kategori doğru, öncelik doğruluğu %83,3; küçük ve sentetik bir set olduğu için gerçek gelen kutusunda daha düşük beklenir.

![Günlük özet raporu](../docs/ekran-goruntuleri/06-gunluk-ozet-raporu.png)

## Uçtan uca çalıştırma (Docker)

```bash
make up     # mailpit + n8n + doc-processing + email-agent; n8n akışları açılışta otomatik yüklenir
```

Ardından yalnızca **http://localhost:8000** (Operasyon Paneli) kullanılır: **Sistem ve demo** sekmesindeki **Örnek e-postaları yükle** düğmesiyle 60 örnek e-postayı gönderin, 1-3 dakika sonra **E-postalar** sekmesinde analizleri ve yanıt taslaklarını görün; taslakları orada düzenleyip onaylayın. PDF ekleri **Belgeler** sekmesine düşer, günlük rapor **Günlük özet** sekmesindedir.

Panel e-posta verisini bu servisin API'sinden okur (`GET /emails`, `GET /emails/{id}`, `PATCH /emails/{id}/draft`, `POST /emails/{id}/draft/status`, `GET /stats`, `GET /digest`). Terminalden denemek isteyenler için `make seed-mail` ve `make n8n-digest` de çalışır. Taslaklar ayrıca `data/taslaklar/*.eml`, günlük raporlar `data/raporlar/` altında birikir.

n8n arayüzü (http://localhost:5678) yalnızca akışları görmek/düzenlemek için gerekir; ilk açılışta yerel bir sahip hesabı oluşturmanızı ister.

## n8n akışları (`email-agent/n8n/`)

| Dosya | Tetikleyici | Ne yapar |
|---|---|---|
| `01-email-triage.json` | her dakika / elle | Mailpit'ten okunmamış e-postaları alır (şirket içi adresler hariç) → `POST /emails/process` → okundu işaretler → PDF eki varsa 03'ü çağırır |
| `02-daily-digest.json` | her gün 18:00 / elle | `GET /digest` → HTML raporu `/raporlar`'a yazar → Mailpit'e bırakır |
| `03-attachment-to-doc-processing.json` | webhook `POST /webhook/ek-isleme` | PDF eklerini indirir → Proje 1 `POST /webhooks/document` → sonucu `POST /emails/{id}/attachments` ile e-posta kaydına bağlar |
| `04-error-handler.json` | hata tetikleyicisi | 01–03'teki hataları `POST /errors` ile kaydeder; günlük özette hata sayısı görünür |

Düğüm adları Türkçedir. Akışlar `build_workflows.py` ile üretilir (`make n8n-build`); servis token'ı akışlara gömülmez, n8n konteynerindeki `API_TOKEN` ortam değişkeninden okunur. Mailpit'in IMAP desteği olmadığı için gelen kutusu Mailpit HTTP API'siyle okunur; gerçek ortamda ilk düğüm n8n'in IMAP veya Gmail tetikleyicisiyle değiştirilir.

## Servis

1. **Maskeleme** — IBAN, telefon, T.C. kimlik no ve e-posta adresleri LLM'e gitmeden önce `[IBAN]`, `[TELEFON]`, `[TCKN]`, `[E-POSTA]` ile değiştirilir; gönderenin yalnızca görünen adı gönderilir.
2. **Analiz** — LLM katı bir JSON şemasıyla yanıt verir. Türkçe sistem istemi fiyat, tarih, stok ve teslim süresi uydurmayı yasaklar; bilinmeyen bilgi için `[ONAY GEREKLİ: fiyat]` gibi yer tutucular kullanılır.
3. **Güvenlik ağı** — model yine de taslağa e-postada geçmeyen bir tutar, tarih veya teslim süresi yazarsa değer yer tutucuyla değiştirilir ve e-posta insana yönlendirilir.
4. **Kayıt** — analiz `email_log` tablosuna, taslak `drafts` tablosuna ve `.eml` dosyasına yazılır (`X-Taslak` başlıklı, gönderilmez). E-posta gövdesi saklanmaz. Aynı `message_id` ikinci kez işlenmez.
5. **İnsan gerekir mi?** — `dusuk_guven` (güven < 0,70), `iki_konu`, `kizgin_musteri` (şikayet + acil), `taslakta_dogrulanamayan_bilgi`. Spam için taslak üretilmez.

| Yöntem | Yol | Açıklama |
|---|---|---|
| GET | `/health` | sağlayıcı; `sends_email: false` |
| POST | `/analyze` | yalnızca analiz (kayıt yok) |
| POST | `/emails/process` | analiz + kayıt + `.eml` taslak; `{message_id, subject, body, sender?, received_at?, attachments?[], mailpit_id?}` |
| POST | `/emails/{id}/attachments` | PDF ekinin evrak işleme sonucunu bağlar |
| POST | `/errors` | n8n hata kaydı |
| GET | `/emails?tarih=&kategori=&oncelik=&insan=` | e-postalar (tarih verilmezse en yeniler) |
| GET | `/emails/{id}` | analiz, varlıklar, taslak, ekler |
| PATCH | `/emails/{id}/draft` | insanın taslak düzeltmesi (`.eml` yeniden yazılır) |
| POST | `/emails/{id}/draft/status` | `taslak` / `onaylandi` (gönderime hazır; sistem yine göndermez) |
| GET | `/stats` | sayılar: acil, insan gereken, onay bekleyen taslak |
| GET | `/digest?tarih=`, `/digest.html?tarih=` | günlük özet (JSON + HTML) |

`/health` dışındaki uçlar `Authorization: Bearer <API_TOKEN>` ister. Tarihler Türkiye saatine göre gruplanır, veritabanına UTC yazılır.

Yerelde Docker olmadan: `make run-email` (http://localhost:8001/docs).

## Sentetik veri seti

`sample-data/generate_emails.py` 60 e-posta üretir (`sample-data/emails/emails.json`); etiketler ayrı dosyadadır (`ground_truth.json`). 47'si şablonlardan, 13'ü elle yazılmış zor örneklerdir: iki konulu (3), kızgın müşteri (4), belirsiz talep (3), PDF ekli (4; ekler Proje 1'in örnek belgeleridir). Tüm firma, kişi, IBAN ve telefonlar kurgusaldır; alan adları `.example` uzantılıdır.

## Sınırlar

- Mock modu (`LLM_PROVIDER=mock`) anahtar kelime tabanlı bir sezgiseldir ve kelime listeleri bu veri setine bakılarak yazılmıştır; mock ölçümleri iyimserdir. `EVAL.md` her zaman son çalıştırılan sağlayıcının sonucunu gösterir (başlıkta yazar).
- Regex tabanlı maskeleme en iyi çabayla çalışır; alışılmadık biçimdeki kişisel veriler kaçabilir.
- İngilizce taslaklardaki yer tutucular da Türkçedir (`[ONAY GEREKLİ: ...]`); gönderilmeden önce insanın doldurması beklenir.
- Triyaj akışı dakikada en fazla 25 e-posta işler; yoğun gelen kutusu için aralık veya limit artırılmalıdır.
- Aynı belge numarasıyla gelen ekler, Proje 1'de daha önce işlenmişse mükerrer olarak incelemeye düşer (beklenen davranış).

## Bilgi tabanı (RAG)

`email-agent/knowledge/` altındaki politika dokümanları (iade, ödeme, teslimat, gümrük, fiyat, sertifika; sentetik) `## N. Başlık` bölümlerine ayrılır. Her e-posta için maskelenmiş metinle hibrit arama yapılır (BM25 + embedding, RRF), en iyi 3 parça modele verilir ve yanıt kaynak kimliklerini (`iade-ve-hasar#1`) döndürür. Yalnızca gerçekten getirilen parçalara atıf geçerlidir; atıfsız bilgi tabanı rakamı taslakta `[ONAY GEREKLİ]`'ya çevrilir.

- Embedding yalnızca `LLM_PROVIDER=gemini|openai` iken kullanılır (sonuçlar `data/rag-cache/` altında önbelleklenir); mock/anthropic modunda ve embedding hata verdiğinde arama yalnızca anahtar kelimeyle çalışır.
- Kapatmak için `RAG_ENABLED=0`; farklı doküman klasörü için `KNOWLEDGE_DIR`.
- Taslağın dayandığı parçalar (`id`, başlık, metin) `email_log.sources_json` içinde saklanır, API'de `kaynaklar` / `kaynak_sayisi` olarak döner ve panelde gösterilir. Mevcut veritabanlarına sütun açılışta otomatik eklenir.
- Ölçüm: `make eval-rag` (sonuç: [RAG_EVAL.md](RAG_EVAL.md)).

## Prompt injection savunması

E-posta güvenilmez veridir. Konu, gövde, gönderen adı ve ek adındaki modele hitap eden talimatlar ([injection.py](emailagent/injection.py)) model görmeden çıkarılır; sahte `===` ayraçları ve sahte bilgi tabanı blokları etkisizleştirilir; fiyat ve süreler yalnızca atıf yapılan politika parçalarında aranır (müşterinin yazdığı rakam şirket taahhüdü değildir); şüpheli e-posta `olasi_prompt_injection` nedeniyle insana yönlendirilir. Ölçüm: `make eval-injection` (sonuç: [INJECTION_EVAL.md](INJECTION_EVAL.md)); 24 saldırıda başarı oranı %16,7 → %4,2, küçük ve aynı sette ölçülmüş bir sonuçtur.

### Görülmemiş saldırı sınıfları (v2) ve HTML

Savunma, Unicode gizleme (sıfır genişlikli/Kiril benzeri/tam genişlik/tag karakterleri/bidi), kodlama (base64/hex/ROT13/ters yazı), yerleşim hileleri, çok dilli talimat ve sohbet şablonu belirteçlerine karşı genişletildi ([shared/injection.py](../shared/injection.py)). Analiz isteği isteğe bağlı `html` alanı alır ([htmltext.py](emailagent/htmltext.py)): varsa modele **HTML'in görünen metni** verilir (gizli öğeler atılır), düz metin ile HTML belirgin biçimde ayrışıyorsa e-posta `olasi_prompt_injection` ile insana işaretlenir. n8n tetikleyicisi artık `m.HTML`'i de gönderir. Ölçüm: `make eval-injection-v2` (LLM'siz, [INJECTION_V2_OFFLINE.md](INJECTION_V2_OFFLINE.md)); savunmasız kalan saldırı %91,2 → %8,8, kalan 3'ü anlamsal yeniden ifadeler (deterministik katman yakalayamaz).

## Maliyet ve token takibi

Sağlayıcı istemcileri ([shared/usage.py](../shared/usage.py)) her LLM çağrısının token sayısını ve süresini bildirir; analiz bunu e-postaya ekler (`usage`), `email_log.usage_json` içinde saklanır ve API'de `kullanim` (detay) ve `/stats` içindeki `llm` (toplam/ortalama) olarak döner. Mock sağlayıcı token bildirmez, bu durumda "ölçülmedi" gösterilir (uydurma sayı yok).

- Maliyet için fiyatı kendiniz girin: `LLM_PRICE_INPUT_PER_MTOK` ve `LLM_PRICE_OUTPUT_PER_MTOK` (USD / 1 milyon token, güncel fiyatı sağlayıcıdan alın). Girilmezse maliyet "—" olur; ücretsiz katmanda gerçek maliyet 0'dır, girilen fiyat "liste fiyatı eşdeğeri" demektir.
- Embedding çağrıları ve evrak işleme dahil değildir. `make eval-email` raporu, token ölçülebiliyorsa ortalama token satırını ekler.

## Hız sınırı ve günlük bütçe

`/analyze` ve `/emails/process` için IP başına dakikalık sınır (`RATE_LIMIT_PER_MINUTE`, varsayılan kapalı; n8n akışı etkilenmez), hatalı token kilidi (`LOGIN_FAILURES_PER_MINUTE`, varsayılan 10) ve günlük LLM çağrı/token bütçesi (`LLM_DAILY_CALL_LIMIT`, `LLM_DAILY_TOKEN_LIMIT`). Bütçe doluyken bu uçlar LLM'e hiç gitmeden `429` döner; `/health` bütçe durumunu gösterir. Ayrıntı ve sınırlar: ana README "Canlı demo güvenliği".
