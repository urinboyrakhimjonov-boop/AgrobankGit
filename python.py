"""
e-auksion.uz lot scraper
------------------------
1) Reads the lots list for the filters in LIST_URL (same filters as the website page).
2) Opens every lot (the same data the lot popup / lot-view page shows).
3) Saves the results with pandas to CSV:
     - eauksion_lots_list.csv     -> short list (what the cards show)
     - eauksion_lots_details.csv  -> full details of every lot (1 row = 1 lot)

How the site works (found from its JavaScript):
  * List:    POST https://e-auksion.uz/api/front/lots
             body = filters + "zz_md5" (= md5 of the filters JSON)
  * Details: GET  https://e-auksion.uz/api/front/lot-info?lot_id=<id>
             first answer is HTTP 428 with a small "proof-of-work" task
             (find i so that sha256("<nonce>:<i>") starts with N zero bits).
             The browser solves it in /pow-worker.js; we do the same here,
             send it to /api/front/proof/verify and get a token valid ~30 min.

Requirements:  pip install requests pandas
"""

import hashlib
import json
import time
from urllib.parse import urlparse, parse_qs

import pandas as pd
import requests

# ============================ SETTINGS ============================
LIST_URL = ("https://e-auksion.uz/lots?date&index=1&page=1&address=&lt=0&at=0"
            "&order=0&q=&hashtag=&group=-3&bank=1")
LANG = "uz"                  # uz / ru / en / uk  -> language of names in the CSV
PER_PAGE = 50                # lots per list request
DELAY = 0.4                  # pause between requests (seconds) - be polite to the server
MAX_LOTS = None              # e.g. 10 for a quick test; None = all lots
OUT_LIST = "eauksion_lots_list.csv"
OUT_DETAILS = "eauksion_lots_details.csv"
# ==================================================================

BASE = "https://e-auksion.uz/api/front"
SESSION = requests.Session()
SESSION.headers.update({
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/130.0 Safari/537.36",
    "Accept": "application/json, text/plain, */*",
    "Origin": "https://e-auksion.uz",
    "Referer": "https://e-auksion.uz/lots",
})
_proof_token = None


# ---------------------------------------------------------------- helpers
def _js_json(obj):
    """Same output as JavaScript JSON.stringify (no spaces, unicode as-is)."""
    return json.dumps(obj, separators=(",", ":"), ensure_ascii=False)


def _request(method, url, **kw):
    """HTTP request with retries for 429 / 5xx / network errors."""
    for attempt in range(8):
        try:
            r = SESSION.request(method, url, timeout=40, **kw)
        except requests.RequestException as e:
            print(f"   network error: {e} (retry {attempt + 1})")
            time.sleep(3 * (attempt + 1))
            continue
        if r.status_code == 429 or r.status_code >= 500:
            # server allows ~30 lot requests per minute, then answers 429 for a while
            ra = r.headers.get("Retry-After", "")
            wait = int(ra) if ra.isdigit() else 10 * (attempt + 1)
            print(f"   HTTP {r.status_code}, waiting {wait}s ...")
            time.sleep(wait)
            continue
        return r
    raise RuntimeError(f"Failed after retries: {url}")


# ---------------------------------------------------------------- list
def build_list_payload(list_url, page, per_page):
    """Turns the website URL (?group=-3&bank=1...) into the API request body."""
    q = {k: v[0] for k, v in parse_qs(urlparse(list_url).query,
                                       keep_blank_values=True).items()}

    def as_int(key, default):
        v = q.get(key)
        return int(v) if v not in (None, "") else default

    def as_str_or_none(key):
        v = q.get(key)
        return v if v not in (None, "") else None

    group = as_int("group", None)
    bank_id = as_int("bank", None)
    bank_group_id = None
    if bank_id and group not in (None, -3):      # bank + concrete group selected
        bank_group_id, group = group, -3

    filters = {
        "sort_type": as_int("index", 1),
        "confiscant_groups_id": bank_group_id or group,
        "confiscant_categories_id": as_int("category", None),
        "regions_id": as_int("region", None),
        "areas_id": as_int("area", None),
        "mahallas_id": as_int("mahalla", None),
        "address": q.get("address", ""),
        "lot_number": q.get("q", ""),
        "hashtag": q.get("hashtag", ""),
        "date_from": as_str_or_none("datef"),
        "date_to": as_str_or_none("datet"),
        "auction_date": as_str_or_none("date"),
        "is_term_order": as_int("is_term", -1),
        "exec_order_type": as_int("eot", 0),
        "lot_type": as_int("lt", 0),
        "auction_type": as_int("at", 0),
        "finished_auction_status": 0,
        "filtered_auction_status": 0,
        "is_ownership": -1,
        "orderby_": as_int("order", 0),
        "current_page": page,
        "per_page": per_page,
        "dynamic_filters": [],
        "bank_id": bank_id,
    }
    # the website signs the body: zz_md5 = md5(JSON.stringify(filters))
    filters_signed = dict(filters)
    filters_signed["zz_md5"] = hashlib.md5(_js_json(filters).encode("utf-8")).hexdigest()
    return filters_signed


def get_all_lots(list_url, per_page=PER_PAGE):
    rows, page, total_pages = [], 1, 1
    while page <= total_pages:
        body = build_list_payload(list_url, page, per_page)
        r = _request("POST", f"{BASE}/lots", json=body)
        r.raise_for_status()
        data = r.json()
        total_pages = data.get("totalPages") or 0
        rows.extend(data.get("rows") or [])
        print(f"List page {page}/{total_pages}: total collected {len(rows)} "
              f"(site says {data.get('totalRows')})")
        page += 1
        time.sleep(DELAY)
    return rows


# ---------------------------------------------------------------- proof-of-work
def _leading_zero_bits(digest: bytes) -> int:
    bits = 0
    for b in digest:
        if b == 0:
            bits += 8
            continue
        return bits + (8 - b.bit_length())
    return bits


def _solve_pow(challenge: str, difficulty: int) -> str:
    nonce = challenge.split(".")[1]
    i = 0
    while _leading_zero_bits(hashlib.sha256(f"{nonce}:{i}".encode()).digest()) < difficulty:
        i += 1
    return str(i)


def _get_proof_token(challenge_json):
    global _proof_token
    sol = _solve_pow(challenge_json["challenge"], int(challenge_json["difficulty"]))
    r = _request("POST", f"{BASE}/proof/verify",
                 json={"challenge": challenge_json["challenge"], "solution": sol})
    r.raise_for_status()
    _proof_token = r.json()["token"]
    return _proof_token


# ---------------------------------------------------------------- details
def get_lot_details(lot_id):
    url = f"{BASE}/lot-info"
    for _ in range(3):
        headers = {"Referer": f"https://e-auksion.uz/lot-view?lot_id={lot_id}"}
        if _proof_token:
            headers["X-Proof-Token"] = _proof_token
        r = _request("GET", url, params={"lot_id": lot_id}, headers=headers)
        if r.status_code == 428:                       # need (new) proof token
            _get_proof_token(r.json())
            continue
        r.raise_for_status()
        return r.json() if r.text.strip() else None
    raise RuntimeError(f"Could not pass proof-of-work for lot {lot_id}")


def _ml(value):
    """Multi-language dict {'name_uz':..,'name_ru':..} -> one string in LANG."""
    if isinstance(value, dict) and any(k.startswith("name_") for k in value):
        return value.get(f"name_{LANG}") or value.get("name_uz") or value.get("name_ru")
    return value


def flatten_lot(d):
    """One lot JSON -> one flat dict (CSV row)."""
    row = {"lot_url": f"https://e-auksion.uz/lot-view?lot_id={d.get('id')}"}

    skip = {"confiscant_details_list", "confiscant_images_list", "confiscant_documents_list",
            "c_user", "hashTagsList", "location_bean_list", "polygon_list",
            "additional_infos", "groups_meta_keys", "categories_meta_keys"}
    for k, v in d.items():
        if k in skip:
            continue
        v = _ml(v)
        if isinstance(v, str):
            v = " ".join(v.split())                      # remove \n and extra spaces
        elif isinstance(v, (dict, list)):
            v = _js_json(v)
        row[k] = v

    # characteristics (brand, year, area, etc.) -> separate columns
    for det in d.get("confiscant_details_list") or []:
        name = _ml(det.get("name")) or det.get("short_name")
        val = det.get("detail_value_as_string") or det.get("detail_value_string") \
            or det.get("detail_value")
        unit = _ml(det.get("unit_name"))
        if unit and val not in (None, ""):
            val = f"{val} {unit}"
        row[f"X: {name}"] = val

    # seller / organizer
    for k, v in (d.get("c_user") or {}).items():
        row[f"seller_{k}"] = _ml(v)

    imgs = d.get("confiscant_images_list") or []
    row["images_count"] = len(imgs)
    row["images_urls"] = " | ".join(i.get("media_url") or "" for i in imgs if i.get("media_url"))

    docs = d.get("confiscant_documents_list") or []
    row["documents"] = " | ".join(
        f"{x.get('file_name')}: https://files.e-auksion.uz/files-worker/api/v1/images"
        f"?file_hash={x.get('file_hash')}" if x.get("file_hash") else str(x.get("file_name"))
        for x in docs)
    row["hashtags"] = ", ".join(h.get("name", "") for h in d.get("hashTagsList") or [])
    return row


# ---------------------------------------------------------------- main
def main():
    lots = get_all_lots(LIST_URL)
    if MAX_LOTS:
        lots = lots[:MAX_LOTS]

    df_list = pd.DataFrame(lots)
    df_list.insert(0, "lot_url",
                   "https://e-auksion.uz/lot-view?lot_id=" + df_list["id"].astype(str))
    df_list.to_csv(OUT_LIST, index=False, encoding="utf-8-sig")
    print(f"\nSaved list: {OUT_LIST}  ({len(df_list)} lots)\n")

    details, failed = [], []
    for n, lot in enumerate(lots, 1):
        lot_id = lot["id"]
        try:
            d = get_lot_details(lot_id)
            if d:
                details.append(flatten_lot(d))
                print(f"[{n}/{len(lots)}] {lot_id}  {d.get('name', '')[:60]}")
            else:
                failed.append(lot_id)
                print(f"[{n}/{len(lots)}] {lot_id}  -> empty answer")
        except Exception as e:
            failed.append(lot_id)
            print(f"[{n}/{len(lots)}] {lot_id}  -> ERROR {e}")
        time.sleep(DELAY)

    df = pd.DataFrame(details)
    # put the most useful columns first
    first = ["lot_url", "lot_number", "name", "confiscant_groups_name",
             "confiscant_categories_name", "region_name", "area_name", "joylashgan_manzil",
             "start_price", "baholangan_narx", "min_summa", "zaklad_summa", "zaklad_percent",
             "step_summa", "lot_statuses_name", "lot_types_name", "auction_type_name",
             "start_time_str", "order_end_time_str", "create_time", "view_count",
             "auction_cnt", "order_cnt"]
    first = [c for c in first if c in df.columns]
    df = df[first + [c for c in df.columns if c not in first]]
    df.to_csv(OUT_DETAILS, index=False, encoding="utf-8-sig")

    print(f"\nSaved details: {OUT_DETAILS}  ({len(df)} lots, {df.shape[1]} columns)")
    if failed:
        print(f"Failed lots ({len(failed)}): {failed}")
    return df_list, df


if __name__ == "__main__":
    df_list, df_details = main()
    print(df_details[["lot_number", "name", "start_price", "region_name"]].head(10))
