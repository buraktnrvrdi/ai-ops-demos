# Canlı demo: projeyi internette yayınlama

Amaç: işe alımcı veya meraklı biri **Docker kurmadan**, bir bağlantıya tıklayıp paneli denesin. Bunun için panel ve e-posta servisi **tek bir konteynerde** çalışır; Mailpit ve n8n yoktur (örnek veri doğrudan yüklenir).

| | Canlı demo (tek konteyner) | Tam kurulum (`make up`) |
|---|---|---|
| Servisler | panel + e-posta servisi | + Mailpit + n8n |
| Örnek veri | açılışta otomatik, düğmeyle tekrar | `seed-mail` + n8n her dakika işler |
| Yapay zekâ | mock (anahtar yok, ücretsiz) | mock, OpenAI, Anthropic, Gemini, Ollama |
| Amaç | tek tıkla deneme | gerçek akışın tamamı |

<table>
<tr>
<td width="50%"><img src="ekran-goruntuleri/10-canli-demo-giris.png" alt="Canlı demo giriş ekranı"><br><b>Giriş:</b> uyarı bandı ve herkese açık demo şifresi.</td>
<td width="50%"><img src="ekran-goruntuleri/11-canli-demo-sistem.png" alt="Canlı demo sistem sayfası"><br><b>Sistem:</b> Mailpit/n8n bu demoda kapalı; kullanım sınırları ve sınırlayıcının gördüğü adres.</td>
</tr>
</table>

## Seçenek 1: Render (önerilen, ücretsiz katman var)

Depodaki [render.yaml](../render.yaml) hazırdır.

1. https://render.com adresinde hesap açın (GitHub ile giriş yapabilirsiniz).
2. **New → Blueprint** deyin, bu depoyu (`ai-ops-demos`) seçin; Render `render.yaml`'ı okur.
3. Planın **Free** olduğunu görüp **Apply** deyin. İlk derleme birkaç dakika sürer.
4. Bittiğinde `https://operasyon-paneli-demo-xxxx.onrender.com` gibi bir adres verir. Açın, giriş ekranındaki ipucundaki şifreyle (`demo`) girin.
5. Giriş sonrası **Sistem ve demo** sayfasında "Sınırlayıcı sizi şu adresle görüyor" satırına bakın: sizin gerçek IP'niz görünmüyorsa Render'da `TRUST_PROXY_HOPS` değerini artırın (Render'da denenen doğru değer `3`; `2` iken satırda bir Cloudflare adresi görünüyordu).

Ücretsiz katman notları: servis 15 dakika boşta kalınca uyur, ilk istek ~30-60 sn sürer; disk geçicidir, her uyanışta örnek veri yeniden yüklenir (3-4 sn). Bu demo için istenen davranış budur: yüklenen her şey kendiliğinden silinir.

## Seçenek 2: Kendi sunucunuz / başka platform (Fly.io, Railway, VPS)

Tek imaj her yerde çalışır; platform `PORT` verirse onu dinler, vermezse 8000:

```bash
docker build -t operasyon-paneli .
docker run -p 8000:8000 \
  -e API_TOKEN=demo -e DEMO_MODE=1 -e DEMO_AUTOSEED=1 -e DEMO_PASSWORD_HINT=demo \
  -e LLM_PROVIDER=mock -e RATE_LIMIT_PER_MINUTE=30 \
  operasyon-paneli
```

Bir ters vekil arkasındaysanız (neredeyse tüm platformlar) ayrıca `TRUST_PROXY=1` verin.

## Herkese açık demonun korumaları

- **Yalnızca sentetik veri.** Her sayfada uyarı bandı var: "gerçek belge veya kişisel veri yüklemeyin". Yüklenen dosyalar herkese görünür.
- **Mock model.** Anahtar yok, kota/fatura riski yok. Örnek veri açılışta ve düğmeyle **her zaman mock** ile yüklenir; gerçek model seçili olsa bile.
- **Hiçbir e-posta gönderilmez.** Zaten sistemin tasarımıdır; Mailpit de yoktur.
- **Hız sınırı:** LLM çağıran işlemler (yükleme, e-posta analizi) IP başına dakikada 30. Aşılınca `429`.
- **Depolama sınırı:** Yüklenen PDF'ler toplamda `DEMO_MAX_UPLOAD_TOTAL_MB` (200 MB) değerine ulaşınca yeni yükleme `507` döner; konteyner yeniden başlayınca temizlenir.
- **E-posta servisi dışarıya açık değildir:** yalnızca konteyner içinden (`127.0.0.1`) erişilir; dışarı açılan tek port panelinki.
- **Hatalı giriş kilidi:** IP başına dakikada 10 hatalı denemeden sonra o IP geçici olarak reddedilir. Şifre zaten herkese açık olduğundan bu bir güvenlik değil, kötü niyetli otomasyona karşı bir yavaşlatma önlemidir.

## Dürüst sınırlar

- **Doğrulanmayan:** `render.yaml` (Blueprint) Render'da **denenmedi**; canlı demo elle oluşturulan bir Web Service ile çalışıyor. Aynı imaj Docker'da, platform gibi `PORT` verilerek çalıştırıldı ve test edildi (açılış, örnek veri, hız sınırı, giriş kilidi, yeniden başlatma); Render'a özgü alan adları ve davranışlar (ör. `TRUST_PROXY_HOPS`, ilk dağıtım süresi) ilk dağıtımda kontrol edilmelidir.
- **Gerçek IP:** Hız sınırı, vekilin `X-Forwarded-For` listesine eklediği IP'yi **sağdan** okur (sahte soldaki değerler işe yaramaz). Platformun önünde birden fazla vekil varsa (ör. CDN + platform) değer artırılmalıdır: Render ücretsiz katmanında `TRUST_PROXY_HOPS=3` ile gerçek IP görüldü (1 ve 2'de proxy adresi görünüyor); yanlışsa herkes tek IP'yle görünür ve hız sınırı herkesi birlikte sınırlar. Sistem sayfasındaki "sizi şu adresle görüyor" satırı bunu doğrulamak içindir.
- **Tek süreç, tek kopya:** hız sınırı bellektedir; birden fazla kopya veya `--workers` ile paylaşılmaz.
- **Kimlik doğrulama yok:** herkes aynı şifreyle aynı veriyi görür ve değiştirir (belge onaylama, taslak düzenleme). Bu bir demodur, çok kullanıcılı ürün değildir.
- **Yük testi yapılmadı.** Ücretsiz katmanın CPU/bellek sınırları ve eşzamanlı çok sayıda ziyaretçi altındaki davranış bilinmiyor.
- **Gerçek model ile canlı demo** (ör. Gemini) için `LLM_PROVIDER` ve anahtarı ayarlayın ve **mutlaka** `LLM_DAILY_CALL_LIMIT`/`LLM_DAILY_TOKEN_LIMIT` koyun; bu sürümde canlıda bu şekilde denenmedi.
