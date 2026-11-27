# Değerlendirme — Evrak İşleme

- Tarih: 2026-11-27
- Sağlayıcı / model: `mock` / `heuristic`
- Belge sayısı: 30 (sentetik, `sample-data/`)
- Komut: `make eval`

> **Önemli:** Bu sonuçlar `LLM_PROVIDER=mock` ile üretildi. "Model", `mock_llm.py` içindeki etiket/regex tabanlı bir ayrıştırıcıdır (görsel okuyamaz). Gerçek bir LLM'in doğruluğunu **göstermez**; doğrulama kuralları ve inceleme kuyruğu mantığını ölçer. Gerçek model için `LLM_PROVIDER=openai make eval` çalıştırın.

## Özet

| Ölçüt | Değer |
|---|---|
| Alan bazında doğruluk (ham çıkarım) | %89.8 (1411/1572) |
| Otomatik geçen belge oranı | %53.3 (16/30) |
| **Hatalı otomatik onay** (otomatik geçti ama en az 1 alan yanlış) | **0** |
| Hatalı alan içeren belgelerin incelemeye gitme oranı | %100.0 (4/4) |
| Gereksiz inceleme (tüm alanlar doğru ve belge kusursuz ama incelemeye düşen) | 2 |
| Ortalama işlem süresi | 0.032 sn/belge |

## Bilinçli zorluklar: incelemeye düşme

| Zorluk | Belge | İncelemeye giden |
|---|---|---|
| `total_mismatch` | 3 | 3 (%100.0) |
| `missing_field` | 3 | 3 (%100.0) |
| `duplicate_number` | 2 | 2 (%100.0) |
| `scanned` | 3 | 3 (%100.0) |
| `odd_date_format` | 4 | 3 (%75.0) |

## Alan bazında doğruluk

| Alan | Doğru / Toplam | Oran |
|---|---|---|
| `buyer_name` | 27/30 | %90.0 |
| `buyer_tax_id` | 27/30 | %90.0 |
| `currency` | 28/30 | %93.3 |
| `document_number` | 27/30 | %90.0 |
| `document_type` | 27/30 | %90.0 |
| `gross_weight_kg` | 29/30 | %96.7 |
| `incoterms` | 28/30 | %93.3 |
| `issue_date` | 26/30 | %86.7 |
| `items.description` | 152/172 | %88.4 |
| `items.hs_code` | 152/172 | %88.4 |
| `items.quantity` | 152/172 | %88.4 |
| `items.total` | 152/172 | %88.4 |
| `items.unit` | 152/172 | %88.4 |
| `items.unit_price` | 152/172 | %88.4 |
| `net_weight_kg` | 29/30 | %96.7 |
| `package_count` | 29/30 | %96.7 |
| `payment_due_date` | 30/30 | %100.0 |
| `seller_name` | 27/30 | %90.0 |
| `seller_tax_id` | 27/30 | %90.0 |
| `shipping_from` | 27/30 | %90.0 |
| `shipping_to` | 27/30 | %90.0 |
| `subtotal` | 28/30 | %93.3 |
| `total_amount` | 28/30 | %93.3 |
| `vat_amount` | 28/30 | %93.3 |

## Hatalı alan içeren belgeler

| Belge | Otomatik geçti mi | Yanlış alanlar |
|---|---|---|
| doc_10_proforma_invoice.pdf | hayır | document_type, document_number, issue_date, seller_name, seller_tax_id, buyer_name … |
| doc_17_proforma_invoice.pdf | hayır | document_type, document_number, issue_date, seller_name, seller_tax_id, buyer_name … |
| doc_22_packing_list.pdf | hayır | issue_date |
| doc_25_packing_list.pdf | hayır | document_type, document_number, issue_date, seller_name, seller_tax_id, buyer_name … |

## Notlar

- Doğruluk, doğrulama **öncesi** ham çıkarım üzerinden ölçülür; ground truth belgede *basılı* değerlerdir (yanlış toplamlı faturada yanlış basılı toplam beklenir).
- Kusurlu belgeler (yanlış toplam, eksik alan, mükerrer) doğru çıkarılsa bile incelemeye   gitmelidir; bunlar "gereksiz inceleme" sayılmaz. Belirsiz ama doğru okunan değerler (ör. iki haneli yıl) gereksiz inceleme sayılır.
- Veri sentetik ve küçüktür (30 belge); sonuçlar gerçek dünya dağılımını temsil etmez.
