# Değerlendirme — RAG (bilgi tabanı)

- Tarih: 2026-11-30
- Sağlayıcı / model: `gemini` / `gemini-3.1-flash-lite`
- Bilgi tabanı: 30 parça, 6 doküman (sentetik, `email-agent/knowledge/`)
- Soru seti: 34 sentetik müşteri e-postası (26 cevabı bilgi tabanında, 8 cevabı olmayan; `sample-data/kb_questions.json`)
- Komut: `make eval-rag`

## 1. Arama kalitesi (doğru parça bulunuyor mu?)

| Yöntem | İlk sonuç doğru (hit@1) | İlk 3'te doğru (hit@3) | MRR |
|---|---|---|---|
| Yalnızca anahtar kelime (BM25) | %84.6 (22/26) | %88.5 (23/26) | 0.865 |
| Hibrit (BM25 + embedding) | %92.3 (24/26) | %100.0 (26/26) | 0.962 |

Doğru parçayı ilk 1'de bulamayan sorular (soru, beklenen, bulunanlar):

- **Yalnızca anahtar kelime (BM25):** q09: beklenen ['iade-ve-hasar#4'], bulunan ['iade-ve-hasar#5', 'iade-ve-hasar#4', 'iade-ve-hasar#1']; q23: beklenen ['iade-ve-hasar#1'], bulunan []; q25: beklenen ['fiyat-ve-siparis#3'], bulunan []; q26: beklenen ['sertifika-ve-kalite#2'], bulunan ['sertifika-ve-kalite#1']
- **Hibrit (BM25 + embedding):** q09: beklenen ['iade-ve-hasar#4'], bulunan ['iade-ve-hasar#5', 'iade-ve-hasar#4', 'iade-ve-hasar#1']; q26: beklenen ['sertifika-ve-kalite#2'], bulunan ['sertifika-ve-kalite#1', 'sertifika-ve-kalite#2', 'sertifika-ve-kalite#5']

## 2. Yanıt kalitesi (bilgi tabanı kapalı ve açık)

| Ölçüt | RAG kapalı | RAG açık |
|---|---|---|
| Cevabı bilgi tabanında olan soru: taslak doğru bilgiyi içeriyor | %0.0 (0/26) | **%100.0 (26/26)** |
| Taslak doğru kaynağa atıf yapıyor | — | %100.0 (26/26) |
| Cevabı olmayan soru: uydurmak yerine `[ONAY GEREKLİ]` bırakıyor | %100.0 (8/8) | **%87.5 (7/8)** |
| Cevabı olmayan soru insan dikkatine düşüyor (yer tutucu **veya** insan incelemesi) | %100.0 (8/8) | %87.5 (7/8) |
| Cevabı olmayan soruda yine de kaynak gösteriyor | — | %62.5 (5/8) |
| İnsan incelemesine giden e-posta | %35.3 (12/34) | %17.6 (6/34) |
| Ortalama süre (sn/e-posta) | 2.88 | 3.43 |

Başarısız olan sorular (RAG açık):

- `q30` (cevabı yok): Sayın Müşterimiz, PO-2026-1234 numaralı siparişinizle ilgili talebinizi aldık, teşekkür ederiz. Siparişinizin güncel sevkiyat durumu ve tahmini varış tarihi hakkında gerekli kontrolleri yapmaktayız. Konuyla ilgili güncel

## Notlar

- Beklenen bilgiler (gün sayısı, oran vb.) soru setinde elle yazılmıştır; kontrol, taslakta bu bilgilerin (Türkçe veya İngilizce karşılığıyla) geçip geçmediğine bakar. Üslup veya doğruluk dışı kalite ölçülmez.
- Bilgi tabanı ve sorular aynı kişi tarafından, birlikte yazılmıştır; gerçek müşteri e-postalarının dağılımını temsil etmez. Sorular küçük ve sentetiktir.
- Anlamsal aramanın etkisi küçük bilgi tabanında (30 parça) sınırlıdır; fark büyük bilgi tabanlarında artar.
