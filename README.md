# TikTok Stories Watcher & Downloader

Script cào danh sách TikTok Stories (hỗ trợ tài khoản riêng tư chỉ cho follower xem thông qua cookies của nick đã follow), tự động tải về nếu chưa có, và server chạy liên tục phát hiện story mới để gửi về Telegram.

## 1. Cài đặt

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
playwright install chromium
```

## 2. Cấu hình

Copy `.env.example` thành `.env`:

```bash
cp .env.example .env
```

Điền các thông tin trong `.env`:
- `TELEGRAM_BOT_TOKEN`: Token bot tạo từ `@BotFather`
- `TELEGRAM_CHAT_ID`: Chat ID / Group ID / Channel ID nhận video
- `TIKTOK_USERNAMES`: Danh sách username cần theo dõi, cách nhau dấu phẩy (vd: `example_user`)
- `COOKIES_FILE`: Đường dẫn tới file cookies (mặc định `cookies.json`)

### Cách lấy Cookies TikTok (bắt buộc với nick để riêng tư / follower-only)

**Cách 1: Tự mở trình duyệt để đăng nhập và lưu cookies tự động**
```bash
python login.py
```
Trình duyệt Chromium sẽ tự mở tới trang đăng nhập TikTok. Bạn chỉ cần đăng nhập (quét QR / mật khẩu / OTP), ngay khi thấy cookie `sessionid`, script sẽ tự lưu toàn bộ cookies vào `cookies.json` (hoặc đường dẫn `COOKIES_FILE` trong `.env`) và tự đóng trình duyệt.

**Cách 2: Export thủ công từ Chrome**
1. Đăng nhập TikTok trên Chrome bằng tài khoản đã follow người đó.
2. Dùng extension **Cookie-Editor** (hoặc **Get cookies.txt LOCALLY**) để export cookies của `https://www.tiktok.com`.
3. Lưu thành `cookies.json` (hoặc `cookies.txt`) ngay trong thư mục project.

> Lưu ý: Không chia sẻ file `cookies.json` vì nó chứa `sessionid` đăng nhập của bạn.

## 3. Sử dụng

### Chạy script cào & tải 1 lần
```bash
# Chỉ tải về máy (lưu vào downloads/<username>/)
python fetch_stories.py example_user

# Tải về và gửi những story mới lên Telegram
python fetch_stories.py example_user --telegram

# Chỉ gửi lên Telegram, không giữ lại file trên máy/VPS
python fetch_stories.py example_user --telegram --no-save
```

### Chạy server theo dõi liên tục
```bash
make watch
# Hoặc:
python server.py --no-save
```
Khi chạy `server.py` (hoặc Docker):
- Nếu cookie hết hạn hoặc lỗi, bot tự nhắn cảnh báo về Telegram (tối đa 1 lần mỗi 4 tiếng).
- Để cập nhật cookie từ xa: chạy `make login` trên máy tính rồi **gửi thẳng file `cookies.json` vào chat Telegram cho bot** — server tự lưu và quét lại ngay, không cần SSH hay `scp`.
- Hỗ trợ lệnh Telegram: `/status` (xem trạng thái), `/check` (quét story ngay).

Chạy ngầm bằng `nohup`:
```bash
nohup .venv/bin/python server.py > watcher.log 2>&1 &
```
