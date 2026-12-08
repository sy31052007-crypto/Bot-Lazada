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
DROP_ALERT_PERCENT = 10.0  # Ngưỡng % giảm đột ngột so với giá ban đầu để tự báo deal

def extract_item_id(url):
    """Tự động tách Item ID từ cả link dài PC lẫn link rút gọn chia sẻ từ app điện thoại."""
    raw = url.strip()
    if raw.isdigit():
        return raw

    # Lọc lấy đường link http/https nếu người dùng dán cả đoạn văn bản chia sẻ từ app Lazada
    url_match = re.search(r"https?://[^\s]+", raw)
    clean_url = url_match.group(0) if url_match else raw

    # Kiểm tra nếu link đã chứa sẵn Item ID
    match = re.search(r"-i(\d+)", clean_url) or re.search(r"[?&]itemId=(\d+)", clean_url)
    if match:
        return match.group(1)

    # Giải mã link rút gọn trên điện thoại (s.lazada.vn, c.lazada.vn...)
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
    }
    resp = requests.get(clean_url, headers=headers, allow_redirects=True, timeout=15)
    match = re.search(r"-i(\d+)", resp.url) or re.search(r"[?&]itemId=(\d+)", resp.url)
    if match:
        return match.group(1)

    # Dự phòng trường hợp Lazada chuyển hướng bằng mã trang web
    html_match = re.search(r"-i(\d+)-s\d+\.html", resp.text) or re.search(r'"itemId"\s*:\s*"?(\d+)"?', resp.text)
    if html_match:
        return html_match.group(1)

    raise ValueError(f"Không tìm thấy Item ID trong link: {clean_url}")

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

def extract_image(product):
    """Trích xuất URL ảnh đại diện sản phẩm từ API Lazada."""
    img_keys = ("productImage", "mainImage", "image", "picUrl", "imageUrl")
    for key in img_keys:
        val = product.get(key)
        if isinstance(val, str) and val.strip():
            url = val.strip()
            return f"https:{url}" if url.startswith("//") else url

    list_keys = ("pictures", "images", "picUrls")
    for key in list_keys:
        vals = product.get(key)
        if isinstance(vals, list) and vals:
            first = str(vals[0]).strip()
            if first:
                return f"https:{first}" if first.startswith("//") else first

    skus = product.get("skus") or product.get("skuList") or []
    if isinstance(skus, list) and skus:
        for key in img_keys:
            val = skus[0].get(key)
            if isinstance(val, str) and val.strip():
                url = val.strip()
                return f"https:{url}" if url.startswith("//") else url
    return None

def parse_voucher_discount(current_price, voucher_str):
    """Tính số tiền giảm từ cột Ma_giam_gia (hỗ trợ số tiền như 50000, 50k và % như 15%)."""
    if not voucher_str:
        return 0
    s = voucher_str.strip().lower().replace(",", "")
    if not s or s == "0":
        return 0
    if s.endswith("%"):
        pct = float(s[:-1])
        return int(current_price * pct / 100)
    if s.endswith("k"):
        return int(float(s[:-1]) * 1000)
    digits = re.sub(r"[^\d]", "", s)
    return int(digits) if digits else 0

def get_lazada_product_info(item_id):
    """Gọi /marketing/product/feed lấy giá + ảnh và /marketing/product/link lấy link Affiliate."""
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

    image_url = extract_image(product)
    aff_link = (
        product.get("promotionLink")
        or product.get("trackingLink")
        or get_tracking_link(item_id)
        or f"https://www.lazada.vn/products/-i{item_id}.html"
    )
    return current_price, aff_link, image_url

def get_watchlist():
    sep = "&" if "?" in SHEET_CSV_URL else "?"
    resp = requests.get(f"{SHEET_CSV_URL}{sep}_t={int(time.time())}", timeout=15)
    resp.encoding = "utf-8"
    return list(csv.DictReader(io.StringIO(resp.text)))

def send_telegram(text, image_url=None):
    """Gửi kèm ảnh sản phẩm (sendPhoto); tự động chuyển về sendMessage nếu ảnh lỗi."""
    if image_url:
        photo_url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendPhoto"
        resp = requests.post(photo_url, json={
            "chat_id": CHAT_ID,
            "photo": image_url,
            "caption": text[:1024],
            "parse_mode": "HTML"
        }, timeout=15)
        if resp.status_code == 200 and resp.json().get("ok"):
            return

    msg_url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
    requests.post(msg_url, json={
        "chat_id": CHAT_ID,
        "text": text,
        "parse_mode": "HTML"
    }, timeout=15)

def main():
    alerted = set()
    session_baselines = {}  # Tự động lưu giá lần đầu quét được của từng link trong phiên

    for round_idx in range(9):
        items = get_watchlist()
        for item in items:
            name = item.get("Ten_san_pham", "").strip()
            url = item.get("Link_Lazada", "").strip()
            target_str = re.sub(r"[^\d]", "", item.get("Gia_muc_tieu", "").strip())
            base_str = re.sub(r"[^\d]", "", (item.get("Gia_ban_dau") or item.get("Gia_goc") or "").strip())
            voucher_str = (item.get("Ma_giam_gia") or item.get("Giam_gia") or "").strip()

            if not url or url in alerted:
                continue

            target_price = int(target_str) if target_str else None
            try:
                item_id = extract_item_id(url)
                current_price, aff_link, image_url = get_lazada_product_info(item_id)

                # Xác định giá ban đầu: ưu tiên cột Gia_ban_dau trên Sheet, nếu trống thì lấy giá lần quét đầu tiên
                if base_str:
                    base_price = int(base_str)
                else:
                    if url not in session_baselines:
                        session_baselines[url] = current_price
                    base_price = session_baselines[url]

                drop_amount = max(0, base_price - current_price)
                drop_percent = (drop_amount / base_price * 100) if base_price > 0 else 0.0

                discount = parse_voucher_discount(current_price, voucher_str)
                estimated_price = max(0, current_price - discount)

                hit_target = (target_price is not None) and (estimated_price <= target_price)
                hit_drop = drop_percent >= DROP_ALERT_PERCENT

                log_parts = [f"Hiện tại {current_price:,}đ (Mốc {base_price:,}đ, -{drop_percent:.1f}%)"]
                if discount > 0:
                    log_parts.append(f"Sau mã {estimated_price:,}đ")
                if target_price is not None:
                    log_parts.append(f"Mục tiêu {target_price:,}đ")
                print(f"[Lần {round_idx + 1}] [OK] {name}: " + " | ".join(log_parts))

                if hit_target or hit_drop:
                    reasons = []
                    if hit_drop:
                        reasons.append(f"GIẢM SỐC -{drop_percent:.1f}%")
                    if hit_target:
                        reasons.append("CHẠM GIÁ MỤC TIÊU")
                    header = " + ".join(reasons)

                    details = [f"📦 <b>Sản phẩm:</b> {name}"]
                    if hit_drop:
                        details.append(f"📉 <b>Giá ban đầu:</b> {base_price:,}đ (Giảm -{drop_amount:,}đ / -{drop_percent:.1f}%)")
                    details.append(f"🏷️ <b>Giá trên sàn:</b> <b>{current_price:,}đ</b>")
                    if discount > 0:
                        details.append(f"🎟️ <b>Mã giảm dự kiến:</b> -{discount:,}đ ({voucher_str})")
                        details.append(f"💰 <b>Giá ước tính sau mã:</b> <b>{estimated_price:,}đ</b>")
                    if target_price is not None:
                        details.append(f"🎯 <b>Giá mục tiêu:</b> {target_price:,}đ")
                    details.append(f"👉 <a href='{aff_link}'>MUA NGAY (CÓ HOÀN TIỀN AFF)</a>")

                    msg = f"🔥 <b>KÈO SĂN SALE LAZADA ({header})!</b>\n\n" + "\n".join(details)
                    send_telegram(msg, image_url=image_url)
                    alerted.add(url)
            except Exception as e:
                print(f"[Lần {round_idx + 1}] [LỖI] {name}: {e}")

        if round_idx < 8:
            time.sleep(30)

if __name__ == "__main__":
    main()
