# Gerçek kullanıma hazırlık

Bu belge, paneli sentetik demo yerine gerçek bir ekibin kullanımına açmak için nelerin hazır olduğunu, nasıl kurulacağını ve **hâlâ eksik olanları** dürüstçe listeler.

## Hazır olanlar

| Konu | Durum |
|---|---|
| Kullanıcı hesapları ve roller (yönetici / inceleyici / izleyici) | Hazır, testli |
| Belge ve e-posta kalıcı silme, saklama süresi, yedek | Hazır, testli |
| Birden fazla PDF'i aynı anda yükleme (en fazla 20) | Hazır |
| `.eml` dosyası veya yapıştırılan metinle e-posta içe aktarma (PDF ekler belge olur) | Hazır |
| Belge ve e-posta arama / filtre | Hazır |
| Doğruluk raporu (insan düzeltmelerinden) ve CSV | Hazır; 30 belgeden azında yüzdeler güvenilmez |
| Panel içi geri bildirim formu, yönetici listesi | Hazır |
| Yapay zekâ sağlayıcısına veri gidiyor uyarısı | Hazır |

## Kurulum (kendi sunucunuz)

1. `.env` içinde `AUTH_MODE=users`, güçlü bir `API_TOKEN`, `LLM_PROVIDER` ve anahtarını girin. `ADMIN_PASSWORD` boş bırakılırsa ilk açılışta konsola bir kez yazılan rastgele şifre kullanılır (`=== İLK YÖNETİCİ ===`).
2. HTTPS arkasında yayınlayın (çerezler otomatik `Secure` olur). Ters vekil varsa `TRUST_PROXY=1` ve doğru `TRUST_PROXY_HOPS` verin.
3. `make up` (Docker) ile başlatın, yöneticiyle girip **Kullanıcılar** sekmesinden ekibi ekleyin.
4. Yedek: `make backup` (günlük cron önerilir). Saklama süresi: `RETENTION_DAYS=365` verip `make retention` (önce yalnızca sayar; silmek için `python -m docproc.retention --uygula`).

## Gerçek veriyle ilk denemede bilinmesi gerekenler

- **Mock model gerçek belge okuyamaz.** Gerçek fatura/e-posta denemesi için `LLM_PROVIDER` gerçek bir sağlayıcı olmalıdır; aksi halde sonuçlar anlamsız çıkar.
- **Veri gizliliği:** PDF içeriği sağlayıcıya maskelenmeden gider (e-postalarda kişisel veri maskelenir). Gizli belgeler için yerel model veya sağlayıcı sözleşmesi gerekir.
- Hiçbir e-posta otomatik gönderilmez; yanıtlar taslak olarak insan onayı bekler.

## Hâlâ eksik (gerçek kullanıcı geri bildirimiyle öncelik verilecek)

- Yurt içi e-Fatura (Türkçe, KDV/stopaj kalemleri) için eğitilmiş/ölçülmüş destek yok; mevcut veri seti yabancı ticari fatura / proforma / packing list.
- Sipariş ↔ fatura ↔ packing list eşleştirme, anlaşılan fiyattan sapma uyarısı, vade takvimi, tedarikçi kartı, teklif karşılaştırma yok.
- Gerçek posta kutusuna (IMAP/Gmail/Outlook) otomatik bağlantı yok; e-postalar `.eml`/yapıştırma ile elle alınır.
- 2FA ve şifre sıfırlama e-postası yok.
- Gerçek bir ekiple, gerçek veriyle ve gerçek modelle ölçülmüş doğruluk yok; mevcut rakamlar sentetik veri üzerindedir.
- Yük testi yapılmadı.
