PYTHON := .venv/bin/python
.DEFAULT_GOAL := send

.PHONY: help login run send watch up logs down

help:
	@echo "Lệnh ngắn:"
	@echo "  make login   - Mở trình duyệt đăng nhập TikTok lấy cookies.json"
	@echo "  make run     - Cào story 1 lần, tải về & gửi Telegram"
	@echo "  make send    - Cào story 1 lần, chỉ gửi Telegram (không giữ file)"
	@echo "  make watch   - Chạy server theo dõi liên tục 24/24"
	@echo "  make up      - Chạy bằng Docker Compose ở chế độ ngầm"
	@echo "  make logs    - Xem log Docker Compose"
	@echo "  make down    - Tắt Docker Compose"

login:
	$(PYTHON) login.py

run:
	$(PYTHON) fetch_stories.py --telegram

send:
	$(PYTHON) fetch_stories.py --telegram --no-save

watch:
	$(PYTHON) server.py

up:
	docker compose up -d --build

logs:
	docker compose logs -f

down:
	docker compose down
