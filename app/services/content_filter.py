"""Kural tabanlı içerik denetimi: telefon numarası, IBAN ve bağlantı (FR-4.10.12)."""

import re

CONTACT_INFO_MESSAGE = "Bu alana telefon numarası, IBAN ya da bağlantı yazılamaz."

# Telefon: en az 10 rakam; rakamlar arasında boşluk, tire, nokta ya da parantez
# olabilir; başta isteğe bağlı "+" (ör. "0555 123 45 67", "+90 (555) 123-45-67").
# Adreslerdeki kısa sayılar ("No: 12/3", posta kodu "06420") 10 rakama ulaşmaz.
_PHONE_RE = re.compile(r"(?<!\d)\+?\d(?:[\s().-]*\d){9,}", re.ASCII)

# IBAN: iki harfli ülke kodu, iki kontrol rakamı ve rakam grupları; gruplar arasında
# tek boşluk olabilir (ör. "TR12 3456 7890 1234 5678 9012 34").
_IBAN_RE = re.compile(r"\b[A-Z]{2}\d{2}(?: ?\d){10,30}\b", re.ASCII | re.IGNORECASE)

# Bağlantı: şemalı adres ya da "www." ile başlayan adres (ör. "http://ornek.com", "www.ornek.com").
_URL_RE = re.compile(r"https?://|\bwww\.", re.ASCII | re.IGNORECASE)


def contains_contact_info(text: str) -> bool:
    """Metin telefon numarası, IBAN ya da bağlantı içeriyorsa True."""
    return bool(_PHONE_RE.search(text) or _IBAN_RE.search(text) or _URL_RE.search(text))
