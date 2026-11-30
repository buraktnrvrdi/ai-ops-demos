# Değerlendirme — E-posta Analiz Ajanı

- Tarih: 2026-11-30
- Sağlayıcı / model: `gemini` / `gemini-3.1-flash-lite`
- E-posta sayısı: 60 (sentetik, `sample-data/emails/`)
- Komut: `make eval-email`

## Özet

| Ölçüt | Değer |
|---|---|
| Kategori doğruluğu | %100.0 (60/60) |
| Öncelik doğruluğu | %83.3 (50/60) |
| Dil tespiti doğruluğu | %100.0 (60/60) |
| `needs_human` oranı | %30.0 (18/60) |
| İnsana gitmesi gereken zor e-postaları yakalama | %88.9 (8/9) |
| İki konulu e-postada ikinci konuyu bulma | 3/3 |
| Spam için üretilen taslak | 0 |
| Ortalama analiz süresi | 12.8354 sn/e-posta |

## Kategori bazında precision / recall

| Kategori | Destek | Precision | Recall |
|---|---|---|---|
| `teklif_talebi` | 10 | %100.0 | %100.0 |
| `siparis` | 10 | %100.0 | %100.0 |
| `sevkiyat_gumruk` | 10 | %100.0 | %100.0 |
| `odeme_finans` | 9 | %100.0 | %100.0 |
| `sikayet` | 8 | %100.0 | %100.0 |
| `bilgi` | 7 | %100.0 | %100.0 |
| `spam` | 6 | %100.0 | %100.0 |

## Varlık çıkarımı (tam eşleşme, büyük/küçük harf duyarsız)

| Varlık | Precision | Recall |
|---|---|---|
| `firma` | %100.0 | %100.0 |
| `urun` | %96.7 | %96.7 |
| `miktar` | %89.5 | %89.5 |
| `tarih` | %69.2 | %100.0 |
| `siparis_no` | %95.0 | %100.0 |

## Karıştırılan kategoriler

Yok.

## Notlar

- `needs_human` nedenleri: güven < 0,70, iki konu, şikayet + acil, taslakta doğrulanamayan bilgi.
- Zor e-postalar: belirsiz (3), iki konulu (3), kızgın müşteri (4) — etiketlerde `needs_human_expected` olarak işaretli.
- Veri seti küçük ve sentetiktir (60 e-posta); sonuçlar gerçek gelen kutusu dağılımını temsil etmez.
