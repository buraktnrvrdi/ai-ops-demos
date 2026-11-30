# Değerlendirme — Evrak İşleme

- Tarih: 2026-11-30
- Sağlayıcı / model: `gemini` / `gemini-3.1-flash-lite`
- Belge sayısı: 30 (sentetik, `sample-data/`)
- Komut: `make eval`

## Özet

| Ölçüt | Değer |
|---|---|
| Alan bazında doğruluk (ham çıkarım) | %99.9 (1570/1572) |
| Otomatik geçen belge oranı | %63.3 (19/30) |
| **Hatalı otomatik onay** (otomatik geçti ama en az 1 alan yanlış) | **0** |
| Hatalı alan içeren belgelerin incelemeye gitme oranı | %100.0 (2/2) |
| Gereksiz inceleme (tüm alanlar doğru ve belge kusursuz ama incelemeye düşen) | 1 |
| Ortalama işlem süresi | 6.319 sn/belge |

## Bilinçli zorluklar: incelemeye düşme

| Zorluk | Belge | İncelemeye giden |
|---|---|---|
| `total_mismatch` | 3 | 3 (%100.0) |
| `missing_field` | 3 | 3 (%100.0) |
| `duplicate_number` | 2 | 2 (%100.0) |
| `scanned` | 3 | 3 (%100.0) |
| `odd_date_format` | 4 | 0 (%0.0) |

## Alan bazında doğruluk

| Alan | Doğru / Toplam | Oran |
|---|---|---|
| `buyer_name` | 30/30 | %100.0 |
| `buyer_tax_id` | 30/30 | %100.0 |
| `currency` | 30/30 | %100.0 |
| `document_number` | 30/30 | %100.0 |
| `document_type` | 30/30 | %100.0 |
| `gross_weight_kg` | 30/30 | %100.0 |
| `incoterms` | 30/30 | %100.0 |
| `issue_date` | 30/30 | %100.0 |
| `items.description` | 172/172 | %100.0 |
| `items.hs_code` | 172/172 | %100.0 |
| `items.quantity` | 172/172 | %100.0 |
| `items.total` | 172/172 | %100.0 |
| `items.unit` | 172/172 | %100.0 |
| `items.unit_price` | 172/172 | %100.0 |
| `net_weight_kg` | 30/30 | %100.0 |
| `package_count` | 30/30 | %100.0 |
| `payment_due_date` | 30/30 | %100.0 |
| `seller_name` | 29/30 | %96.7 |
| `seller_tax_id` | 30/30 | %100.0 |
| `shipping_from` | 30/30 | %100.0 |
| `shipping_to` | 29/30 | %96.7 |
| `subtotal` | 30/30 | %100.0 |
| `total_amount` | 30/30 | %100.0 |
| `vat_amount` | 30/30 | %100.0 |

## Hatalı alan içeren belgeler

| Belge | Otomatik geçti mi | Yanlış alanlar |
|---|---|---|
| doc_10_proforma_invoice.pdf | hayır | shipping_to |
| doc_25_packing_list.pdf | hayır | seller_name |

## Notlar

- Doğruluk, doğrulama **öncesi** ham çıkarım üzerinden ölçülür; ground truth belgede *basılı* değerlerdir (yanlış toplamlı faturada yanlış basılı toplam beklenir).
- Kusurlu belgeler (yanlış toplam, eksik alan, mükerrer) doğru çıkarılsa bile incelemeye   gitmelidir; bunlar "gereksiz inceleme" sayılmaz. Belirsiz ama doğru okunan değerler (ör. iki haneli yıl) gereksiz inceleme sayılır.
- Veri sentetik ve küçüktür (30 belge); sonuçlar gerçek dünya dağılımını temsil etmez.
