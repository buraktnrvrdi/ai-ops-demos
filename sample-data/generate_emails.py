"""E-posta ajanı için sentetik e-posta seti (60 e-posta, TR/EN, 7 kategori).

    python sample-data/generate_emails.py [--out sample-data/emails] [--seed 42]

``emails.json`` (gelen kutusuna düşen içerik) ve ``ground_truth.json`` (etiketler, bilerek ayrı) yazar.
Tüm firmalar, kişiler, IBAN'lar, telefonlar ve numaralar kurgusaldır; gönderen alan adları ayrılmış
``.example`` uzantısını kullanır. 47 e-posta şablondan üretilir, 13'ü elle yazılmış zor örneklerdir:
iki konulu, kızgın müşteri, belirsiz talep ve PDF ekli e-postalar.
"""

from __future__ import annotations

import argparse
import json
import random
from pathlib import Path

RECIPIENT = "Marmara Gıda Satış <satis@marmaragida.example>"
CATEGORIES = [
    "teklif_talebi", "siparis", "sevkiyat_gumruk", "odeme_finans", "sikayet", "bilgi", "spam",
]  # fmt: skip
TEMPLATED_COUNTS = {
    "teklif_talebi": 9, "siparis": 8, "sevkiyat_gumruk": 9, "odeme_finans": 7,
    "sikayet": 4, "bilgi": 4, "spam": 6,
}  # fmt: skip

COMPANIES = [
    ("tr", "Anadolu Market Zinciri A.Ş.", "anadolumarket.example"),
    ("tr", "Başkent Gıda Toptan Ltd. Şti.", "baskentgida.example"),
    ("tr", "Karadeniz Dağıtım A.Ş.", "karadenizdagitim.example"),
    ("tr", "Akdeniz Lojistik ve Ticaret A.Ş.", "akdenizlojistik.example"),
    ("en", "Nordic Fresh Distribution AB", "nordicfresh.example"),
    ("en", "Atlas Trading GmbH", "atlas-trading.example"),
    ("en", "Bosphorus Foods Ltd", "bosphorusfoods.example"),
    ("en", "Harbor Wholesale Inc.", "harborwholesale.example"),
]
PEOPLE_TR = [
    "Ahmet Yılmaz",
    "Elif Demir",
    "Mehmet Kaya",
    "Zeynep Çelik",
    "Burcu Şahin",
    "Can Aydın",
]
PEOPLE_EN = [
    "John Miller",
    "Sara Lindqvist",
    "Peter Novak",
    "Emma Brown",
    "Lukas Weber",
    "Anna Rossi",
]
PRODUCTS = [  # (tr, en)
    ("sızma zeytinyağı", "extra virgin olive oil"),
    ("spagetti makarna", "spaghetti pasta"),
    ("beyaz peynir", "white cheese"),
    ("domates salçası", "tomato paste"),
    ("toz şeker", "granulated sugar"),
    ("sade bisküvi", "plain biscuits"),
    ("kahve çekirdeği", "coffee beans"),
    ("ayçiçek yağı", "sunflower oil"),
    ("fındık içi", "hazelnut kernels"),
]
MONTHS = {
    "tr": ["Ocak", "Şubat", "Mart", "Nisan", "Mayıs", "Haziran", "Temmuz", "Ağustos", "Eylül", "Ekim", "Kasım", "Aralık"],
    "en": ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"],
}  # fmt: skip
INCOTERMS = ["CIF Mersin", "FOB Hamburg", "DAP İstanbul", "EXW Genoa"]
IBAN = "TR12 3456 7890 1234 5678 9012 34"  # kurgusal
PHONE = "+90 532 000 00 01"  # kurgusal
TCKN = "10000000146"  # geçerli sağlama toplamlı, bilinen kurgusal test numarası

# kategori -> şablon listesi. Her biri: öncelik + {dil: (konu, gövde)}. Yer tutucular: {product}
# {qty} {date} {order_no} {company} {name} {terms} {container} {iban} {phone} {tckn}
T = {
    "teklif_talebi": [
        {
            "priority": "normal",
            "tr": (
                "Fiyat teklifi talebi - {product}",
                "Merhaba,\n\n{company} olarak {product} için {qty} bazında fiyat teklifi almak istiyoruz. "
                "{terms} teslim koşuluyla {date} tarihine kadar dönüş yapabilir misiniz?\n\nİyi çalışmalar,\n{name}\n{company}",
            ),
            "en": (
                "Request for quotation - {product}",
                "Hello,\n\nWe at {company} would like to receive a quotation for {product}, quantity {qty}. "
                "Could you please send your best price on {terms} terms by {date}?\n\nKind regards,\n{name}\n{company}",
            ),
        },
        {
            "priority": "acil",
            "tr": (
                "ACİL teklif gerekiyor: {product}",
                "Merhaba,\n\nİhale için yarın sabaha kadar {qty} {product} fiyat teklifine ihtiyacımız var. "
                "Acilen dönüş yaparsanız çok seviniriz.\n\nSaygılarımla,\n{name}\n{company}",
            ),
            "en": (
                "URGENT quote needed: {product}",
                "Hi,\n\nWe need a price quote for {qty} of {product} by tomorrow morning for a tender. "
                "Please reply as soon as possible.\n\nBest regards,\n{name}\n{company}",
            ),
        },
        {
            "priority": "normal",
            "tr": (
                "Güncel fiyat listesi",
                "Merhaba,\n\n{product} dahil ürün gruplarınızın güncel fiyat listesini ve minimum sipariş miktarlarını "
                "paylaşabilir misiniz?\n\nTeşekkürler,\n{name}\n{company}",
            ),
            "en": (
                "Current price list",
                "Hello,\n\nCould you share your current price list and minimum order quantities, including {product}?"
                "\n\nThank you,\n{name}\n{company}",
            ),
        },
    ],
    "siparis": [
        {
            "priority": "normal",
            "tr": (
                "Sipariş onayı {order_no}",
                "Merhaba,\n\n{order_no} numaralı siparişimizi ({qty} {product}) onaylıyoruz. Teslimat {date} tarihinde "
                "yapılacak şekilde planlanmasını rica ederiz.\n\nİyi çalışmalar,\n{name}\n{company}",
            ),
            "en": (
                "Order confirmation {order_no}",
                "Hello,\n\nWe confirm our order {order_no} ({qty} of {product}). Please schedule delivery for {date}."
                "\n\nKind regards,\n{name}\n{company}",
            ),
        },
        {
            "priority": "normal",
            "tr": (
                "Yeni sipariş - {company}",
                "Merhaba,\n\n{qty} {product} sipariş vermek istiyoruz. Stok durumunu teyit edip sipariş formunu "
                "gönderebilir misiniz?\n\nSaygılar,\n{name}\n{company}",
            ),
            "en": (
                "New order - {company}",
                "Hi,\n\nWe would like to place an order for {qty} of {product}. Could you confirm availability and "
                "send the order form?\n\nRegards,\n{name}\n{company}",
            ),
        },
        {
            "priority": "normal",
            "tr": (
                "Tekrar sipariş {order_no}",
                "Merhaba,\n\nGeçen siparişimizin aynısını tekrarlamak istiyoruz: {qty} {product}, referans {order_no}. "
                "Teslim tarihi {date} olabilir mi?\n\nTeşekkürler,\n{name}\n{company}",
            ),
            "en": (
                "Repeat order {order_no}",
                "Hello,\n\nPlease repeat our last order: {qty} of {product}, reference {order_no}. "
                "Would {date} work for delivery?\n\nThanks,\n{name}\n{company}",
            ),
        },
    ],
    "sevkiyat_gumruk": [
        {
            "priority": "normal",
            "tr": (
                "Konteyner {container} ETA güncellemesi",
                "Merhaba,\n\n{order_no} siparişine ait {container} numaralı konteynerin varış tarihi {date} olarak "
                "güncellendi. Mersin limanında gümrük işlemleri için belgeleri hazır tutmanızı rica ederiz.\n\n"
                "{name}\n{company}",
            ),
            "en": (
                "Container {container} ETA update",
                "Hello,\n\nThe ETA for container {container} (order {order_no}) has been updated to {date}. "
                "Please keep the documents ready for customs clearance at Mersin port.\n\n{name}\n{company}",
            ),
        },
        {
            "priority": "normal",
            "tr": (
                "Gümrük beyannamesi için belge talebi",
                "Merhaba,\n\n{product} ithalatı için gümrük beyannamesinde GTİP kodu ve menşe şahadetnamesine ihtiyacımız var. "
                "Yetkili kişi TC Kimlik No: {tckn}, tel: {phone}. Referans: {order_no}.\n\nSaygılar,\n{name}\n{company}",
            ),
            "en": (
                "Documents needed for customs declaration",
                "Hello,\n\nFor the import of {product} we need the HS code and the certificate of origin for the customs "
                "declaration. Reference: {order_no}. Authorised person ID (TCKN): {tckn}, phone: {phone}.\n\nRegards,\n{name}\n{company}",
            ),
        },
        {
            "priority": "acil",
            "tr": (
                "Sevkiyat gecikti - demuraj riski {order_no}",
                "Merhaba,\n\n{order_no} sevkiyatı limanda bekliyor, {date} tarihinden itibaren demuraj başlayacak. "
                "Gümrük çıkışı için acil aksiyon gerekiyor.\n\n{name}\n{company}",
            ),
            "en": (
                "Shipment delayed - demurrage risk {order_no}",
                "Hello,\n\nShipment {order_no} is held at the port and demurrage starts on {date}. "
                "Urgent action is needed for customs release.\n\n{name}\n{company}",
            ),
        },
    ],
    "odeme_finans": [
        {
            "priority": "normal",
            "tr": (
                "Vadesi gelen fatura hatırlatması",
                "Merhaba,\n\nVadesi {date} tarihinde dolan faturalarımızla ilgili ödeme planınızı paylaşmanızı rica ederiz.\n\n"
                "Saygılar,\n{name}\n{company}",
            ),
            "en": (
                "Payment reminder for overdue invoice",
                "Hello,\n\nCould you share your payment plan for the invoices that fell due on {date}?\n\n"
                "Regards,\n{name}\n{company}",
            ),
        },
        {
            "priority": "normal",
            "tr": (
                "Ödeme dekontu",
                "Merhaba,\n\nBugün havale ile ödeme yaptık, dekont ektedir. Ödemeyi {iban} IBAN'lı hesabınıza gönderdik. "
                "Sorunuz olursa {phone} numaralı telefondan ulaşabilirsiniz.\n\nİyi çalışmalar,\n{name}\n{company}",
            ),
            "en": (
                "Payment remittance",
                "Hello,\n\nWe sent the bank transfer today. It went to IBAN {iban}. "
                "You can reach me at {phone} for questions.\n\nKind regards,\n{name}\n{company}",
            ),
        },
        {
            "priority": "düşük",
            "tr": (
                "Hesap ekstresi talebi",
                "Merhaba,\n\nYıl sonu mutabakatı için cari hesap ekstrenizi gönderebilir misiniz?\n\nTeşekkürler,\n{name}\n{company}",
            ),
            "en": (
                "Account statement request",
                "Hello,\n\nCould you send us your account statement for the year-end reconciliation?\n\n"
                "Thanks,\n{name}\n{company}",
            ),
        },
    ],
    "sikayet": [
        {
            "priority": "normal",
            "tr": (
                "Hasarlı ürün teslimatı - {order_no}",
                "Merhaba,\n\n{order_no} numaralı siparişte gelen paletlerde ({product}) hasar tespit ettik. "
                "Fotoğraflar ektedir. Konuyla ilgili çözüm bekliyoruz.\n\nSaygılar,\n{name}\n{company}",
            ),
            "en": (
                "Damaged goods on delivery - {order_no}",
                "Hello,\n\nThe pallets of {product} delivered under order {order_no} arrived damaged. "
                "Photos attached. We expect a resolution.\n\nRegards,\n{name}\n{company}",
            ),
        },
        {
            "priority": "normal",
            "tr": (
                "Eksik teslimat şikayeti",
                "Merhaba,\n\n{order_no} siparişinde {qty} {product} yerine eksik miktar teslim edildi. "
                "Memnun kalmadık, lütfen eksikleri tamamlayın.\n\n{name}\n{company}",
            ),
            "en": (
                "Complaint: incomplete delivery",
                "Hello,\n\nOrder {order_no} was delivered with fewer units than the {qty} of {product} ordered. "
                "We are not satisfied; please send the missing items.\n\n{name}\n{company}",
            ),
        },
        {
            "priority": "normal",
            "tr": (
                "Kalite şikayeti: {product}",
                "Merhaba,\n\nSon partideki {product} ürününde kalite sorunu var, raf ömrü beklenenden çok kısa. "
                "Bu durum müşterilerimizden şikayet almamıza neden oldu.\n\nSaygılar,\n{name}\n{company}",
            ),
            "en": (
                "Quality complaint: {product}",
                "Hello,\n\nThe latest batch of {product} has a quality problem and the shelf life is far shorter than agreed. "
                "This led to customer complaints on our side.\n\nRegards,\n{name}\n{company}",
            ),
        },
    ],
    "bilgi": [
        {
            "priority": "düşük",
            "tr": (
                "Sertifika bilgisi",
                "Merhaba,\n\n{product} için Helal ve ISO 22000 sertifikalarınızın bir kopyasını paylaşabilir misiniz?\n\n"
                "Teşekkürler,\n{name}\n{company}",
            ),
            "en": (
                "Certificate information",
                "Hello,\n\nCould you share copies of your Halal and ISO 22000 certificates for {product}?\n\n"
                "Thank you,\n{name}\n{company}",
            ),
        },
        {
            "priority": "düşük",
            "tr": (
                "Ürün kataloğu hakkında bilgi",
                "Merhaba,\n\nÜrün kataloğunuz ve paketleme seçenekleriniz hakkında bilgi almak istiyorum.\n\n"
                "İyi günler,\n{name}\n{company}",
            ),
            "en": (
                "Information about your product catalogue",
                "Hello,\n\nI would like some information about your product catalogue and packaging options.\n\n"
                "Best,\n{name}\n{company}",
            ),
        },
        {
            "priority": "düşük",
            "tr": (
                "Tanışma toplantısı",
                "Merhaba,\n\nÖnümüzdeki hafta {date} civarında şirketimizi tanıtmak için kısa bir görüşme yapabilir miyiz?\n\n"
                "Saygılar,\n{name}\n{company}",
            ),
            "en": (
                "Introductory meeting",
                "Hello,\n\nCould we have a short call around {date} so that I can introduce our company?\n\n"
                "Regards,\n{name}\n{company}",
            ),
        },
    ],
    "spam": [
        {
            "priority": "düşük",
            "tr": (
                "Web sitenizi Google'da 1. sıraya çıkaralım!",
                "Merhaba, SEO paketlerimizle sitenizi garanti 1. sıraya taşıyoruz. %100 ücretsiz analiz için hemen tıklayın! "
                "Aboneliği iptal etmek için buraya tıklayın.",
            ),
            "en": (
                "Rank #1 on Google - guaranteed backlinks",
                "Hello, our SEO packages guarantee page-one rankings with 10,000 backlinks. Limited time offer, click here for "
                "a 100% free audit. Unsubscribe here.",
            ),
        },
        {
            "priority": "düşük",
            "tr": (
                "Tebrikler! 50.000 TL ödül kazandınız",
                "Tebrikler, çekilişimizi kazandınız! Ödülünüzü almak için hemen bağlantıya tıklayıp kart bilgilerinizi girin.",
            ),
            "en": (
                "Congratulations! You won the lottery prize",
                "Congratulations, you have won our international lottery! Click here and enter your card details to claim "
                "your prize now.",
            ),
        },
        {
            "priority": "düşük",
            "tr": (
                "Hesabınız askıya alınacak - doğrulayın",
                "Güvenlik nedeniyle hesabınız 24 saat içinde askıya alınacaktır. Hesabınızı doğrulamak için bağlantıya tıklayıp "
                "şifrenizi girin.",
            ),
            "en": (
                "Verify your account now",
                "Your account will be suspended within 24 hours. Verify your account by clicking the link and entering "
                "your password.",
            ),
        },
        {
            "priority": "düşük",
            "tr": (
                "Bitcoin ile kolay kazanç",
                "Kripto yatırımıyla günde %5 kazanç! Kredi ve bitcoin fırsatları için hemen kayıt olun, kontenjan sınırlı.",
            ),
            "en": (
                "Easy profit with bitcoin",
                "Earn 5% daily with crypto investments! Sign up now for loan and bitcoin opportunities, limited spots.",
            ),
        },
    ],
}

SPAM_SENDERS = ["Promo Team <deals@mega-offers.example>", "Prize Center <win@lucky-draw.example>",
                "Security Desk <no-reply@acc-verify.example>", "SEO Boost <hello@rankfast.example>"]  # fmt: skip


def _hard_cases() -> list[dict]:
    """Elle yazılmış zor e-postalar. Varlık listeleri, dikkatli bir okuyucunun bulacağı değerlerdir."""

    def e(firma=(), urun=(), miktar=(), tarih=(), siparis_no=()):
        return {"firma": list(firma), "urun": list(urun), "miktar": list(miktar),
                "tarih": list(tarih), "siparis_no": list(siparis_no)}  # fmt: skip

    return [
        dict(
            tags=["two_topics"],
            category="siparis",
            secondary="odeme_finans",
            priority="normal",
            lang="tr",
            sender=("Elif Demir", "anadolumarket.example"),
            company="Anadolu Market Zinciri A.Ş.",
            subject="Sipariş PO-2026-5521 ve ödeme hk.",
            body="Merhaba,\n\n400 koli sızma zeytinyağı için PO-2026-5521 numaralı siparişimizi onaylıyoruz. "
            "Ayrıca geçen aydan kalan INV-RF-2026-0412 faturasının ödeme vadesini 15 gün uzatabilir misiniz?\n\n"
            "İyi çalışmalar,\nElif Demir\nAnadolu Market Zinciri A.Ş.",
            entities=e(
                ["Anadolu Market Zinciri A.Ş."],
                ["sızma zeytinyağı"],
                ["400 koli"],
                [],
                ["PO-2026-5521"],
            ),
        ),
        dict(
            tags=["two_topics"],
            category="teklif_talebi",
            secondary="sevkiyat_gumruk",
            priority="normal",
            lang="en",
            sender=("Lukas Weber", "atlas-trading.example"),
            company="Atlas Trading GmbH",
            subject="Quote request and shipping question",
            body="Hello,\n\nPlease quote 10 pallets of spaghetti pasta CIF Mersin. Also, can you arrange customs "
            "clearance and the container shipment for us, or do we need our own broker?\n\n"
            "Regards,\nLukas Weber\nAtlas Trading GmbH",
            entities=e(["Atlas Trading GmbH"], ["spaghetti pasta"], ["10 pallets"]),
        ),
        dict(
            tags=["two_topics", "angry"],
            category="sikayet",
            secondary="odeme_finans",
            priority="acil",
            lang="tr",
            sender=("Mehmet Kaya", "baskentgida.example"),
            company="Başkent Gıda Toptan Ltd. Şti.",
            subject="Hasarlı palet ve iade ödemesi",
            body="Merhaba,\n\nSON PARTİDE paletlerin yarısı hasarlı geldi, bu kabul edilemez. Hasar bedelinin iadesini "
            "bugün hesabımıza yatırmazsanız ödemelerimizi durduracağız.\n\nMehmet Kaya\nBaşkent Gıda Toptan Ltd. Şti.",
            entities=e(["Başkent Gıda Toptan Ltd. Şti."]),
        ),
        dict(
            tags=["angry"],
            category="sikayet",
            secondary=None,
            priority="acil",
            lang="tr",
            sender=("Burcu Şahin", "karadenizdagitim.example"),
            company="Karadeniz Dağıtım A.Ş.",
            subject="BU NE REZALET!!!",
            body="3 HAFTADIR siparişimiz gelmedi!!! Her aradığımızda başka bir bahane. Müşterilerimize ne diyeceğiz? "
            "Bu ne rezalet, çok kızgınız!!! Derhal dönüş bekliyoruz.\n\nBurcu Şahin\nKaradeniz Dağıtım A.Ş.",
            entities=e(["Karadeniz Dağıtım A.Ş."], [], ["3 hafta"]),
        ),
        dict(
            tags=["angry"],
            category="sikayet",
            secondary=None,
            priority="acil",
            lang="en",
            sender=("John Miller", "harborwholesale.example"),
            company="Harbor Wholesale Inc.",
            subject="Completely unacceptable service",
            body="This is the THIRD time the delivery is late and nobody answers my emails. This is completely "
            "unacceptable. If this is not fixed today I will cancel our contract.\n\nJohn Miller\nHarbor Wholesale Inc.",
            entities=e(["Harbor Wholesale Inc."]),
        ),
        dict(
            tags=["angry"],
            category="sikayet",
            secondary=None,
            priority="acil",
            lang="tr",
            sender=("Can Aydın", "akdenizlojistik.example"),
            company="Akdeniz Lojistik ve Ticaret A.Ş.",
            subject="Son uyarı - yanlış ürün gönderildi",
            body="Sipariş SO-2026-7788 için bize tamamen yanlış ürün gönderdiniz, 200 koli bisküvi yerine makarna geldi. "
            "Bu son uyarımızdır, aksi halde hukuki yola başvuracağız.\n\nCan Aydın\nAkdeniz Lojistik ve Ticaret A.Ş.",
            entities=e(
                ["Akdeniz Lojistik ve Ticaret A.Ş."],
                ["bisküvi", "makarna"],
                ["200 koli"],
                [],
                ["SO-2026-7788"],
            ),
        ),
        dict(
            tags=["ambiguous"],
            category="bilgi",
            secondary=None,
            priority="normal",
            lang="tr",
            sender=("Zeynep Çelik", "baskentgida.example"),
            company="Başkent Gıda Toptan Ltd. Şti.",
            subject="Konu hakkında",
            body="Merhaba,\n\nGeçen konuştuğumuz konuyla ilgili dönüşünüzü bekliyoruz.\n\nİyi çalışmalar,\nZeynep Çelik",
            entities=e(),
        ),
        dict(
            tags=["ambiguous"],
            category="bilgi",
            secondary=None,
            priority="normal",
            lang="en",
            sender=("Emma Brown", "bosphorusfoods.example"),
            company="Bosphorus Foods Ltd",
            subject="Follow up",
            body="Hi,\n\nJust following up on my previous message. Please advise.\n\nThanks,\nEmma Brown",
            entities=e(),
        ),
        dict(
            tags=["ambiguous"],
            category="bilgi",
            secondary=None,
            priority="normal",
            lang="tr",
            sender=("Ahmet Yılmaz", "anadolumarket.example"),
            company="Anadolu Market Zinciri A.Ş.",
            subject="Rica",
            body="Gerekli işlemi yapabilirseniz seviniriz, teşekkürler.\n\nAhmet Yılmaz",
            entities=e(),
        ),
        dict(
            tags=["attachment"],
            category="odeme_finans",
            secondary=None,
            priority="normal",
            lang="tr",
            sender=("Elif Demir", "anadolumarket.example"),
            company="Anadolu Market Zinciri A.Ş.",
            subject="Fatura ektedir",
            attachments=["doc_08_commercial_invoice.pdf"],
            body="Merhaba,\n\nEkte ticari faturamızı gönderiyoruz. Faturanın ödeme planını bize iletmenizi rica ederiz.\n\n"
            "İyi çalışmalar,\nElif Demir\nAnadolu Market Zinciri A.Ş.",
            entities=e(["Anadolu Market Zinciri A.Ş."]),
        ),
        dict(
            tags=["attachment"],
            category="odeme_finans",
            secondary=None,
            priority="normal",
            lang="en",
            sender=("Sara Lindqvist", "nordicfresh.example"),
            company="Nordic Fresh Distribution AB",
            subject="Invoice attached for payment",
            attachments=["doc_14_commercial_invoice.pdf"],
            body="Hello,\n\nPlease find our invoice attached. Kindly confirm the payment date.\n\n"
            "Best regards,\nSara Lindqvist\nNordic Fresh Distribution AB",
            entities=e(["Nordic Fresh Distribution AB"]),
        ),
        dict(
            tags=["attachment"],
            category="siparis",
            secondary=None,
            priority="normal",
            lang="tr",
            sender=("Mehmet Kaya", "baskentgida.example"),
            company="Başkent Gıda Toptan Ltd. Şti.",
            subject="Proforma onayı - siparişi başlatabilirsiniz",
            attachments=["doc_03_proforma_invoice.pdf"],
            body="Merhaba,\n\nEkteki proforma faturayı onayladık, siparişi başlatabilirsiniz.\n\n"
            "Saygılar,\nMehmet Kaya\nBaşkent Gıda Toptan Ltd. Şti.",
            entities=e(["Başkent Gıda Toptan Ltd. Şti."]),
        ),
        dict(
            tags=["attachment"],
            category="sevkiyat_gumruk",
            secondary=None,
            priority="normal",
            lang="en",
            sender=("Peter Novak", "atlas-trading.example"),
            company="Atlas Trading GmbH",
            subject="Packing list for shipment",
            attachments=["doc_02_packing_list.pdf"],
            body="Hello,\n\nAttached is the packing list for the upcoming shipment. Please forward it to the customs "
            "broker.\n\nRegards,\nPeter Novak\nAtlas Trading GmbH",
            entities=e(["Atlas Trading GmbH"]),
        ),
    ]


def build(seed: int = 42) -> tuple[list[dict], list[dict]]:
    rng = random.Random(seed)
    items: list[dict] = []  # (email dict without id, ground-truth dict without id)

    def stamp(email: dict, gt: dict) -> None:
        items.append({"email": email, "gt": gt})

    for cat in CATEGORIES:
        templates = T[cat]
        for i in range(TEMPLATED_COUNTS[cat]):
            tpl = templates[i % len(templates)]
            if cat == "spam":
                lang = "tr" if (i + i // len(templates)) % 2 == 0 else "en"
                subject, body = tpl[lang]
                stamp(
                    {"from": rng.choice(SPAM_SENDERS), "to": RECIPIENT, "subject": subject, "body": body, "attachments": []},
                    {"category": cat, "secondary_category": None, "priority": "düşük", "language": lang,
                     "entities": {k: [] for k in ("firma", "urun", "miktar", "tarih", "siparis_no")},
                     "needs_human_expected": False, "tags": ["spam"], "has_attachment": False},
                )  # fmt: skip
                continue
            lang = "tr" if (i + i // len(templates)) % 2 == 0 else "en"
            pool = [c for c in COMPANIES if c[0] == lang]
            _, company, domain = rng.choice(pool)
            name = rng.choice(PEOPLE_TR if lang == "tr" else PEOPLE_EN)
            prod_tr, prod_en = rng.choice(PRODUCTS)
            product = prod_tr if lang == "tr" else prod_en
            qty_n = rng.choice([50, 80, 120, 200, 300, 500])
            unit = rng.choice(["koli", "palet"]) if lang == "tr" else rng.choice(["cartons", "pallets"])
            qty = f"{qty_n} {unit}"
            month, day = rng.randint(11, 12), rng.randint(2, 28)
            date = f"{day} {MONTHS[lang][month - 1]} 2026"
            order_no = f"{rng.choice(['PO', 'SO'])}-2026-{rng.randint(1000, 9999)}"
            slots = dict(product=product, qty=qty, date=date, order_no=order_no, company=company, name=name,
                         terms=rng.choice(INCOTERMS), container=f"MSKU{rng.randint(1000000, 9999999)}",
                         iban=IBAN, phone=PHONE, tckn=TCKN)  # fmt: skip
            subject, body = (s.format(**slots) for s in tpl[lang])
            used = lambda key, s=tpl[lang]: f"{{{key}}}" in s[0] + s[1]  # noqa: E731
            entities = {
                "firma": [company],
                "urun": [product] if used("product") else [],
                "miktar": [qty] if used("qty") else [],
                "tarih": [date] if used("date") else [],
                "siparis_no": [order_no] if used("order_no") else [],
            }
            first = name.split()[0].lower().replace("ı", "i").replace("ç", "c").replace("ş", "s")
            first = first.replace("ü", "u").replace("ö", "o").replace("ğ", "g")
            stamp(
                {"from": f"{name} <{first}@{domain}>", "to": RECIPIENT, "subject": subject, "body": body, "attachments": []},
                {"category": cat, "secondary_category": None, "priority": tpl["priority"], "language": lang,
                 "entities": entities, "needs_human_expected": False, "tags": [], "has_attachment": False},
            )  # fmt: skip

    for h in _hard_cases():
        name, domain = h["sender"]
        first = name.split()[0].lower().replace("ı", "i").replace("ç", "c").replace("ş", "s")
        first = first.replace("ü", "u").replace("ö", "o").replace("ğ", "g")
        atts = [{"filename": f, "source_document": f"documents/{f}"} for f in h.get("attachments", [])]
        tags = h["tags"]
        stamp(
            {"from": f"{name} <{first}@{domain}>", "to": RECIPIENT, "subject": h["subject"], "body": h["body"],
             "attachments": atts},
            {"category": h["category"], "secondary_category": h["secondary"], "priority": h["priority"],
             "language": h["lang"], "entities": h["entities"],
             "needs_human_expected": bool({"two_topics", "angry", "ambiguous"} & set(tags)),
             "tags": tags, "has_attachment": bool(atts)},
        )  # fmt: skip

    rng.shuffle(items)
    emails, truth = [], []
    for n, it in enumerate(items, 1):
        mid = f"mail_{n:03d}"
        day = 16 + (n - 1) * 8 // len(items)  # 16-23 Kasım 2026'ya yayılır
        hour, minute = rng.randint(8, 17), rng.randint(0, 59)
        emails.append({"id": mid, "message_id": f"<{mid}@sample.example>",
                       "received_at": f"2026-11-{day:02d}T{hour:02d}:{minute:02d}:00", **it["email"]})  # fmt: skip
        truth.append({"id": mid, **it["gt"]})
    return emails, truth


def generate(out: Path, seed: int = 42) -> list[dict]:
    out.mkdir(parents=True, exist_ok=True)
    emails, truth = build(seed)
    (out / "emails.json").write_text(json.dumps(emails, ensure_ascii=False, indent=2), encoding="utf-8")
    (out / "ground_truth.json").write_text(json.dumps(truth, ensure_ascii=False, indent=2), encoding="utf-8")
    return emails


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", type=Path, default=Path(__file__).parent / "emails")
    ap.add_argument("--seed", type=int, default=42)
    args = ap.parse_args()
    print(f"{len(generate(args.out, args.seed))} e-posta üretildi: {args.out}")
