# Newsbot

Pipeline scraping berita harian otomatis dari sumber RSS ke SQLite (`history.db`), dilengkapi normalisasi URL, deduplikasi 7 hari, seleksi berbasis keyword, pengecekan `robots.txt`, ekstraksi teks dengan `trafilatura`, ringkasan AI lokal via **Ollama**, serta pengiriman **email newsletter** harian otomatis.

## Prasyarat

- Python 3.12+
- [`uv`](https://docs.astral.sh/uv/)
- **Ollama** (opsional, diinstal terpisah di server untuk ringkasan AI lokal)

## Instalasi

```bash
uv sync
```

## Setup Ollama (Prasyarat Terpisah di Server)

Newsbot tidak menginstal Ollama atau mengunduh model secara otomatis. Pastikan Ollama sudah terpasang dan berjalan di server:

```bash
# Unduh model secara manual sesuai konfigurasi default
ollama pull qwen3:4b

# Uji konektivitas API lokal Ollama
curl -s http://127.0.0.1:11434/api/tags
```

## Konfigurasi

1. **Sumber & Parameter Pipeline**: edit [config/config.yaml](config/config.yaml) untuk menambah/menghapus sumber RSS, mengatur keyword per kategori, atau mengubah parameter global.
2. **Environment Variables (`.env`)**: salin `.env.example` menjadi `.env` lalu isi konfigurasi SMTP/ntfy serta Ollama:

```bash
cp .env.example .env
```

Variabel Ollama di `.env`:

```env
OLLAMA_BASE_URL=http://127.0.0.1:11434
OLLAMA_MODEL=qwen3:4b
OLLAMA_TIMEOUT=180
```

## Penggunaan CLI

```bash
# Jalankan pipeline penuh (ingest -> select -> fetch -> extract -> summarize -> newsletter)
uv run newsbot run

# Jalankan satu tahap saja (ingest | select | fetch | extract | summarize)
# Catatan: eksekusi single-stage tidak mengirim newsletter
uv run newsbot run --stage ingest

# Lihat ringkasan run terakhir dan jumlah artikel per status
uv run newsbot status

# Ulangi artikel berstatus failed yang masih dalam batas retry
uv run newsbot retry-failed

# Ekspor artikel berstatus extracted ke JSON atau CSV
uv run newsbot export --format json --date 2026-12-09
uv run newsbot export --format csv

# Tampilkan daftar sumber aktif
uv run newsbot sources list
```

## Cara Kerja Newsletter & Fallback Ringkasan

- **Newsletter**: Setelah setiap `newsbot run` penuh yang berstatus `success` atau `partial`, Newsbot membuat ringkasan plain-text (`Newsbot Daily Briefing - Run #<run_id>`) berisi statistik pipeline dan daftar artikel pada run tersebut, lalu mengirimkannya melalui `send_notification()` (SMTP/ntfy). Pengiriman dicatat di tabel `newsletter_deliveries` agar tidak terjadi duplikasi.
- **Fallback Ringkasan**: Jika Ollama tidak tersedia, timeout, atau mengembalikan respons kosong/tidak valid, pipeline scraping **tidak** dianggap gagal. Newsbot menggunakan urutan fallback:
  1. Ringkasan AI dari Ollama (`status=success`)
  2. Ringkasan RSS asli (`status=fallback`)
  3. Ringkasan ekstraktif lokal dari 3 kalimat awal teks artikel (`status=fallback`)
  4. `"Ringkasan tidak tersedia."` (`status=failed`)

## Troubleshooting Ollama

- **Connection refused (`http://127.0.0.1:11434`)**: Pastikan service Ollama berjalan (`systemctl status ollama` atau `ollama serve`).
- **Model tidak ditemukan**: Jalankan `ollama list` untuk memeriksa model terpasang, lalu `ollama pull qwen3:4b`.
- **Timeout**: Naikkan `OLLAMA_TIMEOUT` di `.env` (mis. `300`) jika menggunakan hardware dengan CPU/RAM terbatas.

## Pengujian

```bash
uv run pytest -v
uv run python -m compileall -q src/newsbot
```

## Deployment (Ubuntu Server + systemd)

File unit dan skrip backup tersedia di folder `deploy/`:

- `deploy/newsbot.service` & `deploy/newsbot.timer`: menjalankan `newsbot run` setiap hari pukul 06:00.
- `deploy/backup.sh`: backup `history.db` dengan `sqlite3 .backup` dan rotasi otomatis 14 hari.
