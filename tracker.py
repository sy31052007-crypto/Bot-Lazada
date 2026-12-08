import csv
import hashlib
import hmac
import io
import json
import os
import re
import time
import requests

BOT_TOKEN = os.environ["BOT_TOKEN"]
CHAT_ID = os.environ["CHAT_ID"]
SHEET_CSV_URL = os.environ["SHEET_CSV_URL"]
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

def call_lazada_api(api_path, extra_params):
    params = {
        "app_key": LAZ_APP_KEY,
        "timestamp": str(int(time.time() * 1000)),
        "sign_method": "sha256",
        "userToken": LAZ_USER_TOKEN,
    }
    params.update(extra_params)
    params["sign"] = sign_lazada_request(api_path, params)
    resp = requests.get(f"{LAZ_API_GATEWAY}{api_path}", params=params, timeout=15)
    return resp.json()

def get_tracking_link(item_id):
    """Lấy link Affiliate rút gọn qua /marketing/product/link."""
    data = call_lazada_api("/marketing/product/link", {"productId": str(item_id)})
    res = data.get("result", {}).get("data") or data.get("data") or {}
    if isinstance(res, list) and res:
        res = res[0]
    if isinstance(res, dict):
        return res.get("trackingLink") or res.get("promotionLink")
    return None

def extract_price(product):
    """Trích xuất giá bán hiện tại từ dữ liệu sản phẩm trả về."""
    price_keys = ("discountPrice", "salePrice", "promotionPrice", "price", "originalPrice")
    for key in price_keys:
        val = product.get(key)
        if val not in (None, "", 0, "0"):
            return int(float(val))
    skus = product.get("skus") or product.get("skuList") or []
    if isinstance(skus, list) and skus:
        for key in price_keys:
            val = skus[0].get(key)
            if val not in (None, "", 0, "0"):
                return int(float(val))
    return 0

def get_lazada_product_info(item_id):
    """Gọi /marketing/product/feed lấy giá và /marketing/product/link lấy link Affiliate."""
    data = call_lazada_api("/marketing/product/feed", {
        "offerType": "1",
        "productIds": json.dumps([int(item_id)]),
        "page": "1",
        "limit": "10",
    })
    res_data = data.get("result", {}).get("data")
    if res_data is None:
        res_data = data.get("data")
    if isinstance(res_data, dict):
        res_data = res_data.get("list") or res_data.get("products") or res_data.get("items") or []

    if not isinstance(res_data, list) or not res_data:
        raise ValueError(f"Link này không tham gia Lazada Affiliate (hoặc sai Item ID): {data}")

    product = res_data[0]
    
    current_price = extract_price(product)
    if current_price <= 0:
        raise ValueError(f"Không đọc được trường giá trong dữ liệu trả về: {product}")

    aff_link = (
        product.get("promotionLink")
        or product.get("trackingLink")
        or get_tracking_link(item_id)
        or f"https://www.lazada.vn/products/-i{item_id}.html"
    )
    return current_price, aff_link

def get_watchlist():
    sep = "&" if "?" in SHEET_CSV_URL else "?"
    resp = requests.get(f"{SHEET_CSV_URL}{sep}_t={int(time.time())}", timeout=15)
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
    alerted = set()
    # Quét 9 lần, mỗi lần cách nhau 30 giây (tổng ~4 phút cho mỗi phiên 5 phút)
    for round_idx in range(9):
        items = get_watchlist()
        for item in items:
            name = item.get("Ten_san_pham", "").strip()
            url = item.get("Link_Lazada", "").strip()
            target_str = item.get("Gia_muc_tieu", "").strip()

            if not url or not target_str or url in alerted:
                continue

            target_price = int(target_str)
            try:
                item_id = extract_item_id(url)
                current_price, aff_link = get_lazada_product_info(item_id)
                print(f"[Lần {round_idx + 1}] [OK] {name}: Hiện tại {current_price:,}đ | Mục tiêu {target_price:,}đ")

                if current_price <= target_price:
                    msg = (
                        f"🔥 <b>KÈO SĂN SALE LAZADA!</b>\n\n"
                        f"📦 <b>Sản phẩm:</b> {name}\n"
                        f"💰 <b>Giá hiện tại:</b> <b>{current_price:,}đ</b>\n"
                        f"🎯 <b>Giá mục tiêu:</b> {target_price:,}đ\n"
                        f"👉 <a href='{aff_link}'>MUA NGAY (CÓ HOÀN TIỀN AFF)</a>"
                    )
                    send_telegram(msg)
                    alerted.add(url)
            except Exception as e:
                print(f"[Lần {round_idx + 1}] [LỖI] {name}: {e}")

        if round_idx < 8:
            time.sleep(30)

if __name__ == "__main__":
    main()
