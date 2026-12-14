#!/usr/bin/env python3
"""Yeni müşteri kurulumu: `.env.prod` üretir, isteğe bağlı başlatır, adres ve kurulum kodunu gösterir.

Her müşteri kendi sunucusunda çalışır (bu depoyu sunucuya klonlayıp komutu orada çalıştırın):

    python3 deploy/yeni_musteri.py --alan-adi deniz.seninalanadin.com
    python3 deploy/yeni_musteri.py --alan-adi deniz.seninalanadin.com --baslat
    python3 deploy/yeni_musteri.py --alan-adi deniz.seninalanadin.com --saglayici ollama --baslat  # yerel

Yalnızca standart kütüphane kullanır. Gizli değerler (veritabanı şifresi, servis anahtarı) rastgele üretilir,
**ekrana yazılmaz**. Yapay zekâ anahtarı ve posta şifresi komut satırından değil, ortam değişkeninden ya da
gizli giriş sorusundan alınır (kabuk geçmişine düşmesin). Var olan `.env.prod` asla üzerine yazılmaz.
"""

from __future__ import annotations

import argparse
import getpass
import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ENV_FILE = ROOT / ".env.prod"
TEMPLATE = ROOT / ".env.prod.example"
COMPOSE = ["docker", "compose", "--env-file", ".env.prod", "-f", "docker-compose.prod.yml"]
PROVIDERS = {"gemini": "GEMINI_API_KEY", "openai": "OPENAI_API_KEY", "anthropic": "ANTHROPIC_API_KEY"}
LOCAL = "ollama"  # yerel model: anahtar gerekmez, veri sunucudan çıkmaz
LOCAL_MODEL = "qwen2.5:7b"
LOCAL_VISION_MODEL = "qwen2.5vl:7b"  # taranmış belgeler için
_MODEL = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,100}$")
_DOMAIN = re.compile(r"^(?=.{4,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")
_CODE = re.compile(r"Kod:\s+([A-F0-9]{4}(?:-[A-F0-9]{4}){2})")
_SAFE_VALUE = re.compile(r"^[^\s#'\"\\$`]+$")  # .env/compose'ta tırnaksız güvenle taşınabilen değer


class SetupError(RuntimeError):
    """Kullanıcıya olduğu gibi gösterilen (Türkçe) hata."""


def check_domain(value: str) -> str:
    domain = (value or "").strip().lower()
    if "://" in domain or "/" in domain or ":" in domain:
        raise SetupError(
            "Alan adı yalnızca ad olmalı (https:// ve yol olmadan), örn: deniz.seninalanadin.com"
        )
    if not _DOMAIN.match(domain):
        raise SetupError(f"Geçerli bir alan adı değil: {value!r}")
    return domain


def check_secret(name: str, value: str) -> str:
    """Anahtar/şifre .env'ye tırnaksız yazılır; boşluk, tırnak, #, $ gibi karakterler dosyayı bozar."""
    value = (value or "").strip()
    if not value:
        return ""
    if not _SAFE_VALUE.match(value):
        raise SetupError(f"{name} boşluk veya şu karakterleri içeremez: # ' \" \\ $ `")
    return value


def fill_template(template: str, values: dict[str, str]) -> str:
    """Şablondaki ``ANAHTAR=...`` satırlarını verilen değerlerle doldurur (yorumlar ve sıra korunur).

    Doldurulan satırın sonundaki açıklama yorumu atılır; şablonda olmayan anahtar sona eklenir."""
    seen: set[str] = set()
    out: list[str] = []
    for line in template.splitlines():
        m = re.match(r"^([A-Z][A-Z0-9_]*)=", line)
        if m and m.group(1) in values:
            out.append(f"{m.group(1)}={values[m.group(1)]}")
            seen.add(m.group(1))
        else:
            out.append(line)
    out += [f"{k}={v}" for k, v in values.items() if k not in seen]
    return "\n".join(out) + "\n"


def check_model(value: str | None) -> str:
    value = (value or "").strip()
    if value and not _MODEL.match(value):
        raise SetupError(f"Geçerli bir model adı değil: {value!r}")
    return value


def local_models(values: dict[str, str]) -> list[str]:
    """Yerel kurulumda indirilmesi gereken modeller (metin + görsel)."""
    if values.get("LLM_PROVIDER") != LOCAL:
        return []
    return [m for m in (values.get("LLM_MODEL"), values.get("LLM_VISION_MODEL")) if m]


def build_values(
    domain: str,
    provider: str,
    llm_key: str,
    imap: dict[str, str] | None = None,
    *,
    model: str | None = None,
    token_hex: Callable[[int], str] = secrets.token_hex,
) -> dict[str, str]:
    if provider not in PROVIDERS and provider != LOCAL:
        raise SetupError(f"Bilinmeyen sağlayıcı: {provider} (gemini | openai | anthropic | ollama)")
    if provider != LOCAL and not llm_key:
        raise SetupError(f"{PROVIDERS[provider]} gerekli: gerçek kullanımda mock kullanılmaz.")
    model = check_model(model)
    values = {
        "DOMAIN": domain,
        "POSTGRES_PASSWORD": token_hex(24),  # yalnızca harf/rakam: bağlantı adresinde kullanılır
        "API_TOKEN": token_hex(32),
        "ADMIN_PASSWORD": "",  # boş: müşteri kendi hesabını kurulum sihirbazında açar
        "COMPANY_NAME": "",
        "LLM_PROVIDER": provider,
    }
    if provider == LOCAL:
        values |= {
            "COMPOSE_PROFILES": "yerel",  # ollama servisini de başlatır
            "LLM_MODEL": model or LOCAL_MODEL,
            "LLM_VISION_MODEL": LOCAL_VISION_MODEL,
            "LLM_TIMEOUT": "600",  # GPU'suz sunucuda tek yanıt dakikalar sürebilir
            "AI_TIMEOUT": "900",
        }
    else:
        values[PROVIDERS[provider]] = llm_key
        if model:
            values["LLM_MODEL"] = model
    for key in ("IMAP_HOST", "IMAP_USER", "IMAP_PASSWORD"):
        if imap and imap.get(key):
            values[key] = imap[key]
    if imap and imap.get("IMAP_HOST"):
        values["IMAP_SENT_FOLDER"] = "auto"  # gönderilmiş yanıtlardan yazım üslubunu öğrenir
    return values


def write_env(path: Path, text: str) -> None:
    """Dosyayı yalnızca sahibinin okuyabileceği izinle ve var olanın üzerine yazmadan oluşturur."""
    if path.exists():
        raise SetupError(
            f"{path.name} zaten var; üzerine yazılmaz. Başka bir müşteri için yeni bir sunucu/klasör "
            "kullanın ya da mevcut dosyayı bilerek silin."
        )
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(text)


def resolve(domain: str) -> str | None:
    try:
        return socket.gethostbyname(domain)
    except OSError:
        return None


def extract_code(log_text: str) -> str | None:
    """Günlükteki en son kurulum kodu (yeniden başlatmada yenisi yazılır, sonuncusu geçerlidir)."""
    found = _CODE.findall(log_text or "")
    return found[-1] if found else None


def start_stack(
    run: Callable = subprocess.run,
    *,
    sleep: Callable = time.sleep,
    timeout: int = 180,
    models: list[str] | tuple[str, ...] = (),
) -> str | None:
    """Docker ile başlatır, (yerel kurulumda) modelleri indirir ve kurulum kodunu günlükten okur."""
    if shutil.which("docker") is None:
        raise SetupError("Docker bulunamadı. Önce Docker ve Docker Compose kurun (docs/KURULUM.md).")
    up = run([*COMPOSE, "up", "-d", "--build"], cwd=ROOT)
    if getattr(up, "returncode", 0) != 0:
        raise SetupError("Başlatma başarısız oldu; ayrıntı için: make prod-logs")
    for name in models:
        print(f"Yerel model indiriliyor: {name} (birkaç GB; ilk seferde uzun sürebilir)…", flush=True)
        pulled = run([*COMPOSE, "exec", "-T", "ollama", "ollama", "pull", name], cwd=ROOT)
        if getattr(pulled, "returncode", 0) != 0:
            raise SetupError(f"Model indirilemedi: {name}. Bağlantıyı kontrol edip: make prod-model-indir")
    deadline = time.monotonic() + timeout
    while True:
        logs = run([*COMPOSE, "logs", "doc-processing"], cwd=ROOT, capture_output=True, text=True)
        code = extract_code(getattr(logs, "stdout", "") or "")
        if code or time.monotonic() >= deadline:
            return code
        sleep(3)


def ask(prompt: str, *, secret: bool = False, default: str = "") -> str:
    suffix = f" [{default}]" if default else ""
    reader = getpass.getpass if secret else input
    return (reader(f"{prompt}{suffix}: ") or default).strip()


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--alan-adi", help="müşterinin panel adresi, örn: deniz.seninalanadin.com")
    ap.add_argument(
        "--saglayici",
        default="gemini",
        choices=sorted([*PROVIDERS, LOCAL]),
        help="yapay zekâ sağlayıcısı (ollama: sunucuda çalışan yerel model, veri dışarı çıkmaz)",
    )
    ap.add_argument("--model", help=f"model adı (boş: varsayılan; yerel kurulumda {LOCAL_MODEL})")
    ap.add_argument("--imap-host", help="posta sunucusu, örn: imap.gmail.com (boş: sonra eklenir)")
    ap.add_argument("--imap-kullanici", help="posta kutusu adresi")
    ap.add_argument(
        "--baslat", action="store_true", help="dosyayı üretince Docker ile başlat ve kurulum kodunu göster"
    )
    ap.add_argument("--etkilesimsiz", action="store_true", help="soru sormaz; eksik bilgi varsa hata verir")
    args = ap.parse_args(argv)

    try:
        domain = check_domain(args.alan_adi or ask("Müşterinin panel adresi (örn: deniz.seninalanadin.com)"))
        llm_key = ""
        if args.saglayici != LOCAL:
            key_var = PROVIDERS[args.saglayici]
            llm_key = check_secret(key_var, os.environ.get(key_var, ""))
            if not llm_key and not args.etkilesimsiz:
                llm_key = check_secret(key_var, ask(f"{key_var} (yazarken görünmez)", secret=True))
        imap: dict[str, str] = {}
        if args.imap_host:
            imap = {"IMAP_HOST": args.imap_host.strip(), "IMAP_USER": (args.imap_kullanici or "").strip()}
            password = check_secret("IMAP_PASSWORD", os.environ.get("IMAP_PASSWORD", ""))
            if not password and not args.etkilesimsiz:
                password = check_secret(
                    "IMAP_PASSWORD", ask("Posta uygulama şifresi (yazarken görünmez)", secret=True)
                )
            if not (imap["IMAP_USER"] and password):
                raise SetupError(
                    "Posta için kullanıcı ve şifre gerekli (ya da --imap-host vermeyin; sonra eklenir)."
                )
            imap["IMAP_PASSWORD"] = password

        values = build_values(domain, args.saglayici, llm_key, imap, model=args.model)
        text = fill_template(TEMPLATE.read_text(encoding="utf-8"), values)
        write_env(ENV_FILE, text)
    except SetupError as exc:
        print(f"HATA: {exc}", file=sys.stderr)
        return 1

    print(f"\n✔ {ENV_FILE.name} oluşturuldu (yalnızca sahibi okuyabilir; gizli değerler ekrana yazılmadı).")
    if args.saglayici == LOCAL:
        print(f"  Yapay zekâ: yerel model ({values['LLM_MODEL']}); belge ve e-postalar bu sunucudan çıkmaz.")
        print("  Donanım: en az 16 GB RAM; GPU yoksa her e-posta dakikalar sürebilir (docs/KURULUM.md).")
    ip = resolve(domain)
    if ip is None:
        print(f"⚠ {domain} henüz bir IP'ye çözümlenmiyor. DNS'e bu sunucuyu gösteren bir A kaydı ekleyin;")
        print("  HTTPS sertifikası, adres bu sunucuya yönlenince otomatik alınır.")
    else:
        print(f"  {domain} → {ip} (bu sunucunun genel IP'si olmalı; 80 ve 443 portları açık olmalı)")

    if not args.baslat:
        print("\nBaşlatmak için:  make prod-up     Sonra kurulum kodu için:  make prod-kurulum-kodu")
        if args.saglayici == LOCAL:
            print("Yerel modeli indirmek için (başlattıktan sonra, bir kez):  make prod-model-indir")
        return 0
    try:
        code = start_stack(models=local_models(values))
    except SetupError as exc:
        print(f"HATA: {exc}", file=sys.stderr)
        return 1
    print("\n=== MÜŞTERİYE GÖNDERİN ===")
    print(f"Adres:        https://{domain}/kurulum")
    print(f"Kurulum kodu: {code or '(bulunamadı: make prod-kurulum-kodu)'}")
    print("==========================")
    print("Müşteri şirketini ve kendi şifresini orada belirler; kod kurulumdan sonra geçersiz olur.")
    print("Şifre unutulursa:  make prod-sifre-sifirla     Yedekler:  ./backups (sunucu dışına da kopyalayın)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
