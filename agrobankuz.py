"""
Agrobank (agrobank.uz) — jismoniy shaxslar uchun kreditlar ro'yxati
-------------------------------------------------------------------
https://agrobank.uz/uz/person/loans sahifasidagi har bir kredit mahsuloti uchun
quyidagilarni chiqaradi:
    Produkt nomi | Muddati | Foiz stavkasi | Maksimal summa

Sahifa React'da yozilgan va ma'lumotni quyidagi API orqali oladi:
    https://agrobank.uz/api/v1/?action=pages&code=uz/person/loans
Kod shu API'dan JSON oladi (HTML'ni parse qilish shart emas).

Qo'shimcha ustunlar (kalkulyator ma'lumotlari, raqam ko'rinishida):
    Maks. summa (so'm), Maks. muddat (oy), Min/Maks foiz (%), Havola

O'rnatish:  pip install requests pandas
"""

import html
import re

import pandas as pd
import requests

LANG = "uz"                                   # uz / ru / en
OUT_CSV = "agrobank_kreditlar.csv"
API = "https://agrobank.uz/api/v1/"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/130.0 Safari/537.36",
    "Accept": "application/json",
    "Referer": f"https://agrobank.uz/{LANG}/person/loans",
}

# Saytdagi teglar nomi (har xil tilda)
TAG_TERM = {"muddati", "срок", "term", "muddat"}
TAG_RATE = {"foiz stavkasi", "процентная ставка", "ставка", "interest rate", "rate"}
TAG_SUM = {"summasi", "сумма", "amount", "sum"}


def clean(text):
    """HTML teglari va &nbsp; larni olib tashlaydi."""
    if text is None:
        return None
    text = html.unescape(re.sub(r"<[^>]+>", "", str(text)))
    return " ".join(text.replace("\xa0", " ").split())


def get_loans(lang=LANG):
    r = requests.get(API, params={"action": "pages", "code": f"{lang}/person/loans"},
                     headers=HEADERS, timeout=30)
    r.raise_for_status()
    data = r.json()
    if not data.get("success"):
        raise RuntimeError(f"API xato qaytardi: {data}")

    # sahifa bo'limlari ichidan "product-list" blokidagi mahsulotlarni yig'amiz
    products = []
    for section in data["data"]["sections"]:
        for block in section.get("blocks") or []:
            if block.get("type") == "product-list":
                products.extend(block["content"].get("items") or [])
    return products


def parse_product(p):
    # 1) Saytda ko'rinadigan matnlar (kartochkadagi teglar)
    term = rate = amount = None
    for tag in p.get("tags") or []:
        title = clean(tag.get("title", "")).lower()
        value = clean(tag.get("value"))
        if title in TAG_TERM:
            term = value
        elif title in TAG_RATE:
            rate = value
        elif title in TAG_SUM:
            amount = value

    # 2) Kalkulyator parametrlari (raqamlar)
    calc = p.get("calculationParams") or {}
    amt = calc.get("amount") or {}
    rates = (calc.get("monthCount") or {}).get("rates") or []
    months = [x["month"] for x in rates if x.get("month") is not None]
    pcts = [x["rate"] for x in rates if x.get("rate") is not None]

    return {
        "Produkt nomi": clean(p.get("title")),
        "Muddati": term,
        "Foiz stavkasi": rate,
        "Maksimal summa": amount,
        # --- qo'shimcha, raqamli ustunlar ---
        "Maks. summa (kalkulyator)": amt.get("max"),
        "Valyuta": p.get("currency"),
        "Maks. muddat, oy (kalkulyator)": max(months) if months else None,
        "Min foiz, % (kalkulyator)": min(pcts) if pcts else None,
        "Maks foiz, % (kalkulyator)": max(pcts) if pcts else None,
        "Izoh": clean(p.get("description")),
        "Havola": "https://agrobank.uz" + p["url"] if p.get("url") else None,
    }


def main():
    products = get_loans()
    df = pd.DataFrame([parse_product(p) for p in products])
    df.insert(0, "№", range(1, len(df) + 1))

    df.to_csv(OUT_CSV, index=False, encoding="utf-8-sig")   # Excel'da to'g'ri ochiladi

    pd.set_option("display.max_rows", None, "display.width", 200,
                  "display.max_colwidth", 45)
    print(df[["№", "Produkt nomi", "Muddati", "Foiz stavkasi", "Maksimal summa"]]
          .to_string(index=False))
    print(f"\n{len(df)} ta mahsulot -> {OUT_CSV}")
    return df


if __name__ == "__main__":
    main()
    