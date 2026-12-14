# ruff: noqa: E501  (çeviri tablosu: uzun satırlar bilerek bölünmedi)
"""Arayüz dili (Türkçe / İngilizce).

Kaynak dil Türkçedir: şablonlarda ``{{ t('Türkçe metin {0}', değer) }}`` yazılır, İngilizce karşılığı ``EN``
sözlüğünde tutulur. Karşılığı olmayan metin Türkçe kalır (ve ``tests/test_i18n.py`` bunu yakalar).
Çıktıdaki her dinamik metin (``{{ ifade }}``) ``finalize`` ile de çevrilir: etiketler, uyarı mesajları ve
doğrulama sorunları gibi Python'da üretilen sabit cümleler bu sayede şablonlara dokunmadan çevrilir.
Kullanıcı verisi (dosya adı, e-posta konusu, gönderen) sözlükte yoksa olduğu gibi kalır.

Dil seçimi: ``dil`` çerezi > tarayıcının Accept-Language başlığı > varsayılan (``DEFAULT_LANG``, ``tr``).
"""

from __future__ import annotations

import re

from fastapi import FastAPI, Request
from fastapi.responses import RedirectResponse
from jinja2 import pass_context
from markupsafe import Markup

LANGS = ("tr", "en")
COOKIE = "dil"

# Türkçe kaynak metin -> İngilizce. "{0}", "{1}" yer tutucudur.
EN: dict[str, str] = {
    # -- menü ve ortak ---------------------------------------------------------------------------------
    "Operasyon Paneli": "Operations Panel",
    "Operasyon": "Operations",
    "demo (sentetik veri)": "demo (synthetic data)",
    "Çalışma": "Work",
    "Genel bakış": "Overview",
    "Belgeler": "Documents",
    "E-postalar": "E-mails",
    "Günlük özet": "Daily summary",
    "Kalite": "Quality",
    "Doğruluk": "Accuracy",
    "Geri bildirim": "Feedback",
    "Yönetim": "Admin",
    "Kullanıcılar": "Users",
    "Sistem ve demo": "System and demo",
    "Çıkış": "Log out",
    "Çıkış yap": "Log out",
    "(izleyici)": "(viewer)",
    "Ara: firma, belge, e-posta…": "Search everything…",
    "Genel arama": "Global search",
    "Herkese açık demo.": "Public demo.",
    "Yalnızca sentetik veri vardır;": "It contains synthetic data only;",
    "gerçek belge veya kişisel veri yüklemeyin": "do not upload real documents or personal data",
    ". Yüklenen dosyalar bu panelde herkese görünür ve sunucu yeniden başlayınca silinir. Hiçbir e-posta gönderilmez.": (
        ". Uploaded files are visible to everyone in this panel and are deleted when the server restarts. "
        "No e-mail is ever sent."
    ),
    "Veri bildirimi:": "Data notice:",
    "Yüklenen belge ve e-posta içerikleri analiz için harici yapay zekâ sağlayıcısına (": (
        "Uploaded document and e-mail contents are sent to an external AI provider ("
    ),
    ") gönderilir. E-postalardaki kişisel veriler gönderilmeden önce maskelenir;": (
        ") for analysis. Personal data in e-mails is masked before sending;"
    ),
    "PDF belge içeriği (fatura vb.) maskelenmez": "PDF document content (invoices etc.) is not masked",
    ". Gizli belgeleri yüklemeden önce sağlayıcının veri politikasını kontrol edin.": (
        ". Check the provider's data policy before uploading confidential documents."
    ),
    # -- hesap -----------------------------------------------------------------------------------------
    "Hesabım": "My account",
    "Şifre değiştir": "Change password",
    "Mevcut şifre": "Current password",
    "Değiştir": "Change",
    "Değiştirince tüm oturumlarınız kapanır, yeniden giriş yaparsınız.": (
        "Changing it closes all your sessions; you will need to log in again."
    ),
    "Yeni şifre (en az {0} karakter)": "New password (at least {0} characters)",
    "şifre (en az {0} karakter)": "password (at least {0} characters)",
    # -- doğruluk --------------------------------------------------------------------------------------
    "Doğruluk raporu": "Accuracy report",
    "Yapay zekânın çıkardığı alanlardan insanın düzeltmek zorunda kaldıkları. Düzeltme ne kadar azsa model o kadar güvenilirdir.": (
        "The fields extracted by the AI that a human had to correct. The fewer the corrections, the more "
        "reliable the model."
    ),
    "CSV indir": "Download CSV",
    "Karara bağlanan belge sayısı az ({0}). Yüzdeler en az 30 belgeden sonra anlamlı olur; bugünkü rakamları kesin doğruluk sayılmayın.": (
        "Only {0} documents have been decided. Percentages become meaningful after at least 30 documents; do "
        "not treat today's numbers as exact accuracy."
    ),
    "Karara bağlanan belge": "Decided documents",
    "Otomatik onaylanan": "Auto-approved",
    "İncelenip onaylanan": "Reviewed and approved",
    "Reddedilen": "Rejected",
    "Düzeltme gereken belge": "Documents needing corrections",
    "Dikkat: otomatik onaylanan {0} belge sonradan elle düzeltildi. Otomatik onay eşiğini gözden geçirin.": (
        "Warning: {0} auto-approved documents were corrected by hand afterwards. Review the auto-approval "
        "threshold."
    ),
    "Alan": "Field",
    "Düzeltme sayısı": "Corrections",
    "Belgeye oranı": "Share of documents",
    "Henüz düzeltilen alan yok.": "No fields have been corrected yet.",
    # -- günlük özet -----------------------------------------------------------------------------------
    "Her akşam 18:00'de otomatik hazırlanan rapor. Buradan istediğiniz günün raporunu anında görebilirsiniz.": (
        "A report prepared automatically every evening at 18:00. You can view the report of any day here "
        "instantly."
    ),
    "Göster": "Show",
    "Özet alınamadı: {0}.": "The summary could not be loaded: {0}.",
    "sayfasını kontrol edin.": "page.",
    "Günlük özet raporu": "Daily summary report",
    # -- e-posta ayrıntı -------------------------------------------------------------------------------
    "E-posta": "E-mail",
    "← E-postalara dön": "← Back to e-mails",
    "E-posta yüklenemedi: {0}": "The e-mail could not be loaded: {0}",
    "&lt;{0}&gt;": "&lt;{0}&gt;",
    "· {0} · dil: {1}": "· {0} · language: {1}",
    "Yapay zekâ analizi": "AI analysis",
    "Kategori": "Category",
    "Öncelik": "Priority",
    "Güven": "Confidence",
    "Özet": "Summary",
    "Önerilen aksiyon": "Suggested action",
    "İnsan kontrolü gerekli:": "Human check required:",
    "Bulunan bilgiler": "Information found",
    "Firma": "Company",
    "Ürün": "Product",
    "Miktar": "Quantity",
    "Tarih": "Date",
    "Sipariş no": "Order no.",
    "🔒 Yapay zekâya gönderilmeden önce maskelenen kişisel veriler:": (
        "🔒 Personal data masked before being sent to the AI:"
    ),
    "LLM kullanımı": "LLM usage",
    "Model": "Model",
    "Token": "Tokens",
    "giriş": "input",
    "· çıkış": "· output",
    "ölçülmedi (bu sağlayıcı token bildirmiyor)": "not measured (this provider does not report tokens)",
    "Süre": "Duration",
    "{0} sn ({1} çağrı)": "{0} s ({1} call(s))",
    "Tahmini maliyet": "Estimated cost",
    "— (model fiyatı ayarlanmadı)": "— (model price not set)",
    "Yalnızca analiz çağrısı; embedding çağrıları dahil değil. Ücretsiz katmanda gerçek maliyet 0'dır, gösterilen tutar liste fiyatı eşdeğeridir.": (
        "Analysis call only; embedding calls are not included. On a free tier the real cost is 0; the amount "
        "shown is the list-price equivalent."
    ),
    "E-posta ekleri": "E-mail attachments",
    "işlenmedi": "not processed",
    "inceleme bekliyor": "awaiting review",
    "Ekli faturayı aç": "Open attached invoice",
    "Ekli belgeyi aç": "Open attached document",
    "Yanıt taslağı": "Reply draft",
    "Bu e-posta için taslak üretilmedi (ör. spam).": "No draft was produced for this e-mail (e.g. spam).",
    "Göndermeden önce doldurun:": "Fill in before sending:",
    "[ONAY GEREKLİ: {0}]": "[ONAY GEREKLİ: {0}]",
    "Kaydet": "Save",
    "Onayı geri al": "Undo approval",
    "Onayla (gönderime hazır)": "Approve (ready to send)",
    "Metni kopyala": "Copy text",
    "Sistem bu yanıtı göndermez. Onayladıktan sonra metni kopyalayıp kendi e-posta programınızdan gönderin.": (
        "The system does not send this reply. After approving, copy the text and send it from your own "
        "e-mail program."
    ),
    "📚 Taslağın dayandığı kaynaklar": "📚 Sources the draft relied on",
    "Taslaktaki bilgiler şirket politikasından alındı. Göndermeden önce metni kaynakla karşılaştırın.": (
        "The information in the draft was taken from company policy. Compare the text with the source "
        "before sending."
    ),
    "Bu taslakta bilgi tabanından kaynak kullanılmadı; politika bilgisi içeren bir cümle varsa kendiniz doğrulayın.": (
        "No knowledge-base source was used in this draft; if a sentence contains policy information, verify "
        "it yourself."
    ),
    "E-posta kaydını kalıcı olarak sil": "Permanently delete the e-mail record",
    "Yeniden analiz et": "Re-analyze",
    "Yalnızca onaylanan faturalar": "Approved invoices only",
    "incelemede": "in review",
    "Siparişler": "Purchase orders",
    "Satın alma siparişlerinizi içe aktarın; gelen her fatura siparişle karşılaştırılır. Birim fiyat farkı, sipariş edilenden fazla faturalanan miktar ve siparişte olmayan kalem faturayı incelemeye düşürür. Siparişi olmayan tedarikçilerin faturaları etkilenmez.": "Import your purchase orders; every incoming invoice is compared with its order. A unit price difference, more quantity invoiced than ordered, or an item that is not on the order sends the invoice to review. Invoices from suppliers without orders are not affected.",
    "Excel veya CSV ile içe aktar": "Import from Excel or CSV",
    "Her satır bir sipariş kalemi. Gerekli sütunlar: Sipariş No, Ürün, Miktar. İsteğe bağlı: Sipariş Tarihi, Tedarikçi, VKN, Ürün Kodu, Birim, Birim Fiyat, Para Birimi. ERP'nizdeki farklı sütun adları (Stok Adı, Cari Unvan, Döviz…) de tanınır. Kayıtlı sipariş numaraları atlanır.": "One row per order line. Required columns: Order No, Product, Quantity. Optional: Order Date, Supplier, Tax ID, Product Code, Unit, Unit Price, Currency. Common ERP column names (in Turkish or English) are recognised. Order numbers that already exist are skipped.",
    "Örnek dosyayı indir": "Download sample file",
    "Fiyat geçmişi uyarısı: aynı tedarikçiden aynı ürün son faturaya göre %{0} üzerinde pahalıysa fatura incelemeye düşer.": "Price history alert: if the same product from the same supplier is more than {0}% above the last invoice, the invoice goes to review.",
    "Fiyat geçmişi uyarısı kapalı.": "Price history alert is off.",
    "Sipariş No": "Order No",
    "Tedarikçi": "Supplier",
    "Faturalar": "Invoices",
    "Faturalanan": "Invoiced",
    "Tamamlandı": "Completed",
    "Kısmen faturalandı": "Partly invoiced",
    "Sipariş silinsin mi? Faturalar silinmez.": "Delete this order? Invoices are not deleted.",
    "Henüz sipariş yok. Örnek dosyayı indirip kendi siparişlerinizle doldurabilir ya da ERP'nizden dışa aktardığınız listeyi yükleyebilirsiniz.": "No orders yet. Download the sample file and fill it in, or upload the list exported from your ERP.",
    "sipariş:": "order:",
    "Temel fatura": "Basic invoice",
    "İhracat faturası": "Export invoice",
    "e-Arşiv fatura": "e-Archive invoice",
    "Yolcu beraber fatura": "Tax-free (passenger) invoice",
    "Kamu faturası": "Public sector invoice",
    "Hal kayıt sistemi (HKS)": "Wholesale market (HKS)",
    "Enerji faturası": "Energy invoice",
    "İlaç / tıbbi cihaz": "Medicine / medical device",
    "Satış": "Sale",
    "İade": "Return",
    "Tevkifatlı": "With withholding",
    "İstisna": "Exempt",
    "Özel matrah": "Special tax base",
    "İhraç kayıtlı": "Export-registered",
    "SGK": "Social security (SGK)",
    "Komisyoncu": "Commission agent",
    "Tevkifat iadesi": "Withholding return",
    "Konaklama vergisi": "Accommodation tax",
    "Muhasebe aktarımı": "Accounting export",
    "Onaylanmış faturalar, kalem başına bir satır (proforma ve çeki listesi hariç). Logo, Mikro, Luca gibi programların “Excel'den fatura aktarma” ekranında sütunları bir kez eşleştirip içe alabilirsiniz.": "Approved invoices, one row per line item (pro formas and packing lists excluded). Map the columns once in your accounting software's “import invoices from Excel” screen (Logo, Mikro, Luca…).",
    "Fatura tarihi: başlangıç": "Invoice date: from",
    "bitiş": "to",
    "Excel indir": "Download Excel",
    "e-Fatura (XML)": "e-Invoice (XML)",
    "XML dosyasını indir": "Download the XML file",
    "Bilgiler doğrudan e-Fatura dosyasından okundu; yapay zekâ kullanılmadı.": "Read directly from the e-invoice file; no AI was used.",
    "ETTN": "ETTN (invoice UUID)",
    "Senaryo": "Scenario",
    "Fatura tipi": "Invoice type",
    "KDV oranları": "VAT rates",
    "GİB imzası bu panelde doğrulanmaz; imza kontrolü e-Fatura entegratörünüzde yapılır.": "The GİB signature is not verified here; your e-invoice provider checks it.",
    "Yeni belge yükle (PDF, e-Fatura XML veya ZIP; dosya başına en fazla 10 MB; birden fazla seçebilirsiniz)": "Upload documents (PDF, e-invoice XML or ZIP; up to 10 MB per file; multiple allowed)",
    "Uygulamada «QR kod tara» deyip aşağıdaki kodu okutun:": "In the app choose “scan QR code” and scan the code below:",
    "Okutamıyorsanız «anahtar girerek ekle» deyip şu anahtarı yazın:": "If you can't scan it, choose “enter a setup key” and type this key:",
    "Hesabım ve güvenlik": "My account and security",
    "Şifre değiştirme, iki adımlı doğrulama ve son giriş denemeleri.": "Change password, two-step verification and recent sign-in attempts.",
    "Doğrulama kodu": "Verification code",
    "İki adımlı doğrulama": "Two-step verification",
    "Telefonunuzdaki doğrulama uygulamasında görünen 6 haneli kodu yazın.": "Enter the 6-digit code shown in the verification app on your phone.",
    "Doğrula ve giriş yap": "Verify and sign in",
    "Telefonunuza erişemiyorsanız kurtarma kodlarınızdan birini yazabilirsiniz.": "If you can't reach your phone, you can enter one of your recovery codes.",
    "Baştan başla": "Start over",
    "Kurtarma kodlarınız": "Your recovery codes",
    "Bunları şimdi güvenli bir yere kaydedin; bir daha gösterilmez. Telefonunuza erişemezseniz her kod bir kez giriş yaptırır.": "Save these in a safe place now; they will not be shown again. If you can't reach your phone, each code signs you in once.",
    "Girişte şifrenin yanında telefonunuzdaki 6 haneli kod istenir. Kalan kurtarma kodu: {0}": "Sign-in asks for the 6-digit code on your phone as well as your password. Recovery codes left: {0}",
    "Şifreniz": "Your password",
    "Doğrulama ya da kurtarma kodu": "Verification or recovery code",
    "Doğrulamayı kapat": "Turn verification off",
    "Telefonunuza bir doğrulama uygulaması kurun (Google Authenticator, Microsoft Authenticator, Authy…).": "Install a verification app on your phone (Google Authenticator, Microsoft Authenticator, Authy…).",
    "Uygulamada «anahtar girerek ekle» deyip şu anahtarı yazın:": "In the app choose “enter a setup key” and type this key:",
    "Telefondan açıyorsanız": "If you are on your phone",
    "bu bağlantıya dokunun": "tap this link",
    "Uygulamanın gösterdiği 6 haneli kodu aşağıya yazın.": "Type the 6-digit code the app shows below.",
    "Doğrula ve aç": "Verify and turn on",
    "Şifreniz ele geçirilse bile hesabınıza girilemesin: girişte telefonunuzdaki 6 haneli kod da istenir. Önerilir.": "Even if your password is stolen, nobody can sign in: sign-in also asks for the 6-digit code on your phone. Recommended.",
    "Son giriş denemeleri": "Recent sign-in attempts",
    "Başarılı": "Successful",
    "Ayarlar": "Settings",
    "Günlük işiniz soldaki menüde. Bir kez ayarlanan ve ara sıra bakılan her şey burada.": "Your daily work is in the menu on the left. Everything you set up once and check now and then is here.",
    "Yapay zekâ sizin gibi çalışsın": "Make the AI work like you",
    "Bağlantılar ve sistem": "Connections and system",
    "Şirket adı, ne iş yaptığınız ve yanıt imzanız. Yapay zekâ e-postaları buna göre anlar.": "Company name, what you do and your reply signature. The AI understands e-mails based on this.",
    "Ödeme, iade, teslimat gibi koşullarınız. Yanıt taslakları fiyat ve süreyi yalnızca buradan alır.": "Your terms for payment, returns, delivery and so on. Reply drafts take prices and times only from here.",
    "Sistemin sizin gibi yazması: hitap, ton, kapanış ve imza.": "Make the system write like you: greeting, tone, closing and signature.",
    "Yapay zekânın kararlarından ne kadarını düzeltmek zorunda kaldığınızı gösterir.": "Shows how much of the AI's output you had to correct.",
    "Tekrar eden düzeltmelerinizden sistemin öğrendiği kurallar; yanlışsa kapatabilirsiniz.": "Rules the system learned from your repeated corrections; switch them off if they are wrong.",
    "Yanlış okunan bir belge ya da eksik bir özellik varsa buraya yazın.": "If a document was misread or a feature is missing, write it here.",
    "Posta kutusu, muhasebe aktarımı ve bildirimlerin bağlantı durumu.": "Connection status of the mailbox, accounting export and notifications.",
    "Servislerin durumu, yapay zekâ kullanımı ve sınırlar.": "Service status, AI usage and limits.",
    "Ekip arkadaşlarını ve rollerini yönetin.": "Manage your teammates and their roles.",
    "Bilgi tabanı": "Knowledge base",
    "Şirketinizin politikalarını ve koşullarını buraya yazın (ödeme vadesi, iade kuralı, teslimat süresi, fiyat koşulları…). Yapay zekâ yanıt taslaklarında fiyat, süre ve koşulu yalnızca buradan alır; burada olmayan bilgi için taslakta [ONAY GEREKLİ] bırakır. Hiçbir e-posta otomatik gönderilmez.": "Write your company's policies and terms here (payment terms, return rules, delivery times, pricing conditions…). In reply drafts the AI takes prices, times and terms only from here; for anything missing it leaves [ONAY GEREKLİ] in the draft. No e-mail is ever sent automatically.",
    "Maddeyi düzenle": "Edit item",
    "Yeni madde": "New item",
    "Başlık": "Title",
    "Metin": "Text",
    "Örn: Ödeme vadesi": "E.g. Payment terms",
    "Örn: Standart ödeme vadesi fatura tarihinden itibaren 30 gündür. Gecikmede aylık %2 faiz işletilir.": "E.g. Standard payment terms are 30 days from the invoice date. Late payments incur 2% interest per month.",
    "Vazgeç": "Cancel",
    "Maddeler": "Items",
    "Henüz madde yok. Bilgi tabanı boşken yanıt taslaklarında fiyat, vade ve koşul yerine [ONAY GEREKLİ] yazılır.": "No items yet. While the knowledge base is empty, reply drafts say [ONAY GEREKLİ] instead of prices, terms and conditions.",
    "Düzenle": "Edit",
    "Bu madde silinsin mi?": "Delete this item?",
    "Kurulum kodu": "Setup code",
    "Sunucuya başkası ilk ulaşıp kurulumu yapmasın diye gerekir. Kodu, sunucuyu kuran kişiden alın; kurulum bitince geçersiz olur.": "Required so that nobody else can reach the server first and complete the setup. Get the code from the person who installed the server; it becomes invalid once setup is finished.",
    "Bağlantı geçersiz": "Link is not valid",
    "Bu bağlantı daha önce kullanılmış ya da süresi dolmuş. Size gönderen kişiden yeni bir bağlantı isteyin.": "This link has already been used or has expired. Ask the person who sent it for a new one.",
    "Bu bağlantı yalnızca bir kez kullanılabilir.": "This link can be used only once.",
    "Hesap:": "Account:",
    "Şifre belirle": "Set password",
    "Şifreyi kaydet ve giriş yap": "Save password and sign in",
    "(boş bırakırsanız adınızdan oluşturulur)": "(generated from your name if left empty)",
    "(isteğe bağlı)": "(optional)",
    "Ad soyad": "Full name",
    "Arka planda çalışan servislerin durumu, yapay zekâ kullanımı ve sınırlar.": "Status of the background services, AI usage and limits.",
    "Birkaç bilgiyle başlayalım: şirketinizi tanıtın ve yönetici hesabınızı oluşturun. Yapay zekâ, yanıt taslaklarını bu bilgilere göre hazırlar.": "Let's start with a few details: introduce your company and create your admin account. The AI prepares reply drafts based on this information.",
    "Bu açıklama yapay zekâya şirketinizi tanıtır: e-postaları sizin işinize göre sınıflar, yanıtları şirket adınızla yazar. Kısa ve net olsun; gizli bilgi yazmayın.": "This description introduces your company to the AI: it classifies e-mails according to your business and writes replies in your company's name. Keep it short and clear; do not write confidential information.",
    "Devam etmeden önce şirket bilgilerinizi girin.": "Please enter your company details before continuing.",
    "Dışa aktarma ve API": "Export and API",
    "Hoş geldiniz": "Welcome",
    "Kurulum": "Setup",
    "Kurulumu tamamla": "Complete setup",
    "Ne iş yapıyorsunuz?": "What does your company do?",
    "Panelde görünen ad ve yapay zekânın yanıt taslaklarında kullandığı şirket bilgileri.": "The name shown in the panel and the company details the AI uses in reply drafts.",
    "Posta kutusunu bağlayın": "Connect a mailbox",
    "Sistem": "System",
    "Taslak yanıtlar bu ad ve ünvanla imzalanır. Gönderilmiş e-postalarınızdan öğrenilen yazım üslubu varsa o önceliklidir. Sistem hiçbir e-posta göndermez.": "Draft replies are signed with this name and title. If a writing style was learned from your sent e-mails, it takes precedence. The system never sends any e-mail.",
    "Yanıt imzası": "Reply signature",
    "Yönetici hesabı": "Admin account",
    "bir e-posta içe aktarın": "import an e-mail",
    "posta kutusunu bağlayın": "connect a mailbox",
    "Örn: Gıda ürünleri ithalatı ve toptan satışı. Müşterilerimiz market zincirleri ve restoranlar.": "E.g. Import and wholesale of food products. Our customers are supermarket chains and restaurants.",
    "Örn: Satın Alma Müdürü": "E.g. Purchasing Manager",
    "Ünvan": "Title",
    "Şifre (tekrar)": "Password (repeat)",
    "Şirket": "Company",
    "Şirket adı": "Company name",
    "Şirket bilgileri": "Company details",
    "Şirket e-posta adresi": "Company e-mail address",
    "Ayarlı değil: bağlamak için Entegrasyonlar sayfasına bakın.": "Not configured: see the Integrations page to connect one.",
    "E-posta posta kutusundan yeniden okunup yapay zekâ ile tekrar analiz edilecek (1 model çağrısı). Düzeltilmiş veya onaylanmış taslağınıza dokunulmaz. Devam edilsin mi?": (
        "The e-mail will be re-read from the mailbox and analyzed again by the AI (1 model call). "
        "A draft you edited or approved is left untouched. Continue?"
    ),
    # -- e-posta içe aktarma ---------------------------------------------------------------------------
    "E-posta içe aktar": "Import e-mail",
    "Kendi e-postanızı analiz ettirin: Gmail/Outlook'tan": "Have your own e-mail analyzed: from Gmail/Outlook,",
    ".eml": ".eml",
    "olarak kaydedin ya da metni yapıştırın. PDF ekler belge olarak işlenir. Hiçbir yanıt otomatik gönderilmez.": (
        "save it as a file, or paste the text. PDF attachments are processed as documents. No reply is "
        "sent automatically."
    ),
    "Demo: içe aktardığınız e-posta herkese görünür. Gerçek/kişisel veri yüklemeyin.": (
        "Demo: the e-mail you import is visible to everyone. Do not upload real or personal data."
    ),
    "1. .eml dosyası (birden fazla seçebilirsiniz)": "1. .eml file (you can select several)",
    "İçe aktar": "Import",
    "2. Ya da metni yapıştırın": "2. Or paste the text",
    "Gönderen (ör. Ad Soyad &lt;adres@firma.com&gt;)": "Sender (e.g. Jane Doe &lt;address@company.com&gt;)",
    "Konu": "Subject",
    "E-posta metni": "E-mail text",
    "Analiz et": "Analyze",
    # -- e-posta listesi -------------------------------------------------------------------------------
    "Gelen kutusundaki e-postaların yapay zekâ analizi. Bir e-postaya tıklayınca özet ve yanıt taslağı açılır.": (
        "AI analysis of the e-mails in the inbox. Click an e-mail to open its summary and reply draft."
    ),
    "Toplam": "Total",
    "Acil": "Urgent",
    "İnsan gereken": "Needs a human",
    "Onay bekleyen taslak": "Drafts awaiting approval",
    "E-posta servisine ulaşılamadı ({0}).": "The e-mail service could not be reached ({0}).",
    "Konu, gönderen veya adres ara": "Search subject, sender…",
    "Tüm kategoriler": "All categories",
    "Tüm öncelikler": "All priorities",
    "İnsan gereken: hepsi": "Needs a human: all",
    "Yalnızca insan gerekenler": "Only those needing a human",
    "Otomatik işlenebilenler": "Those that can be processed automatically",
    "Filtrele": "Filter",
    "+ E-posta içe aktar": "+ Import e-mail",
    "Temizle": "Clear",
    "Zaman": "Time",
    "Gönderen": "Sender",
    "Konu ve özet": "Subject and summary",
    "Durum": "Status",
    "PDF eki": "PDF attachment",
    "Taslak hazır": "Draft ready",
    "Taslak onaylı": "Draft approved",
    "İnsan gerekli": "Human needed",
    "E-posta yok.": "No e-mails.",
    "sayfasından örnek e-postaları gönderin.": "page.",
    # -- geri bildirim ---------------------------------------------------------------------------------
    "Yanlış okunan bir belge, eksik bir özellik ya da aklınıza takılan bir şey varsa buraya yazın.": (
        "If a document was read wrongly, a feature is missing or something is unclear, write it here."
    ),
    "Hangi sayfa/belge? (isteğe bağlı)": "Which page/document? (optional)",
    "Ne oldu, ne bekliyordunuz?": "What happened, and what did you expect?",
    "Gönder": "Send",
    "Kim": "Who",
    "Tür": "Type",
    "Sayfa": "Page",
    "Mesaj": "Message",
    "Henüz geri bildirim yok.": "No feedback yet.",
    "Geri aç": "Reopen",
    "Çözüldü": "Resolved",
    # -- belgeler --------------------------------------------------------------------------------------
    "Yüklenen fatura, proforma ve packing list'ler. İnceleme bekleyenleri açıp alanları kontrol edin, sonra onaylayın.": (
        "Uploaded invoices, proformas and packing lists. Open the ones awaiting review, check the fields, "
        "then approve."
    ),
    "İşlenen belge": "Documents processed",
    "Otomatik onay oranı": "Auto-approval rate",
    "İnceleme bekleyen": "Awaiting review",
    "İşlenemeyen": "Failed",
    "Yeni belge yükle (PDF veya ZIP; PDF başına en fazla 10 MB; birden fazla seçebilirsiniz)": (
        "Upload new documents (PDF or ZIP; up to 10 MB per PDF; you can select several)"
    ),
    "Demo: yüklediğiniz dosya herkese görünür. Yalnızca sentetik/örnek belge yükleyin.": (
        "Demo: the file you upload is visible to everyone. Upload only synthetic/sample documents."
    ),
    "Yükle ve işle": "Upload and process",
    "Ara (dosya, belge no, satıcı)": "Search (file, document no., seller)",
    "Tümü": "All",
    "Belge tarihi (başlangıç)": "Document date (from)",
    "Belge tarihi (bitiş)": "Document date (to)",
    "İlk 300 kayıt gösteriliyor; aramayı daraltın.": "Showing the first 300 records; narrow the search.",
    "Dosya": "File",
    "Belge no": "Document no.",
    "Satıcı": "Seller",
    "Tutar": "Amount",
    "Bu filtreyle eşleşen belge yok.": "No documents match this filter.",
    "Belge yok. Bir PDF yükleyin.": "No documents. Upload a PDF.",
    # -- giriş -----------------------------------------------------------------------------------------
    "Giriş": "Log in",
    "Giriş yap": "Log in",
    "LLM_PRICE_INPUT_PER_MTOK": "LLM_PRICE_INPUT_PER_MTOK",
    "LLM_PRICE_OUTPUT_PER_MTOK": "LLM_PRICE_OUTPUT_PER_MTOK",
    "Hesabınızla giriş yapın.": "Log in with your account.",
    "Kullanıcı adı": "Username",
    "Şifre": "Password",
    "Erişim şifresini girin.": "Enter the access password.",
    "Şifre, kurulum klasöründeki": "The password is in the",
    ".env": ".env",
    "dosyasında": "file in the installation folder, on the",
    "API_TOKEN": "API_TOKEN",
    "satırındadır.": "line.",
    "Erişim şifresi": "Access password",
    "Demo şifresi": "Demo password",
    "Demo kurulumunda varsayılan şifre": "Default password in the demo setup",
    # -- genel bakış -----------------------------------------------------------------------------------
    "{0} belge": "{0} documents",
    "onayınızı bekliyor.": "are waiting for your approval.",
    "Onay bekleyen belge yok.": "No documents are waiting for approval.",
    "{0} e-posta": "{0} e-mails",
    "insan müdahalesi istiyor.": "need human intervention.",
    "+ Belge yükle": "+ Upload document",
    "Belge iş hattı": "Document pipeline",
    "Okunamadı": "Unreadable",
    "İnceleme bekliyor": "Awaiting review",
    "Otomatik onaylı": "Auto-approved",
    "İnsan onayladı": "Approved by a human",
    "Reddedildi": "Rejected",
    "Dikkat gerektirenler": "Needs attention",
    "Tümünü gör": "View all",
    "İşlenemedi": "Processing failed",
    "Okunamadı, elle girin": "Unreadable, enter by hand",
    "Güven %{0}": "Confidence {0}%",
    "satıcı okunamadı": "seller not readable",
    "Şu an dikkat gerektiren belge yok.": "No documents need attention right now.",
    "Yaklaşan ödeme vadeleri": "Upcoming payment due dates",
    "Önümüzdeki 30 gün ve vadesi geçenler": "Next 30 days and overdue",
    "{0} gün geçti": "{0} days overdue",
    "{0} gün kaldı": "{0} days left",
    "{0} gün": "{0} days",
    "Yaklaşan vade yok.": "No upcoming due dates.",
    "E-posta servisine ulaşılamadı.": "The e-mail service could not be reached. Check its status on the",
    "sayfasından durumu kontrol edin.": "page.",
    "Henüz e-posta yok.": "No e-mails yet.",
    "Bir e-posta içe aktarın": "Import an e-mail",
    "ya da": "or",
    "örnek e-postaları yükleyin": "load the sample e-mails",
    "Acil e-posta yok.": "No urgent e-mails.",
    "Demoyu hızlı dene": "Try the demo quickly",
    "Tedarikçi e-postasını açın, ekli faturadaki toplam uyuşmazlığını inceleyin ve yanıt taslağına dönün.": (
        "Open the supplier e-mail, inspect the total mismatch in the attached invoice, and go back to the "
        "reply draft."
    ),
    "Örnek faturayı incele": "Review sample invoice",
    # -- belge inceleme --------------------------------------------------------------------------------
    "Belge #{0}": "Document #{0}",
    "← Belgelere dön": "← Back to documents",
    "Belge #{0} · {1}": "Document #{0} · {1}",
    "{0} · okuma: {1} · model: {2}": "{0} · reading: {1} · model: {2}",
    "metin katmanı": "text layer",
    "görüntü": "image",
    "· genel güven: %{0}": "· overall confidence: {0}%",
    "· kaynak: {0}": "· source: {0}",
    "Kaynak e-postayı aç": "Open source e-mail",
    "İşlenemedi: {0}": "Processing failed: {0}",
    "Önizleme (1. sayfa)": "Preview (page 1)",
    "PDF'i yeni sekmede aç": "Open PDF in a new tab",
    "{0} ilk sayfa önizlemesi": "{0} first page preview",
    "güven %{0}": "confidence {0}%",
    "Doğrulama sorunları ({0})": "Validation issues ({0})",
    "Kalemler": "Line items",
    "Kalem bulunamadı.": "No line items found.",
    "Onayla": "Approve",
    "Reddet": "Reject",
    "Bu belge düzenlenemez (durum: {0}).": "This document cannot be edited (status: {0}).",
    "Belgeyi kalıcı olarak sil": "Permanently delete the document",
    "Denetim kaydı": "Audit log",
    "Kayıt yok.": "No records.",
    "Çözülmemiş doğrulama sorunları var. Yine de onaylıyor musun?": (
        "There are unresolved validation issues. Approve anyway?"
    ),
    "Belge reddedilsin mi?": "Reject this document?",
    "Bu belge ve PDF dosyası KALICI olarak silinecek; denetim kaydındaki alan değerleri de silinir. Geri alınamaz. Devam edilsin mi?": (
        "This document and its PDF file will be PERMANENTLY deleted; the field values in the audit log are "
        "deleted too. This cannot be undone. Continue?"
    ),
    "Taslakta hâlâ doldurulmamış [ONAY GEREKLİ] alanları var. Yine de onaylıyor musunuz?": (
        "The draft still has unfilled [ONAY GEREKLİ] fields. Approve anyway?"
    ),
    "Bu e-posta kaydı, yanıt taslağı ve .eml dosyası KALICI olarak silinecek. Geri alınamaz. Devam edilsin mi?": (
        "This e-mail record, its reply draft and the .eml file will be PERMANENTLY deleted. This cannot be "
        "undone. Continue?"
    ),
    # -- arama -----------------------------------------------------------------------------------------
    "Arama": "Search",
    "Firma, belge no, ürün, e-posta konusu, gönderen adı veya adresi…": (
        "Company, document no., product, e-mail subject, sender name or address…"
    ),
    "Ara": "Search",
    "Bir firma adı, belge numarası, ürün adı ya da e-posta konusu yazın. Belgelerde, belge kalemlerinde ve e-postalarda aranır.": (
        "Type a company name, document number, product name or e-mail subject. Documents, line items and "
        "e-mails are searched."
    ),
    "En az 2 karakter yazın.": "Type at least 2 characters.",
    "“{0}” için sonuç bulunamadı.": "No results found for “{0}”.",
    "Firmalar": "Companies",
    "· son belge tarihi {0}": "· latest document date {0}",
    "Belgeler ({0})": "Documents ({0})",
    "Belge kalemlerinde ({0})": "In line items ({0})",
    "E-postalar ({0})": "E-mails ({0})",
    "E-posta servisine ulaşılamadığı için e-postalar aranamadı.": (
        "E-mails could not be searched because the e-mail service could not be reached."
    ),
    # -- sistem ----------------------------------------------------------------------------------------
    "Arka planda çalışan servislerin durumu ve demoyu denemek için düğmeler.": (
        "The status of the background services and buttons to try the demo."
    ),
    "Servis durumu": "Service status",
    "bu demoda kapalı": "disabled in this demo",
    "çalışıyor": "running",
    "ulaşılamıyor": "unreachable",
    "Servise ulaşılamadı": "Service could not be reached",
    "Servis zamanında yanıt vermedi": "The service did not respond in time",
    "Güvenlik: örnek e-postalar yalnızca yerel Mailpit'e gönderilebilir.": "Security: sample e-mails can only be sent to a local Mailpit.",
    "Örnek e-posta verisi bulunamadı (sample-data/emails).": "Sample e-mail data not found (sample-data/emails).",
    "Mailpit SMTP sunucusuna ulaşılamadı": "Could not reach the Mailpit SMTP server",
    "Kayıtlı e-posta:": "E-mails stored:",
    "· son işlenen:": "· last processed:",
    "· Mailpit'te işlenmeyi bekleyen:": "· waiting in Mailpit:",
    "Tek faturalık demo": "Single-invoice demo",
    "Toplu e-posta demosu": "Bulk e-mail demo",
    "Bir tedarikçi e-postasının, PDF ekinin ve yanıt taslağının panelde nerede göründüğünü takip edin.": (
        "Follow where a supplier e-mail, its PDF attachment and the reply draft appear in the panel."
    ),
    "Örnek e-postaları yükleyin. 60 örneğin 4'ünde PDF fatura eki vardır.": (
        "Load the sample e-mails. 4 of the 60 samples have a PDF invoice attached."
    ),
    "Anında": "Instantly, in the",
    "Yaklaşık 1–3 dakika sonra": "After about 1–3 minutes, in the",
    "bölümünden bir e-posta açın ve varsa yanıt taslağına bakın.": (
        "section, open an e-mail and look at its reply draft, if any."
    ),
    "bölümünde işlenen PDF'leri ve varsa inceleme bekleyen faturaları açın.": (
        "section, open the processed PDFs and any invoices awaiting review."
    ),
    "Örnek e-postaları yükle": "Load sample e-mails",
    "Örnekler doğrudan işlenir ve zaten yüklü olanlar tekrar eklenmez.": (
        "Samples are processed directly and those already loaded are not added again."
    ),
    "E-postalar yalnızca yerel test sunucusuna (Mailpit) gider.": (
        "E-mails go only to the local test server (Mailpit)."
    ),
    "Dışarı hiçbir e-posta çıkmaz. Belgeler için Belgeler sayfasından PDF yükleyebilirsiniz.": (
        "No e-mail leaves the system. For documents, you can upload PDFs on the Documents page."
    ),
    "Test gelen kutusu temizlenip 60 örnek e-posta gönderilecek. Devam edilsin mi?": (
        "The test inbox will be cleared and 60 sample e-mails will be sent. Continue?"
    ),
    "LLM kullanımı ve maliyet": "LLM usage and cost",
    "(e-posta analizi)": "(e-mail analysis)",
    "Token ölçülen e-posta": "E-mails with measured tokens",
    "E-posta başına ort. token": "Avg. tokens per e-mail",
    "Toplam token (giriş / çıkış)": "Total tokens (input / output)",
    "Ort. süre": "Avg. duration",
    "{0} sn": "{0} s",
    "Tahmini toplam maliyet:": "Estimated total cost:",
    "· e-posta başına": "· per e-mail",
    "Tahmini maliyet gösterilmiyor: model fiyatı ayarlanmadı (": "Estimated cost is not shown: the model price is not set (",
    "ve": "and",
    "Henüz token ölçümü yok: kayıtlı e-postalar token bildirmeyen bir sağlayıcıyla (ör. mock) veya bu özellikten önce işlendi.": (
        "No token measurements yet: the stored e-mails were processed with a provider that does not report "
        "tokens (e.g. mock) or before this feature existed."
    ),
    "Ortalama süre: {0} sn.": "Average duration: {0} s.",
    'Embedding çağrıları ve evrak işleme dahil değil. Ücretsiz katmanda gerçek maliyet 0\'dır; fiyat girilirse "liste fiyatı eşdeğeri" gösterilir.': (
        "Embedding calls and document processing are not included. On a free tier the real cost is 0; if a "
        'price is entered, a "list-price equivalent" is shown.'
    ),
    "Kullanım sınırları": "Usage limits",
    "(canlı demo koruması)": "(live demo protection)",
    "Günlük yapay zekâ bütçesi ({0}): çağrı": "Daily AI budget ({0}): calls",
    "· token": "· tokens",
    "Bütçe doldu: yeni yapay zekâ çağrıları yarına kadar reddedilir": (
        "Budget used up: new AI calls are rejected until tomorrow"
    ),
    "Günlük bütçe ayarlı değil (": "No daily budget is set (",
    "LLM_DAILY_CALL_LIMIT": "LLM_DAILY_CALL_LIMIT",
    "LLM_DAILY_TOKEN_LIMIT": "LLM_DAILY_TOKEN_LIMIT",
    "); yapay zekâ çağrıları sınırsız.": "); AI calls are unlimited.",
    "Sınırlayıcı sizi şu adresle görüyor:": "The limiter sees you as this address:",
    "(vekil arkasında": "(behind a proxy, if",
    "TRUST_PROXY=1": "TRUST_PROXY=1",
    "yoksa herkes aynı adresle görünür)": "is missing, everyone appears with the same address)",
    "Hız sınırı:": "Rate limit:",
    "LLM çağıran işlemler IP başına dakikada": "operations that call the LLM, per IP per minute:",
    "kapalı (": "off (",
    "RATE_LIMIT_PER_MINUTE": "RATE_LIMIT_PER_MINUTE",
    "· hatalı giriş: IP başına dakikada": "· failed logins: per IP per minute:",
    "deneme.": "attempts.",
    "Geliştirici araçları": "Developer tools",
    "(günlük kullanımda gerekmez)": "(not needed for daily use)",
    "Mailpit": "Mailpit",
    "— test e-posta sunucusu; gerçek kullanımda şirketin Outlook/Gmail hesabı olur.": (
        "— test e-mail server; in real use this would be the company's Outlook/Gmail account."
    ),
    "n8n": "n8n",
    "— otomasyon akışları; ilk açılışta yerel bir hesap oluşturmanızı ister.": (
        "— automation flows; on first launch it asks you to create a local account."
    ),
    "Panel API dokümanı": "Panel API docs",
    "Excel çıktısı": "Excel export",
    "CSV çıktısı": "CSV export",
    # -- kullanıcılar ----------------------------------------------------------------------------------
    "Panele girebilecek kişiler. Yapılan her değişiklik denetim kaydına yazılır.": (
        "People who can log in to the panel. Every change is written to the audit log."
    ),
    "Kullanıcı": "User",
    "Rol": "Role",
    "Son giriş": "Last login",
    "İşlemler": "Actions",
    "Etkin": "Active",
    "Devre dışı": "Disabled",
    "Devre dışı bırak": "Disable",
    "Etkinleştir": "Enable",
    "Yeni şifre": "New password",
    "Şifreyi sıfırla": "Reset password",
    "Yeni kullanıcı": "New user",
    "kullanıcı adı": "username",
    "Ekle": "Add",
    "Kullanıcı adı: küçük harf, rakam, nokta, tire, alt çizgi (3-40 karakter). Son etkin yönetici devre dışı bırakılamaz.": (
        "Username: lowercase letters, digits, dot, hyphen, underscore (3-40 characters). The last active "
        "admin cannot be disabled."
    ),
    # -- Python'da üretilen etiketler ------------------------------------------------------------------
    "Onaylandı": "Approved",
    "Ticari fatura": "Commercial invoice",
    "Proforma fatura": "Proforma invoice",
    "Packing list": "Packing list",
    "Teklif talebi": "Quote request",
    "Sipariş": "Order",
    "Sevkiyat / Gümrük": "Shipping / Customs",
    "Ödeme / Finans": "Payment / Finance",
    "Şikayet": "Complaint",
    "Bilgi": "Information",
    "Bildirim": "Notification",
    "Spam": "Spam",
    "Normal": "Normal",
    "Düşük": "Low",
    "Taslak": "Draft",
    "Onaylandı (gönderime hazır)": "Approved (ready to send)",
    "düşük güven": "low confidence",
    "iki konu": "two topics",
    "kızgın müşteri": "angry customer",
    "taslakta doğrulanamayan bilgi": "unverifiable information in the draft",
    "olası prompt injection (e-postada modele yönelik talimat)": (
        "possible prompt injection (an instruction aimed at the model in the e-mail)"
    ),
    "Günaydın": "Good morning",
    "İyi günler": "Good afternoon",
    "İyi akşamlar": "Good evening",
    "Hata bildirimi": "Bug report",
    "Öneri": "Suggestion",
    "Soru": "Question",
    "Yönetici": "Admin",
    "İnceleyici (düzeltir, onaylar)": "Reviewer (corrects, approves)",
    "İzleyici (salt okunur)": "Viewer (read-only)",
    "Belge türü": "Document type",
    "Belge tarihi": "Document date",
    "Ödeme vadesi": "Payment due date",
    "Para birimi": "Currency",
    "Satıcı vergi no": "Seller tax no.",
    "Alıcı": "Buyer",
    "Alıcı vergi no": "Buyer tax no.",
    "Yükleme limanı": "Port of loading",
    "Varış limanı": "Port of discharge",
    "Koli sayısı": "Package count",
    "Brüt ağırlık (kg)": "Gross weight (kg)",
    "Net ağırlık (kg)": "Net weight (kg)",
    "Ara toplam": "Subtotal",
    "KDV tutarı": "VAT amount",
    "Genel toplam": "Grand total",
    "Açıklama": "Description",
    "GTİP": "HS code",
    "Birim": "Unit",
    "Birim fiyat": "Unit price",
    "Panel ve evrak işleme": "Panel and document processing",
    "E-posta analiz servisi": "E-mail analysis service",
    "Mailpit ve n8n": "Mailpit and n8n",
    "Belge": "Document",
    "Taraflar": "Parties",
    "Sevkiyat": "Shipping",
    "Tutarlar": "Amounts",
    "Bu sayfa çalışıyor.": "This page is working.",
    "Gelen kutusunu her dakika işler, her gün 18:00'de özet üretir.": (
        "Processes the inbox every minute and produces a summary every day at 18:00."
    ),
    "Bu herkese açık demoda kapalı: örnek veri doğrudan yüklenir. Tam kurulumda (Docker Compose) gelen kutusunu n8n her dakika işler.": (
        "Disabled in this public demo: sample data is loaded directly. In the full setup (Docker Compose), "
        "n8n processes the inbox every minute."
    ),
    # -- uyarı ve hata mesajları -----------------------------------------------------------------------
    "Geçersiz durum.": "Invalid status.",
    "Taslak onaylandı: gönderime hazır. Sistem göndermez; e-posta programınızdan gönderin.": (
        "Draft approved: ready to send. The system does not send; send it from your e-mail program."
    ),
    "Taslak geri alındı.": "Draft approval undone.",
    "Herkese açık demoda silme kapalıdır.": "Deleting is disabled in the public demo.",
    "E-posta kaydı ve taslağı kalıcı olarak silindi. Bağlı belgeler Belgeler sayfasında kalır.": (
        "The e-mail record and its draft were permanently deleted. Linked documents remain on the Documents "
        "page."
    ),
    "Örnek tedarikçi e-postası. Ekli faturayı açıp toplam kontrolüne bakın, ardından yanıt taslağına dönün.": (
        "Sample supplier e-mail. Open the attached invoice and look at the total check, then return to the "
        "reply draft."
    ),
    "Örnek e-postalar zaten yüklü; bir şey eklenmedi.": "The sample e-mails are already loaded; nothing was added.",
    "{0} yeni örnek e-posta işlendi.": "{0} new sample e-mails were processed.",
    "{0} E-postalar sayfasından bakabilirsiniz.": "{0} You can look at them on the E-mails page.",
    "Belge kalıcı olarak silindi.": "The document was permanently deleted.",
    "Dosya seçilmedi.": "No file selected.",
    "Tek seferde en fazla {0} dosya işlenir; fazlası atlandı.": (
        "At most {0} files are processed at once; the rest were skipped."
    ),
    "{0} belge işlendi: {1} otomatik onaylı, {2} inceleme bekliyor.": (
        "{0} documents processed: {1} auto-approved, {2} awaiting review."
    ),
    "{0} belge işlendi: {1} otomatik onaylı, {2} inceleme bekliyor, {3} işlenemedi.": (
        "{0} documents processed: {1} auto-approved, {2} awaiting review, {3} failed."
    ),
    "{0} alan güncellendi": "{0} fields updated",
    "Kullanıcı adı veya şifre hatalı.": "Wrong username or password.",
    "Şifre hatalı.": "Wrong password.",
    "Mesaj boş olamaz.": "The message cannot be empty.",
    "Çok fazla geri bildirim gönderdiniz; lütfen bekleyin.": "You have sent too much feedback; please wait.",
    "Teşekkürler, geri bildiriminiz kaydedildi.": "Thank you, your feedback has been saved.",
    "Şifre kullanıcı adıyla aynı olamaz.": "The password cannot be the same as the username.",
    "Şifre boşlukla başlayıp bitemez.": "The password cannot start or end with a space.",
    "Geçersiz rol.": "Invalid role.",
    "Bu kullanıcı adı zaten kayıtlı.": "This username is already registered.",
    "Son etkin yönetici devre dışı bırakılamaz.": "The last active admin cannot be disabled.",
    "Son etkin yöneticinin rolü değiştirilemez.": "The role of the last active admin cannot be changed.",
    "Şifre en az {0} karakter olmalı.": "The password must be at least {0} characters.",
    "Kullanıcı adı 3-40 karakter olmalı: küçük harf, rakam, nokta, tire veya alt çizgi.": (
        "The username must be 3-40 characters: lowercase letters, digits, dot, hyphen or underscore."
    ),
    "Geçersiz veya eksik kimlik bilgisi": "Invalid or missing credentials",
    "Bu işlem için yetkiniz yok (salt okunur hesap).": "You are not authorized for this action (read-only account).",
    "Bu işlem yalnızca yöneticiler içindir.": "This action is for admins only.",
    "Bu sayfa yalnızca yöneticiler içindir.": "This page is for admins only.",
    "Belge bulunamadı": "Document not found",
    "PDF dosyası bulunamadı": "PDF file not found",
    "Önizleme oluşturulamadı": "The preview could not be created",
    "Yalnızca PDF dosyaları kabul edilir": "Only PDF files are accepted",
    "Yalnızca inceleme bekleyen belgeler düzenlenebilir.": "Only documents awaiting review can be edited.",
    "Yalnızca inceleme bekleyen belgeler onaylanabilir.": "Only documents awaiting review can be approved.",
    "Yalnızca inceleme bekleyen belgeler reddedilebilir.": "Only documents awaiting review can be rejected.",
    # -- sahte (mock) modelin sabit çıktıları ---------------------------------------------------------
    "{0} fiyat teklifi veya fiyat bilgisi talep ediyor. {1}": "{0} asks for a quotation or price information. {1}",
    "{0} sipariş veriyor veya mevcut bir siparişi onaylıyor. {1}": "{0} places or confirms an order. {1}",
    "{0} sevkiyat veya gümrük işlemleri hakkında yazıyor. {1}": "{0} writes about a shipment or customs clearance. {1}",
    "{0} ödeme veya fatura konusunda yazıyor. {1}": "{0} writes about a payment or an invoice. {1}",
    "{0} şikayette bulunuyor. {1}": "{0} files a complaint. {1}",
    "{0} bilgi talep ediyor veya bir görüşme öneriyor. {1}": "{0} asks for information or proposes a meeting. {1}",
    "{0} istenmeyen ve alakasız bir mesaj gönderdi. {1}": "{0} sent an unsolicited, irrelevant message. {1}",
    "Fiyat ve teslim koşullarını teyit edip teklifi hazırla.": "Confirm the price and delivery terms and prepare the quote.",
    "Stok ve teslim tarihini kontrol edip siparişi onayla.": "Check stock and the delivery date, then confirm the order.",
    "Lojistik/gümrük ekibine ilet ve güncel durumu teyit et.": "Forward to the logistics/customs team and confirm the current status.",
    "Finans ekibine ilet; vade ve ödeme kaydını kontrol et.": "Forward to the finance team; check the due date and payment record.",
    "Müşteri ilişkileri sorumlusuna ilet ve çözüm planı hazırla.": "Forward to customer relations and prepare a resolution plan.",
    "İstenen bilgi veya belgeyi hazırlayıp yanıtla.": "Prepare the requested information or document and reply.",
    "Spam olarak işaretle ve arşivle.": "Mark as spam and archive.",
    "LLM sağlayıcısı: {0}": "LLM provider: {0}",
    "{0} e-posta, {1} okunmamış": "{0} e-mails, {1} unread",
    # -- doğrulama sorunları (belgeyle birlikte saklanan Türkçe mesajlar) -------------------------------
    "Belge türü tanınmadı.": "The document type was not recognized.",
    "Zorunlu alan bulunamadı: {0}.": "Required field not found: {0}.",
    "Kalem tablosu bulunamadı.": "The line-item table was not found.",
    "Belge tarihi geçerli bir tarih değil.": "The document date is not a valid date.",
    "Belge tarihi gelecekte görünüyor.": "The document date appears to be in the future.",
    "Ödeme vadesi geçerli bir tarih değil.": "The payment due date is not a valid date.",
    "Vade tarihi belge tarihinden önce.": "The due date is before the document date.",
    "Para birimi ISO koduna uymuyor: {0}.": "The currency does not match an ISO code: {0}.",
    "Bilinmeyen Incoterms: {0}.": "Unknown Incoterms: {0}.",
    "Bu belge numarası bu satıcı için daha önce işlendi (mükerrer).": (
        "This document number was already processed for this seller (duplicate)."
    ),
    "HS kodu biçimi geçersiz: {0}.": "Invalid HS code format: {0}.",
    "Miktar sıfır veya negatif.": "The quantity is zero or negative.",
    "Kalem {0}: miktar × birim fiyat toplamla uyuşmuyor.": "Line {0}: quantity × unit price does not match the total.",
    "Kalem toplamı ({0}) ara toplamla ({1}) uyuşmuyor.": "The sum of the lines ({0}) does not match the subtotal ({1}).",
    "Ara toplam + KDV ({0}) genel toplamla ({1}) uyuşmuyor.": "Subtotal + VAT ({0}) does not match the grand total ({1}).",
    "KDV oranı olağandışı (%{0}).": "The VAT rate is unusual ({0}%).",
    "Net ağırlık brüt ağırlıktan büyük olamaz.": "Net weight cannot be greater than gross weight.",
    "Koli sayısı pozitif tam sayı olmalı.": "The package count must be a positive integer.",
    "Metin katmanında sayfada görünmeyen {0} karakter var (beyaz, çok küçük veya sayfa dışı yazı). Model bu metni görmedi; belgeyi gözle ve dosya olarak kontrol edin.": (
        "The text layer contains {0} characters that are not visible on the page (white, tiny or off-page "
        "text). The model did not see this text; check the document by eye and as a file."
    ),
    "Belgede yapay zekâya hitap eden {0} talimat benzeri ifade bulundu ve çıkarıldı. Çıkarılan değerleri belgeyle karşılaştırın.": (
        "{0} instruction-like phrases addressed to the AI were found in the document and removed. Compare "
        "the extracted values with the document."
    ),
    "Taranmış belge: değer görüntüden okundu, OCR hatası olabilir; gözle doğrulayın.": (
        "Scanned document: the value was read from the image and may contain an OCR error; verify by eye."
    ),
    "Tutar belgenin metninde bulunamadı; model değeri değiştirmiş olabilir.": (
        "The amount was not found in the document text; the model may have altered the value."
    ),
    "Değer belgenin metninde bulunamadı; model değeri değiştirmiş olabilir.": (
        "The value was not found in the document text; the model may have altered it."
    ),
}

# -- gerçek kullanım özellikleri: firmalar, öğrenilen kurallar, entegrasyonlar ------------------------
EN.update(
    {
        "Firmalar": "Companies",
        "Öğrenilen kurallar": "Learned rules",
        "Entegrasyonlar": "Integrations",
        "Kayıtlı firmalar": "Registered companies",
        "Tedarikçilerinizi kaydedin: belgedeki satıcı adı yazım farkına bakılmadan (Ltd., Şti., GmbH… ekleri atılarak) ve vergi numarasıyla tanınır. Vergi numarası kayıtlıdan farklıysa belge incelemeye düşer.": "Register your suppliers: the seller on a document is recognized regardless of spelling (legal suffixes such as Ltd., GmbH, S.r.l. are ignored) and by tax number. If the tax number differs from the registered one, the document goes to review.",
        "Katı mod açık: kayıtlı olmayan satıcıdan gelen belgeler incelemeye düşer.": "Strict mode is on: documents from an unregistered seller go to review.",
        "Firma ekle": "Add company",
        "Firma adı": "Company name",
        "Vergi no (isteğe bağlı)": "Tax no. (optional)",
        "Diğer yazımlar, her satıra bir tane (isteğe bağlı)": "Other spellings, one per line (optional)",
        "CSV ile toplu ekle": "Bulk add from CSV",
        "Her satır: firma adı;vergi no (noktalı virgül veya virgül). İlk satır başlık olabilir.": "One company per line: name;tax no. (semicolon or comma). The first line may be a header.",
        "İçe aktar": "Import",
        "{0} belge henüz bir kayıtlı firmayla eşleşmedi.": "{0} documents are not matched to a registered company yet.",
        "Şimdi yeniden eşle": "Match again now",
        "Firma": "Company",
        "Vergi no": "Tax no.",
        "Diğer yazımlar": "Other spellings",
        "Kaynak": "Source",
        "Elle": "Manual",
        "CSV": "CSV",
        "Onaylı belge": "Approved document",
        "Sil": "Delete",
        "Firma kaydı silinsin mi? Belgeleri silinmez.": "Delete this company record? Its documents are not deleted.",
        "Henüz kayıtlı firma yok. Bir belgeyi onayladığınızda satıcısı otomatik eklenir.": "No registered companies yet. When you approve a document, its seller is added automatically.",
        "Aynı firmayı birleştir:": "Merge duplicate company:",
        "firmasını şuna kat:": "into:",
        "Birleştir": "Merge",
        "Birinci firma silinir, belgeleri ikinciye taşınır. Devam edilsin mi?": "The first company is deleted and its documents move to the second. Continue?",
        "Öğrenilen düzeltmeler": "Learned corrections",
        "Bir satıcının belgesinde aynı hatayı {0} kez düzelttiğinizde sistem bunu hatırlar ve sonraki belgelerde kendiliğinden uygular. Uygulanan her düzeltme belgenin denetim kaydında görünür; yanlışsa kuralı buradan kapatabilirsiniz.": "When you fix the same mistake {0} times on a seller's documents, the system remembers it and applies the fix to later documents. Every applied fix shows in the document's audit log; if it is wrong, turn the rule off here.",
        "Öğrenme kapalı (LEARNING_ENABLED=0): kurallar toplanır ama uygulanmaz.": "Learning is off (LEARNING_ENABLED=0): rules are collected but not applied.",
        "Kural": "Rule",
        "Görülme": "Seen",
        "Uygulanma": "Applied",
        "Tarihte gün ile ay yer değiştirmiş": "Day and month swapped in the date",
        "Kapalı": "Off",
        "Uygulanıyor": "Active",
        "Öğreniyor ({0}/{1})": "Learning ({0}/{1})",
        "Aç": "Turn on",
        "Kapat": "Turn off",
        "Henüz öğrenilmiş bir düzeltme yok. Bir belgede para birimi, birim veya limanı düzeltip kaydettiğinizde burada görünür.": "Nothing learned yet. When you correct a currency, unit or port on a document and save, it shows up here.",
        "Belgelerin dışarıya akışı ve otomatik alımı. Ayarlar ortam değişkenleriyle yapılır (docs/OZELLIKLER.md).": "How documents flow out and how they are picked up automatically. Configured with environment variables (docs/OZELLIKLER.md).",
        "Muhasebe / ERP aktarımı": "Accounting / ERP export",
        "Onaylanan her belge JSON olarak şu adrese gönderilir:": "Every approved document is sent as JSON to:",
        "İmzalı (HMAC-SHA256)": "Signed (HMAC-SHA256)",
        "İmzasız: EXPORT_WEBHOOK_SECRET ile imza ekleyebilirsiniz.": "Unsigned: you can add a signature with EXPORT_WEBHOOK_SECRET.",
        "Onaylı tüm belgeler (daha önce gönderilmemiş olanlar) kuyruğa alınsın mı?": "Queue all approved documents that were not sent before?",
        "Geçmiş onaylı belgeleri de aktar": "Also export past approved documents",
        "Kapalı. EXPORT_WEBHOOK_URL ile bir adres verin; muhasebe programınıza bağlayan bir webhook (n8n, Make, Zapier veya kendi API'niz) olabilir. Elle almak için:": "Off. Set EXPORT_WEBHOOK_URL to a webhook that connects to your accounting software (n8n, Make, Zapier or your own API). To pull manually:",
        "Bildirimler": "Notifications",
        "ayarlı": "configured",
        "ayarlı değil": "not configured",
        "Olaylar:": "Events:",
        "günlük vade özeti {0} (önümüzdeki {1} gün)": "daily due-date digest at {0} (next {1} days)",
        "Deneme bildirimi gönder": "Send a test notification",
        "Klasör izleme": "Folder watch",
        "(her {0} sn)": "(every {0} s)",
        "Klasör bulunamadı.": "Folder not found.",
        "Bekleyen: {0} · İşlenen: {1} · Hatalı: {2}": "Waiting: {0} · Processed: {1} · Errors: {2}",
        'PDF veya ZIP bırakın; işlenince "islendi" klasörüne taşınır.': 'Drop PDFs or ZIPs; once processed they move to the "islendi" folder.',
        "Arka plan işçisi çalışmıyor (WORKER_ENABLED=0 veya uygulama yeni başladı).": "The background worker is not running (WORKER_ENABLED=0 or the app just started).",
        "Kapalı. WATCH_DIR ile bir klasör verin.": "Off. Set WATCH_DIR to a folder.",
        "Belge türleri": "Document types",
        "(ek tür)": "(added type)",
        "Ek türler DOC_TYPES_FILE ile bir TOML dosyasından yüklenir.": "Extra types are loaded from a TOML file with DOC_TYPES_FILE.",
        "Dosya:": "File:",
        "Giden kuyruk": "Outbox",
        "{0} bekliyor · {1} gönderildi · {2} başarısız": "{0} waiting · {1} sent · {2} failed",
        "Olay": "Event",
        "Kanal": "Channel",
        "Deneme": "Attempts",
        "Son hata": "Last error",
        "Gönderildi": "Sent",
        "Başarısız": "Failed",
        "Bekliyor": "Waiting",
        "Tekrar dene": "Retry",
        "Kuyruk boş.": "The outbox is empty.",
        "Gelen kutusu (IMAP)": "Inbox (IMAP)",
        "Alınan e-posta: {0} · Son başarılı kontrol: {1}": "E-mails fetched: {0} · Last successful check: {1}",
        "Henüz kontrol edilmedi.": "Not checked yet.",
        "Yalnızca okur: e-postalar okundu işaretlenmez, taşınmaz, silinmez. Hiçbir e-posta gönderilmez. İlk bağlanışta son {0} gün alınır.": "Read-only: e-mails are not marked as read, moved or deleted, and nothing is ever sent. On first connection the last {0} days are fetched.",
        "Bağlantıyı dene": "Test connection",
        "Kapalı. IMAP_HOST, IMAP_USER ve IMAP_PASSWORD ile bir gelen kutusu bağlayın (Gmail/Outlook için uygulama şifresi).": "Off. Connect an inbox with IMAP_HOST, IMAP_USER and IMAP_PASSWORD (an app password for Gmail/Outlook).",
        "IMAP ayarlı değil (IMAP_HOST, IMAP_USER, IMAP_PASSWORD).": "IMAP is not configured (IMAP_HOST, IMAP_USER, IMAP_PASSWORD).",
        "Giriş reddedildi: kullanıcı adı veya (uygulama) şifresi yanlış, ya da IMAP erişimi kapalı.": "Login rejected: wrong user name or (app) password, or IMAP access is turned off.",
        "Posta sunucusu isteği reddetti.": "The mail server rejected the request.",
        "Güvenli bağlantı kurulamadı (SSL/TLS): port ve IMAP_SSL ayarını kontrol edin.": "Could not establish a secure connection (SSL/TLS): check the port and IMAP_SSL.",
        "Posta sunucusu zamanında yanıt vermedi.": "The mail server did not respond in time.",
        "Posta sunucusuna ulaşılamadı: adres ve port doğru mu, ağ erişimi var mı?": "Could not reach the mail server: are the address and port right, and is there network access?",
        "Bağlantı başarılı: «{0}» klasöründe {1} e-posta var.": "Connection successful: the «{0}» folder holds {1} e-mails.",
        # Python'da üretilen iletiler
        "Firma eklendi: {0} ({1} belge eşlendi)": "Company added: {0} ({1} documents matched)",
        "Firma güncellendi: {0}": "Company updated: {0}",
        "Firma silindi: {0} (belgeleri silinmedi)": "Company deleted: {0} (its documents were kept)",
        "Firmalar birleştirildi ({0} belge taşındı)": "Companies merged ({0} documents moved)",
        "Dosya 1 MB sınırını aşıyor.": "The file exceeds the 1 MB limit.",
        "Dosya seçilmedi veya boş.": "No file selected, or it is empty.",
        "{0} firma eklendi, {1} belge eşlendi.": "{0} companies added, {1} documents matched.",
        "{0} belge kayıtlı firmalarla eşlendi.": "{0} documents matched to registered companies.",
        "Kural açıldı.": "Rule turned on.",
        "Kural kapatıldı.": "Rule turned off.",
        "Kural silindi.": "Rule deleted.",
        "(Önce IMAP gelen kutusu bağlanmalı.)": "(Connect the IMAP inbox first.)",
        "Açık": "On",
        "Boş bırakılan alan için öğrenilen değer kullanılır. {0} ve {1}, alıcının adı ve soyadıyla değişir.": "For an empty field the learned value is used. {0} and {1} are replaced by the recipient's first and last name.",
        "Bu kullanıcı için öğren ve uygula": "Learn and apply for this user",
        "Bu kullanıcının öğrenilmiş tüm üslup verisi silinecek. Emin misiniz?": "All learned writing style data of this user will be deleted. Are you sure?",
        "Düzenleyip onayladığınız taslaklar da örnek sayılır: taslağı kendi üslubunuza çevirip «Onayla» dediğinizde sistem bunu öğrenir. Değiştirmeden onayladığınız taslak öğretmez.": 'Drafts you edit and approve also count as examples: when you rewrite a draft in your own style and press "Approve", the system learns it. A draft approved without changes teaches nothing.',
        "Elle belirle (öğrenileni ezer)": "Set manually (overrides what was learned)",
        "En sık yazılan kişiler": "People written to most often",
        "Genel profil için en az {0} örnek gerekir; daha önce yazdığınız bir alıcıya aynı hitapla yazılır (1 örnek yeter).": "The general profile needs at least {0} examples; someone you have written to before is greeted the same way (1 example is enough).",
        "Gönderilmiş klasörü: IMAP_SENT_FOLDER=auto ile posta kutusunun gönderilmiş e-postalarından öğrenir.": "Sent folder: with IMAP_SENT_FOLDER=auto it learns from the mailbox's sent e-mails.",
        "Henüz bir şey öğrenilmedi.": "Nothing learned yet.",
        "Henüz yeterli örnek yok: genel profil {0} örnekten sonra uygulanır.": "Not enough examples yet: the general profile applies after {0} examples.",
        "Henüz öğrenilmiş bir üslup yok. Gönderilmiş klasörü bağlandığında ya da düzenleyip onayladığınız ilk taslakla burada görünür.": "No writing style learned yet. It appears here once the sent folder is connected or with the first draft you edit and approve.",
        "Hitap": "Greeting",
        "Kapalıyken öğrenilmez ve uygulanmaz; mevcut veri silinmez.": "While off, nothing is learned or applied; existing data is kept.",
        "Kapanış": "Closing",
        "Nasıl öğreniyor?": "How does it learn?",
        "Resmi": "Formal",
        "Samimi": "Casual",
        "Satın Alma Müdürü": "Purchasing Manager",
        "Sistem, bir kullanıcının geçmiş yanıtlarından hitabını, tonunu, kapanışını ve imzasını öğrenir; sonraki yanıt taslaklarını o üslupla hazırlar. Yalnızca biçim saklanır, e-posta metni saklanmaz. Bilgi (fiyat, tarih, söz) her zaman bilgi tabanından gelir; hiçbir e-posta otomatik gönderilmez.": "The system learns a user's greeting, tone, closing and signature from their past replies and prepares later reply drafts in that style. Only the form is stored, never the e-mail text. Facts (prices, dates, promises) always come from the knowledge base; no e-mail is ever sent automatically.",
        "Son hitap": "Last greeting",
        "Son kapanış": "Last closing",
        "Ton": "Tone",
        "Uzunluk": "Length",
        "Yazım üslubu": "Writing style",
        "son: {0}": "last: {0}",
        "yaklaşık {0} kelime": "about {0} words",
        "{0} örnek ({1} taslak düzeltmesinden)": "{0} examples ({1} from draft edits)",
        "Örnek": "Examples",
        "Öğrenilen": "Learned",
        "Öğrenilenleri sil": "Delete what was learned",
        "Öğrenme açık": "Learning on",
        "Öğrenme kapalı": "Learning off",
        "örn. Ad Soyad": "e.g. First Last",
        "örn. Saygılarımla": "e.g. Kind regards",
        "örn. Sayın {0} Bey,": "e.g. Dear Mr {0},",
        "İmza": "Signature",
        "Üslup ayarları kaydedildi.": "Writing style settings saved.",
        "{0} örnek silindi.": "{0} examples deleted.",
        "E-posta servisi bu özelliği desteklemiyor.": "The e-mail service does not support this feature.",
        "Herkese açık demoda kapalıdır.": "Disabled in the public demo.",
        "Hiçbir bildirim kanalı ayarlı değil (Telegram, Slack veya webhook).": "No notification channel is configured (Telegram, Slack or webhook).",
        "Deneme bildirimi gönderildi ({0} kanal).": "Test notification sent ({0} channel(s)).",
        "Gönderilemedi; ayrıntı aşağıdaki listede. Sistem yeniden deneyecek.": "Could not be sent; details are in the list below. The system will retry.",
        "Muhasebe aktarım adresi (EXPORT_WEBHOOK_URL) ayarlı değil.": "The accounting export address (EXPORT_WEBHOOK_URL) is not set.",
        "{0} belge aktarım kuyruğuna alındı.": "{0} documents queued for export.",
        "Yeniden denenecek.": "Will be retried.",
        "İş bulunamadı veya başarısız değil.": "Job not found or not failed.",
        "Firma adı boş olamaz.": "Company name cannot be empty.",
        "Vergi no en az 5 harf/rakam olmalı.": "The tax number must be at least 5 letters/digits.",
        "Bu vergi no zaten kayıtlı: {0}.": "This tax number is already registered: {0}.",
        "Bu vergi no başka bir firmada kayıtlı: {0}.": "This tax number belongs to another company: {0}.",
        "Bir firma kendisiyle birleştirilemez.": "A company cannot be merged with itself.",
        "{0}. satır zaten kayıtlı: {1}": "Line {0} is already registered: {1}",
        "{0}. satır: {1}": "Line {0}: {1}",
        "En fazla 5000 satır okunur.": "At most 5000 lines are read.",
        "Satıcı kayıtlı firmalar arasında yok: {0}. Firmayı ekleyin veya belgeyi inceleyin.": "The seller is not among the registered companies: {0}. Add the company or review the document.",
        "Satıcı vergi no ({0}) kayıtlı firmanınkiyle ({1}) uyuşmuyor: {2}.": "The seller tax no. ({0}) does not match the registered company's ({1}): {2}.",
    }
)

_PATTERNS: list[tuple[re.Pattern[str], str]] = []
for _tr, _en in EN.items():
    if re.search(r"\{\d+\}", _tr):
        _rx = re.escape(_tr)
        _rx = re.sub(r"\\\{(\d+)\\\}", r"(?P<a\1>.+?)", _rx)
        _PATTERNS.append((re.compile(f"^{_rx}$", re.S), _en))
# Uzun (daha belirgin) kalıplar önce denensin
_PATTERNS.sort(key=lambda p: -len(p[0].pattern))


def translate(text: str, lang: str) -> str:
    """Türkçe sabit metni (gerekirse ``{n}`` kalıplı) seçilen dile çevirir; bulunamazsa aynen döner."""
    if lang != "en" or not text or len(text) > 600:
        return text
    hit = EN.get(text)
    if hit is not None:
        return hit
    for rx, en in _PATTERNS:
        m = rx.match(text)
        if m:
            groups = m.groupdict()
            return re.sub(r"\{(\d+)\}", lambda g, groups=groups: groups[f"a{g.group(1)}"], en)
    return text


def current_lang(request: Request | None) -> str:
    return getattr(getattr(request, "state", None), "lang", "tr") if request is not None else "tr"


def tr(request: Request | None, text: str, *args: object) -> str:
    """Python tarafındaki mesajlar için: ``tr(request, "{0} alan güncellendi", n)``."""
    out = translate(text, current_lang(request))
    return out.format(*args) if args else out


@pass_context
def t(ctx, key: str, *args: object) -> Markup:
    """Şablon işlevi. Anahtar güvenilir şablon metnidir; argümanlar kaçışlanır (Markup, kaçışlıysa korunur)."""
    return Markup(translate(key, current_lang(ctx.get("request")))).format(*args)


@pass_context
def tx(ctx, value):
    """Süzgeç: ``{{ x | tx }}``: dinamik bir Türkçe sabit metni çevirir."""
    return translate(value, current_lang(ctx.get("request"))) if isinstance(value, str) else value


@pass_context
def pct(ctx, value):
    """Yüzde yazımı: Türkçede ``%95``, İngilizcede ``95%``."""
    return f"{value}%" if current_lang(ctx.get("request")) == "en" else f"%{value}"


@pass_context
def finalize(ctx, value):
    """Jinja çıktı süzgeci: ``{{ ifade }}`` sonuçlarındaki sabit cümleleri çevirir (Markup'a dokunmaz)."""
    if isinstance(value, str) and not isinstance(value, Markup) and value:
        return translate(value, current_lang(ctx.get("request")))
    return value


def pick_lang(request: Request, default: str = "tr") -> str:
    chosen = request.cookies.get(COOKIE)
    if chosen in LANGS:
        return chosen
    header = request.headers.get("accept-language", "")
    if header:
        first = header.split(",")[0].strip().lower()
        return "tr" if first.startswith("tr") else "en"
    return default if default in LANGS else "tr"


def _safe_next(value: str | None) -> str:
    if (
        value
        and value.startswith("/")
        and not value.startswith("//")
        and "\\" not in value
        and "\n" not in value
        and "\r" not in value
    ):
        return value
    return "/"


def add_language_support(app: FastAPI, templates, default: str = "tr") -> None:
    """Dil seçimi ara katmanı, ``/dil/{kod}`` adresi ve şablon işlevlerini kaydeder."""
    env = templates.env
    env.globals["t"] = t
    env.filters["tx"] = tx
    env.filters["pct"] = pct
    env.finalize = finalize

    @app.middleware("http")
    async def _language(request: Request, call_next):
        request.state.lang = pick_lang(request, default)
        return await call_next(request)

    @app.get("/dil/{code}", include_in_schema=False)
    def set_language(code: str, next: str = "/"):
        resp = RedirectResponse(_safe_next(next), status_code=303)
        if code in LANGS:
            resp.set_cookie(COOKIE, code, max_age=365 * 24 * 3600, samesite="lax", path="/")
        return resp


__all__ = ["EN", "LANGS", "add_language_support", "pick_lang", "t", "translate", "tr", "tx"]
