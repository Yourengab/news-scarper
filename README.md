# Newsbot

Pipeline scraping berita harian otomatis dari sumber RSS ke SQLite (`history.db`), dilengkapi normalisasi URL, deduplikasi 7 hari, seleksi berbasis keyword, pengecekan `robots.txt`, ekstraksi teks dengan `trafilatura`, serta antarmuka CLI berbasis `typer`.

## Prasyarat

- Python 3.12+
- [`uv`](https://docs.astral.sh/uv/)

## Instalasi

```bash
uv sync
```

## Konfigurasi

1. **Sumber & Parameter Pipeline**: edit [config/config.yaml](config/config.yaml) untuk menambah/menghapus sumber RSS, mengatur keyword per kategori, atau mengubah parameter global (`default_delay_seconds`, `max_retries`, `dedup_window_days`, dll.).
2. **Kredensial Notifikasi (Opsional)**: salin `.env.example` menjadi `.env` lalu isi konfigurasi `NTFY_*` atau `SMTP_*`.

```bash
cp .env.example .env
```

## Penggunaan CLI

```bash
# Jalankan pipeline penuh
uv run newsbot run

# Jalankan satu tahap saja (ingest | select | fetch | extract)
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

## Pengujian

```bash
uv run pytest -v
```

## Deployment (Ubuntu Server + systemd)

File unit dan skrip backup tersedia di folder `deploy/`:

- `deploy/newsbot.service` & `deploy/newsbot.timer`: menjalankan `newsbot run` setiap hari pukul 06:00.
- `deploy/backup.sh`: backup `history.db` dengan `sqlite3 .backup` dan rotasi otomatis 14 hari.
