import csv
import io
import os
import requests

BOT_TOKEN = os.environ["BOT_TOKEN"]
CHAT_ID = os.environ["CHAT_ID"]
SHEET_CSV_URL = os.environ["SHEET_CSV_URL"]
APIFY_TOKEN = os.environ["APIFY_TOKEN"]

def get_watchlist():
    resp = requests.get(SHEET_CSV_URL, timeout=15)
    resp.encoding = "utf-8"
    return list(csv.DictReader(io.StringIO(resp.text)))

def get_lazada_price_apify(product_url):
    """Gọi Apify E-commerce Scraping Tool để lấy giá sản phẩm Lazada."""
    endpoint = f"https://api.apify.com/v2/acts/apify~e-commerce-scraping-tool/run-sync-get-dataset-items?token={APIFY_TOKEN}"
    payload = {
        "detailsUrls": [{"url": product_url}],
        "additionalProperties": False
    }
    resp = requests.post(endpoint, json=payload, timeout=90)
    resp.raise_for_status()
    items = resp.json()
    
    if not items:
        raise ValueError("Apify không trả về dữ liệu sản phẩm.")
        
    # Trích xuất giá từ kết quả chuẩn hóa của E-commerce Scraping Tool
    offers = items[0].get("offers", {})
    raw_price = offers.get("price") or items[0].get("price")
    if raw_price is None:
        raise ValueError(f"Không tìm thấy trường giá trong dữ liệu: {items[0]}")
        
    return int(float(str(raw_price).replace(",", "")))

def send_telegram(text):
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
    requests.post(url, json={
        "chat_id": CHAT_ID,
        "text": text,
        "parse_mode": "HTML"
    }, timeout=15)

def main():
    items = get_watchlist()
    for item in items:
        name = item.get("Ten_san_pham", "").strip()
        url = item.get("Link_Lazada", "").strip()
        target_str = item.get("Gia_muc_tieu", "").strip()
        
        if not url or not target_str:
            continue
            
        target_price = int(target_str)
        try:
            current_price = get_lazada_price_apify(url)
            print(f"[OK] {name}: Hiện tại {current_price:,}đ | Mục tiêu {target_price:,}đ")
            
            if current_price <= target_price:
                msg = (
                    f"🔥 <b>KÈO SĂN SALE LAZADA!</b>\n\n"
                    f"📦 <b>Sản phẩm:</b> {name}\n"
                    f"💰 <b>Giá hiện tại:</b> <b>{current_price:,}đ</b>\n"
                    f"🎯 <b>Giá mục tiêu:</b> {target_price:,}đ\n"
                    f"👉 <a href='{url}'>MỞ LAZADA CHỐT ĐƠN NGAY</a>"
                )
                send_telegram(msg)
        except Exception as e:
            print(f"[LỖI] {name}: {e}")

if __name__ == "__main__":
    main()