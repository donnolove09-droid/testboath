# LQ World Chat — Web gửi tin kênh chat thế giới (Garena Liên Quân Mobile VN)

Web chạy bằng Python (chỉ cần thư viện `requests`), deploy được trên **Render** (hoặc Vercel dạng container).
Gắn file `acc.txt` (user|pass) → bot tự đăng nhập Garena → lấy chat accessToken → gửi nội dung tuỳ chỉnh vào kênh chat thế giới.

## Cấu trúc

| File | Chức năng |
|---|---|
| `garena_login.py` | Đăng nhập Garena MSDK (TCP `mconnect.gxx.garenanow.com:19000`, mã hoá XTEA) → lấy redirect OAuth code cho site cộng đồng |
| `chat_api.py` | Client chat: `congdong.lienquan.garena.vn/api/chat/user` → `accessToken`; `chat.gws.garena.vn/public-api` → đọc/gửi tin, tìm kênh từ sự kiện |
| `engine.py` | Quản lý acc, tự đăng nhập, lưu acc ra `accounts.json`, vòng lặp gửi tin (xoay vòng acc + nội dung), tự đăng nhập lại khi token hết hạn |
| `app.py` | Web server + REST API (chuẩn thư viện, không cần framework) |
| `static/index.html` | Giao diện 3 tab: Tài khoản / Kênh chat / Gửi tin |
| `render.yaml`, `Dockerfile`, `Procfile` | Cấu hình deploy Render / Docker |

## API đã reverse

```
ĐĂNG NHẬP (MSDK TCP)
  mconnect.gxx.garenanow.com:19000
  CMD_LOGIN_PREPARE(256) -> salt + verify_code
  CMD_LOGIN(257)         -> uid + session_key
  CMD_APP_OAUTH_LOGIN(439) app_id=100054, redirect=https://congdong.lienquan.garena.vn/auth/login/callback
  -> redirect URL chứa ?code=...  (mở URL này để nhận cookie phiên)

CHAT (HTTPS, header X-Api-Key: <accessToken>)
  GET  https://congdong.lienquan.garena.vn/api/chat/user          -> {accessToken}
  GET  https://chat.gws.garena.vn/public-api/messages/{channelId}?messageTimestamp=..&prevLimit=20&nextLimit=0
  POST https://chat.gws.garena.vn/public-api/messages/{channelId}  body {"message":"..."}
  PUT/DELETE https://chat.gws.garena.vn/public-api/messages/{msgId}
  POST https://chat.gws.garena.vn/public-api/channels/{channelId}/mark-messages-as-read
  GET  https://chat.gws.garena.vn/public-api/channels/{channelId}/unread-count

KÊNH (channelId = roomRoomChatId)
  GET https://congdong.lienquan.garena.vn/api/event/search/
  GET https://congdong.lienquan.garena.vn/api/event/my-events
  GET https://congdong.lienquan.garena.vn/api/event/detail/?eventId=...
```

## Deploy lên Render

### Cách 1 — Blueprint (nhanh nhất)
1. Đưa thư mục này lên một repo GitHub (private cũng được).
2. Render Dashboard → **New → Blueprint** → chọn repo → Render đọc `render.yaml` → **Apply**.
3. Xong, mở link `https://<tên-service>.onrender.com`.

### Cách 2 — Web Service thủ công
1. Render → **New → Web Service** → kết nối repo (hoặc upload dạng repo).
2. Điền:
   - Runtime: **Python 3.11**
   - Build Command: `pip install -r requirements.txt`
   - Start Command: `python app.py`
   - Health check path: `/health`
3. **Create Web Service** → đợi build xong, mở link.

### Lưu ý quan trọng trên Render
- Gói **Free** sẽ "ngủ" sau ~15 phút không có request → acc đã đăng nhập và vòng gửi đang chạy sẽ dừng.
  Muốn chạy 24/7: dùng gói paid, hoặc gọi `/health` định kỳ bằng cron/uptimerobot.
- Ổ đĩa Render free là tạm thời: `accounts.json` mất khi service restart → dán lại `acc.txt` (hoặc gắn Persistent Disk nếu có).
- Render cho phép outbound TCP ra cổng 19000 nên luồng đăng nhập Garena chạy bình thường.

### Vercel
Vercel không phù hợp cho server chạy dài + vòng lặp nền như cái này (serverless, giới hạn thời gian).
Nếu vẫn muốn Vercel: deploy dạng Docker (cần gói trả phí) hoặc chỉ dùng Render. **Khuyên dùng Render.**

### Chạy local (để thử)
```bash
pip install -r requirements.txt
python app.py          # mặc định cổng 8000, đổi bằng biến PORT
```

## Cách dùng trên web

1. **Tab Tài khoản** → dán danh sách acc (mỗi dòng `user|pass`, hỗ trợ cả `user:pass`, `user tab pass`, `user pass`),
   hoặc bấm **Chọn file acc.txt**. Bấm **Thêm acc** → bot **tự động đăng nhập** luôn (giới hạn 5 acc cùng lúc).
   - Trạng thái: `Chờ` → `Đang đăng nhập` → `Sẵn sàng` / `Lỗi` (kèm lý do: sai mật khẩu, bị khoá, captcha...).
2. **Tab Kênh chat** → nhập `channelId` của kênh thế giới, hoặc bấm **Tìm kênh từ sự kiện** (lấy `roomRoomChatId` từ các sự kiện cộng đồng),
   hoặc bấm **Dò kênh thế giới** (thử một loạt channelId ứng viên: `world`, `thegioi`, `global`...).
   Bấm **Đọc thử tin** để xem kênh có đọc được không.
3. **Tab Gửi tin** → dán nội dung (mỗi dòng 1 tin, bot xoay vòng), đặt khoảng cách (ms) và số tin (0 = vô hạn) → **Bắt đầu gửi**.
   - Nếu acc chưa đăng nhập xong, bot tự chờ đăng nhập xong rồi tự bắt đầu gửi.
   - Token hết hạn giữa chừng → bot tự đăng nhập lại acc đó.
4. Log hiển thị trực tiếp: đã gửi / lỗi / trạng thái.

## REST API (cho bot/tool khác gọi)

| Method | Đường dẫn | Body |
|---|---|---|
| GET | `/health` | — |
| GET | `/api/status` | — |
| GET | `/api/accounts` | — |
| POST | `/api/accounts/add` | `{"text":"user|pass\n..."}` |
| POST | `/api/accounts/login` | `{"ids":["..."]}` (bỏ trống = tất cả) |
| POST | `/api/accounts/delete` | `{"id":"..."}` |
| POST | `/api/accounts/clear` | — |
| GET | `/api/channel/find` | — |
| POST | `/api/channel/scan` | `{"extra":["..."]}` |
| POST | `/api/channel/probe` | `{"channel":"..."}` |
| POST | `/api/spam/start` | `{"channel":"...","texts":["..."],"interval_ms":1500,"count":0}` |
| POST | `/api/spam/stop` | — |

## Ghi chú kỹ thuật

- `channelId` của kênh chat thế giới phụ thuộc vào từng game/khu vực; nếu các ứng viên ở nút **Dò kênh thế giới** không ra,
  bắt gói tin của app khi mở kênh thế giới để lấy `channelId` rồi nhập tay vào ô channel.
- Tài khoản lưu trong `accounts.json` (plain text) — đừng commit file này lên GitHub công khai.
- Garena có thể đổi API/bật captcha bất cứ lúc nào; lỗi `CAPTCHA` trong log nghĩa là acc đó bị yêu cầu captcha.
