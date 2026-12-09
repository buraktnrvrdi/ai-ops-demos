# Güvenlik ve Veri Gizliliği

Bu depo bir portfolyo demosudur ve **yalnızca sentetik veri** içerir. Aşağıdaki ilkeler, aynı yapının gerçek ticari evrak ve e-posta trafiğine uygulanması düşünülerek tasarlanmıştır. Her maddenin yanında kodda nerede uygulandığı belirtilmiştir.

## 1. İnsan onayı ilkesi

- **Hiçbir sistem kendi başına e-posta göndermez.** E-posta servisi yanıtları yalnızca taslak olarak kaydeder (`drafts` tablosu ve `X-Taslak` başlıklı `.eml` dosyası). Serviste gönderme ucu yoktur; bunu bir test doğrular (`email-agent/tests/test_analyze.py`). n8n akışlarında e-posta gönderme düğümü yoktur; tek istisna, günlük raporun **yerel Mailpit test sunucusuna** şirket içi bir adrese bırakılmasıdır (`email-agent/tests/test_n8n_and_tools.py`).
- **Taslaklarda uydurma bilgi yoktur.** LLM'e fiyat, tarih, stok ve teslim süresi uydurmaması söylenir; bilinmeyen bilgi `[ONAY GEREKLİ: ...]` yer tutucusuyla bırakılır. Model buna uymasa bile `email-agent/emailagent/guard.py`, e-postada geçmeyen tutar, tarih ve süreleri taslaktan çıkarır ve e-postayı insana yönlendirir.
- **Belirsiz durumlar insana gider.** Düşük güven, iki konulu e-posta, kızgın müşteri (`needs_human`) ve doğrulama kuralını geçemeyen veya güveni 0,80'in altında kalan evrak alanları (`pending_review`) otomatik işlenmez.
- **Kendinden emin ama yanlış model de yakalanır.** Evrak işlemede başarısız olan her doğrulama kuralı ilgili alanın güvenini 0,4 ile sınırlar (`doc-processing/docproc/validation.py`). Değerlendirmede "hatalı otomatik onay" ayrıca ölçülür (`doc-processing/EVAL.md`).
- **Onaylanan belge dondurulur.** Onaylanmış veya reddedilmiş belgeler artık düzenlenemez (HTTP 409).

## 2. Kişisel veri ve veri minimizasyonu

- **LLM'e gitmeden maskeleme:** IBAN, telefon, T.C. kimlik numarası (sağlama toplamı kontrolüyle) ve e-posta adresleri `[IBAN]`, `[TELEFON]`, `[TCKN]`, `[E-POSTA]` ile değiştirilir (`shared/masking.py`). Gönderenin e-posta adresi LLM'e gönderilmez, yalnızca görünen adı gider. Kaç öğenin maskelendiği yanıtta `pii_masked` olarak döner.
- **Loglarda maskeleme:** Her iki servisin logları maskeleme filtresinden geçer. Belge ve e-posta içeriği log veya hata mesajlarına yazılmaz; LLM hatalarında yalnızca hata türü kaydedilir.
- **E-posta gövdesi saklanmaz.** Veritabanında yalnızca konu, gönderen, analiz sonucu ve yanıt taslağı tutulur. Gönderen adresi, taslağın alıcısı olabilmesi için saklanır.
- **Yüklenen dosyalar** rastgele adlarla saklanır; özgün dosya adı temizlenir ve yalnızca etiket olarak tutulur.
- **Bilinen sınır:** Maskeleme regex tabanlıdır ve en iyi çabayla çalışır. Alışılmadık biçimde yazılmış IBAN veya telefonlar, adres ve kişi adları maskelenmez. Gerçek veride bir NER modeli veya DLP servisiyle desteklenmelidir. Belgelerdeki vergi numaraları iş gereği maskelenmez.

## 3. Anahtar ve sır yönetimi

- Tüm sırlar `.env` dosyasındadır; depoda yalnızca `.env.example` bulunur ve `.env` `.gitignore`'dadır.
- `API_TOKEN` tanımlı değilse servisler **başlamaz**. Token karşılaştırması sabit zamanlıdır (`secrets.compare_digest`).
- n8n akışlarına token gömülmez; akışlar n8n konteynerindeki `API_TOKEN` ortam değişkenini okur. Dışa aktarılan JSON'larda sır olmadığını bir test doğrular.
- LLM anahtarları yalnızca ilgili sağlayıcı seçildiğinde okunur. `LLM_PROVIDER=mock` hiç anahtar gerektirmez.
- Gerçek ortamda: `.env` yerine bir sır yöneticisi (ör. Vault, AWS/GCP Secret Manager), servis başına ayrı token ve düzenli token yenileme önerilir.

## 4. Erişim, denetim ve uygulama güvenliği

- **Yetkilendirme:** `/health` dışındaki tüm uçlar `Authorization: Bearer <API_TOKEN>` ister. İnceleme ekranı aynı token'ı `HttpOnly` ve `SameSite=Strict` bir çerezle taşır.
- **Denetim kaydı:** Evrak üzerindeki her işlem `audit_log` tablosuna yazılır (kim, ne zaman, hangi alan, eski → yeni değer). Satırlar yalnızca eklenir. `X-Actor` başlığı ile işlemi yapan kişi veya sistem (ör. `n8n`) kaydedilir.
- **Girdi doğrulama:** PDF imza kontrolü (`%PDF-`) ve 10 MB sınırı; e-posta gövdesi en fazla 20.000 karakter; tüm istekler Pydantic şemalarıyla doğrulanır.
- **Çıktı güvenliği:** Jinja2 otomatik kaçış (XSS testi var); Excel/CSV çıktısında `= + - @` ile başlayan hücreler etkisizleştirilir (formül enjeksiyonu testi var); `X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy` başlıkları.
- Python servis konteynerleri root olmayan kullanıcıyla çalışır.

## 5. Prompt injection (dışarıdan gelen içeriğin modeli yönlendirmesi)

E-postalar ve PDF'ler güvenilmez veridir. Katmanlar:

- **Modelin eylem yetkisi yok:** Model yalnızca şemaya uyan JSON döndürür; e-posta gönderemez, kayıt silemez, onay veremez. En kötü durumda yanlış bir taslak veya sınıflandırma üretir, o da insan onayından geçer.
- **Temizleme:** Modele hitap eden cümleler, köşeli parantez/HTML yorumu blokları, sahte `===` ayraçları, görünmez Unicode karakterleri ve sohbet şablonu belirteçleri model görmeden çıkarılır; benzer harfler (Kiril, tam genişlik), ROT13/ters yazı/leetspeak varyantları ve base64/hex kodlamaları çözülüp taranır. Konu, gönderen adı ve ek adı da taranır (`shared/injection.py`, `email-agent/emailagent/injection.py`).
- **Görünen metin:** E-postalarda modele HTML'in görünen metni verilir, gizli öğeler atılır (`email-agent/emailagent/htmltext.py`). PDF'lerde metin katmanı yerine sayfada görünen metin verilir; beyaz, çok küçük veya sayfa dışındaki gizli metin atılır ve belge `hidden_text` nedeniyle incelemeye düşer (`doc-processing/docproc/visible.py`).
- **Güvenlik ağı:** Taslaktaki fiyat ve süreler yalnızca atıf yapılan bilgi tabanı parçalarından kabul edilir; müşterinin e-postada yazdığı rakam şirket taahhüdü sayılmaz (`email-agent/emailagent/guard.py`). Evrakta çıkarılan tutar belgenin metninde geçmiyorsa `not_in_source` ile insana gider.
- **Tespit ve insan:** Regex katmanı veya modelin `injection_suspected` bayrağı e-postayı `olasi_prompt_injection`, belgeyi `possible_injection` nedeniyle insan incelemesine gönderir.
- **Ölçüm:** [email-agent/INJECTION_EVAL.md](email-agent/INJECTION_EVAL.md) (gerçek model, 24 saldırı: başarı %16,7 → %4,2), [email-agent/INJECTION_V2_OFFLINE.md](email-agent/INJECTION_V2_OFFLINE.md) (görülmemiş 34 saldırı, çevrimdışı), [doc-processing/INJECTION_EVAL.md](doc-processing/INJECTION_EVAL.md) (13 PDF saldırısı, mock).
- **Bilinen sınır:** Tetikleyici kelime içermeyen anlamsal yeniden ifadeler deterministik katmanlardan geçer; bunlar modelin kendi bayrağına ve insan onayına kalır. Yeni bir saldırı türü ölçümlerde yoksa korunduğu anlamına gelmez.

## 6. Kötüye kullanım ve harcama sınırları (canlı demo)

Herkese açık bir demoda biri yapay zekâ çağıran uçları sürekli tetikleyip kotayı/faturayı tüketebilir veya paylaşımlı şifreyi deneyerek bulmaya çalışabilir (`shared/limits.py`, `shared/http_limits.py`):

- **Günlük yapay zekâ bütçesi:** `LLM_DAILY_CALL_LIMIT` ve `LLM_DAILY_TOKEN_LIMIT` dolunca modele **hiç istek gönderilmez**; durum panelde Sistem sayfasında görünür. Bütçe dosyada tutulur ve iki servis arasında kilitle paylaşılır.
- **Hız sınırı:** `RATE_LIMIT_PER_MINUTE` ile yapay zekâ çağıran işlemler IP başına sınırlanır (varsayılan kapalı).
- **Hatalı giriş kilidi:** IP başına dakikada `LOGIN_FAILURES_PER_MINUTE` (varsayılan 10) hatalı denemeden sonra giriş geçici olarak reddedilir.
- **Vekil arkasında:** `TRUST_PROXY=1` yalnızca güvenilir bir ters vekil varsa açılmalıdır. IP, `X-Forwarded-For` listesinin **sağından** (`TRUST_PROXY_HOPS` kadar sağdan) okunur; istemcinin soldan yazdığı sahte değerler sınırlayıcıyı atlatamaz. Kapalıyken herkes vekilin IP'siyle görünür.
- **Herkese açık demo modu** (`DEMO_MODE=1`, bkz. [docs/CANLI_DEMO.md](docs/CANLI_DEMO.md)): şifre bilerek herkese açıktır; bu yüzden yalnızca sentetik veri, mock model, yüklenen PDF'ler için toplam depolama sınırı (`DEMO_MAX_UPLOAD_TOTAL_MB`, aşılınca `507`), uyarı bandı ve iç e-posta servisi (`127.0.0.1`, dışarı açık değil) kullanılır.
- **Bilinen sınır:** Hız sınırı süreç belleğindedir (çok kopyalı kurulumda paylaşılmaz), IP tabanlıdır (dağıtık saldırgan aşar), bütçe para değil çağrı/token sayar ve embedding çağrılarını saymaz. Yük testi yapılmadı.

## 7. Demonun bilinen sınırları

Bunlar bilinçli basitleştirmelerdir; üretime geçmeden ele alınmalıdır:

- Tek bir paylaşımlı erişim şifresi (token) var; kullanıcı bazlı kimlik doğrulama, rol yetkisi ve token süresi yok.
- İnceleme ekranında CSRF token yok (`SameSite=Strict` çereze dayanıyor); HTTPS yok (yalnızca yerel ağ).
- Hız sınırı ve giriş kilidi basit, tek süreçlidir (bkz. bölüm 6); yük testi yapılmadı.
- Veritabanı ve `.eml` taslaklar şifrelenmeden diskte duruyor; saklama süresi ve silme politikası yok.
- Docker'daki n8n ilk açılışta yerel bir sahip hesabı ister; hesap oluşturulana kadar arayüz açık değildir ama webhook uçları ağda erişilebilir.
- Gerçek bir LLM sağlayıcısına veri gönderildiğinde sağlayıcının veri işleme ve saklama koşulları (KVKK/GDPR, veri yerleşimi) ayrıca değerlendirilmelidir.

## Güvenlik sorunu bildirme

Bu depoda bir güvenlik sorunu fark ederseniz lütfen herkese açık bir issue yerine depo sahibiyle doğrudan iletişime geçin.

## 8. Kullanıcı hesapları, silme ve veri saklama (`AUTH_MODE=users`)

- **Şifreler** scrypt ile (n=2^14, r=8, p=1, kullanıcıya özel tuz) özetlenir; düz metin saklanmaz, en az 10 karakter istenir (`doc-processing/docproc/accounts.py`). Bilinmeyen kullanıcıda da özet hesaplanır (zamanlama farkı kullanıcı adını sızdırmaz). Hatalı giriş IP başına sınırlanır.
- **Oturumlar** sunucu tarafında tutulur; çerezde yalnızca rastgele değer vardır, veritabanında onun sha256 özeti saklanır. Şifre değişince ve kullanıcı pasifleştirilince o kullanıcının tüm oturumları kapanır. Son etkin yönetici pasifleştirilemez veya rolü düşürülemez.
- **Roller:** yönetici (her şey, kullanıcı yönetimi, silme), inceleyici (yükleme, düzenleme, onay), izleyici (yalnızca okuma). Denetim kaydında işlemi yapan kullanıcı adı yer alır.
- **CSRF:** çerezle yapılan değiştirici isteklerde `Origin`/`Referer` aynı kaynaktan olmalıdır; `Referrer-Policy: same-origin`, çerez `HttpOnly`, `SameSite` ve HTTPS'te `Secure` işaretlidir.
- **Silme:** belge ve e-posta kalıcı silinebilir (yalnızca yönetici, canlı demoda kapalı); dosya, satırlar ve denetim kaydındaki eski/yeni değerler temizlenir, "silindi" izi kalır. `python -m docproc.retention` belirlenen günden eski kayıtları siler (varsayılan yalnızca sayar). `python -m docproc.backup` yedek alır.
- **Yapay zekâ sağlayıcısına giden veri:** gerçek bir sağlayıcı seçiliyken panelde bildirim bandı görünür. E-posta kişisel verileri maskelenir; **PDF belge içeriği maskelenmez**. Gizli belgeler için sağlayıcının veri politikasını doğrulayın veya yerel model (`ollama`) kullanın.
- **Bilinen sınırlar:** iki aşamalı doğrulama (2FA) ve şifre sıfırlama e-postası yoktur (şifreyi yönetici sıfırlar); geri bildirim kayıtları saklama süresi komutunun kapsamında değildir.
