import csv
import hashlib
import hmac
import io
import os
import re
import time
import requests

# 3 biến đã có sẵn
BOT_TOKEN = os.environ["BOT_TOKEN"]
CHAT_ID = os.environ["CHAT_ID"]
SHEET_CSV_URL = os.environ["SHEET_CSV_URL"]

# 3 biến sẽ điền sau khi Lazada duyệt Mở API
LAZ_APP_KEY = os.environ["LAZ_APP_KEY"]
LAZ_APP_SECRET = os.environ["LAZ_APP_SECRET"]
LAZ_USER_TOKEN = os.environ["LAZ_USER_TOKEN"]

LAZ_API_GATEWAY = "https://api.lazada.vn/rest"

def extract_item_id(url):
    """Tự động tách Item ID từ link sản phẩm Lazada (ví dụ: ...-i123456789-s98765.html)."""
    match = re.search(r"-i(\d+)", url)
    if match:
        return match.group(1)
    if url.strip().isdigit():
        return url.strip()
    raise ValueError(f"Không tìm thấy Item ID trong link: {url}")

def sign_lazada_request(api_path, params):
    """Tạo chữ ký HMAC-SHA256 theo chuẩn Lazada Open Platform."""
    sorted_keys = sorted(params.keys())
    sign_str = api_path + "".join(f"{k}{params[k]}" for k in sorted_keys)
    return hmac.new(
        LAZ_APP_SECRET.encode("utf-8"),
        sign_str.encode("utf-8"),
        hashlib.sha256
    ).hexdigest().upper()

def get_lazada_product_info(item_id):
    """Gọi API Lazada Affiliate lấy giá thực bán và link tiếp thị liên kết."""
    api_path = "/marketing/product/detail"
    params = {
        "app_key": LAZ_APP_KEY,
        "timestamp": str(int(time.time() * 1000)),
        "sign_method": "sha256",
        "userToken": LAZ_USER_TOKEN,
        "itemId": str(item_id)
    }
    params["sign"] = sign_lazada_request(api_path, params)
    
    resp = requests.get(f"{LAZ_API_GATEWAY}{api_path}", params=params, timeout=15)
    data = resp.json()
    
    result = data.get("result", {}).get("data", {})
    if not result:
        raise ValueError(f"API Lazada trả về lỗi: {data}")
        
    current_price = float(result.get("discountPrice") or result.get("price", 0))
    aff_link = result.get("promotionLink") or f"https://www.lazada.vn/products/-i{item_id}.html"
    return int(current_price), aff_link

def get_watchlist():
    resp = requests.get(SHEET_CSV_URL, timeout=15)
    resp.encoding = "utf-8"
    return list(csv.DictReader(io.StringIO(resp.text)))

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
            item_id = extract_item_id(url)
            current_price, aff_link = get_lazada_product_info(item_id)
            print(f"[OK] {name}: Hiện tại {current_price:,}đ | Mục tiêu {target_price:,}đ")
            
            if current_price <= target_price:
                msg = (
                    f"🔥 <b>KÈO SĂN SALE LAZADA!</b>\n\n"
                    f"📦 <b>Sản phẩm:</b> {name}\n"
                    f"💰 <b>Giá hiện tại:</b> <b>{current_price:,}đ</b>\n"
                    f"🎯 <b>Giá mục tiêu:</b> {target_price:,}đ\n"
                    f"👉 <a href='{aff_link}'>MUA NGAY (CÓ HOÀN TIỀN AFF)</a>"
                )
                send_telegram(msg)
        except Exception as e:
            print(f"[LỖI] {name}: {e}")

if __name__ == "__main__":
    main()