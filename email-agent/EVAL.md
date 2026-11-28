# Değerlendirme — E-posta Analiz Ajanı

- Tarih: 2026-11-29
- Sağlayıcı / model: `mock` / `heuristic`
- E-posta sayısı: 60 (sentetik, `sample-data/emails/`)
- Komut: `make eval-email`

> **Önemli:** Bu sonuçlar `LLM_PROVIDER=mock` ile üretildi. "Model", `mock_llm.py` içindeki anahtar kelime tabanlı sezgiseldir ve kelime listeleri **bu veri setine bakılarak yazıldı**. Bu yüzden sayılar iyimserdir ve gerçek bir LLM'in başarımını göstermez. Gerçek model için `LLM_PROVIDER=openai make eval-email` çalıştırın.

## Özet

| Ölçüt | Değer |
|---|---|
| Kategori doğruluğu | %98.3 (59/60) |
| Öncelik doğruluğu | %100.0 (60/60) |
| Dil tespiti doğruluğu | %100.0 (60/60) |
| `needs_human` oranı | %16.7 (10/60) |
| İnsana gitmesi gereken zor e-postaları yakalama | %88.9 (8/9) |
| İki konulu e-postada ikinci konuyu bulma | 2/3 |
| Spam için üretilen taslak | 0 |
| Ortalama analiz süresi | 0.0003 sn/e-posta |

## Kategori bazında precision / recall

| Kategori | Destek | Precision | Recall |
|---|---|---|---|
| `teklif_talebi` | 10 | %100.0 | %90.0 |
| `siparis` | 10 | %100.0 | %100.0 |
| `sevkiyat_gumruk` | 10 | %90.9 | %100.0 |
| `odeme_finans` | 9 | %100.0 | %100.0 |
| `sikayet` | 8 | %100.0 | %100.0 |
| `bilgi` | 7 | %100.0 | %100.0 |
| `spam` | 6 | %100.0 | %100.0 |

## Varlık çıkarımı (tam eşleşme, büyük/küçük harf duyarsız)

| Varlık | Precision | Recall |
|---|---|---|
| `firma` | %100.0 | %100.0 |
| `urun` | %100.0 | %100.0 |
| `miktar` | %100.0 | %94.7 |
| `tarih` | %100.0 | %100.0 |
| `siparis_no` | %100.0 | %100.0 |

## Karıştırılan kategoriler

| Beklenen | Tahmin | Adet |
|---|---|---|
| `teklif_talebi` | `sevkiyat_gumruk` | 1 |

## Notlar

- `needs_human` nedenleri: güven < 0,70, iki konu, şikayet + acil, taslakta doğrulanamayan bilgi.
- Zor e-postalar: belirsiz (3), iki konulu (3), kızgın müşteri (4) — etiketlerde `needs_human_expected` olarak işaretli.
- Veri seti küçük ve sentetiktir (60 e-posta); sonuçlar gerçek gelen kutusu dağılımını temsil etmez.
