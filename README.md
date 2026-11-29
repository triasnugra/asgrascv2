# Mesin Scalping Eliz (versi baru)

Mesin **analisis + sinyal** scalping crypto berbasis metode Eliz (X @eliz883 + YouTube). Berjalan penuh di **GitHub Actions**, dashboard di **GitHub Pages**. Tanpa server, tanpa API key, **tanpa auto-trading**.

> Analisis otomatis berbasis aturan, **bukan saran finansial**. Tidak ada jaminan profit. Semua parameter adalah **hipotesis** (`config.yaml`), bukan hasil optimasi. Status statistik tetap **UNVERIFIABLE** sampai ≥150 trade dan ≥20 minggu forward test dengan batas bawah CI95 expectancy > 0.

## Cara pasang (8 langkah)
1. Buat repo GitHub baru (**publik** disarankan: cron 15 menit ≈ 2.000–3.000 menit/bulan, melebihi kuota gratis repo privat).
2. Upload **seluruh isi** zip ini ke root repo (termasuk folder `.github/`, `src/`, `tests/`, `docs/`, `data/`).
3. `Settings → Pages → Build and deployment → Source: GitHub Actions`.
4. `Settings → Actions → General → Workflow permissions: Read and write permissions`.
5. Tab **Actions → run-analysis → Run workflow** (centang `demo` dulu untuk tes pipeline, lalu jalankan tanpa demo).
6. Setelah hijau, buka `https://<user>.github.io/<repo>/`.
7. Cek tab **Status Mesin**: provider mana yang terpakai dan peringatan data. Jika Binance diblokir (HTTP 451), mesin otomatis memakai Bitget/OKX/Bybit/Gate.
8. Jalankan **run-backtest** (default 45 hari) agar tab Backtest terisi. `evaluate-daily` jalan otomatis tiap hari 00:10 UTC.

Lokal: `pip install -r requirements.txt && python -m unittest discover -s tests && python -m src.main --demo`.

## Alur
`ambil data (4h/1h/15m) → konteks BTC → range & level → trigger T1/T2/T3 → SL/target/RR/biaya → uji basi → skor → batas global → simpan append-only → evaluasi candle 1m → statistik → dashboard`.
Hasil kosong (tidak ada sinyal) adalah output yang valid.

## Aturan sumber → modul
| Aturan (materi Eliz / prompt) | Modul |
|---|---|
| Kerja di range, utamanya H1; tengah range = no man's land | `src/core/range_detect.py`, `RangeBox.position`, catatan di `engine.analyze_symbol` |
| Deviation/sweep high-low range + close kembali + volume → ARMED bila belum | `src/core/triggers.py::t1_deviation` |
| Breakout hanya bila close + volume, entry di retest, jangan kejar harga | `triggers.py::t2_breakout_retest` + uji basi `core/risk.py` |
| Reclaim level yang sempat hilang (≥2 close H1) | `triggers.py::t3_reclaim` |
| Momentum → pullback ke zona fib 0.5–0.75 → konfirmasi | `triggers.py::t3b_impulse_pullback`, `levels.fib_zone` |
| Bias BTC/struktur, scalp long saat long season, short saat short season | `src/core/bias.py` (struktur H1/H4, EMA100, posisi range, filter BTC untuk altcoin) |
| EMA flip, RSI divergence, OBV, pola candle | `indicators.py`, `scoring.py` |
| Likuiditas/heatmap hanya konfirmasi, bukan trigger tunggal | Likuiditas hanya **proksi** (equal highs/lows sebagai target) di `scoring.py`; tidak pernah memicu sinyal |
| Pantulan pertama lebih valid dari ke-2/3 (decay zona) | `scoring.py` (bobot `first_reaction`) |
| Invalidasi jelas & dekat, SL kecil, RR ≥1.5, TP bertingkat, BE setelah TP1 | `core/risk.py` |
| Kapan TIDAK trading: kalender (FOMC), akhir pekan, batas sinyal | `core/gates.py`, `core/engine.select_signals` |
| Tanpa trigger tidak ada sinyal | `engine.analyze_symbol` (hanya temuan trigger yang diproses) |

## Struktur
```
config.yaml                 semua parameter (hipotesis)
index.html                  dashboard (Lightweight Charts 4.1.3 pinned)
src/main.py                 run live | src/backtest/run.py  walk-forward
src/core/                   range, level, bias, trigger, risk, skor, gate, engine
src/data/                   providers (5 REST + fallback), synthetic (demo/tes)
src/tracker/                simulator 1m, store append-only
src/stats.py, src/report/   statistik R, situs, snapshot harian
data/state.json             state sinyal (di-commit bot, append-only)
tests/                      68 tes (unittest)
.github/workflows/          run-analysis, run-backtest, evaluate-daily
docs/POSTMORTEM.md          diagnosis mesin lama
```

## Post-mortem singkat (detail + bukti: `docs/POSTMORTEM.md`)
1. **Entry basi**: 30% sinyal CANCELLED (119 "TP1 tercapai sebelum entry terisi"); 48% pending dibatalkan → uji basi + pending 3 jam.
2. **Biaya vs SL 0,7%**: 282/406 sinyal punya SL lantai 0,70% → biaya 0,125 R/trade memakan 44% edge kotor → gerbang biaya, SL struktural 1,5–4%.
3. **Deviation tanpa konfirmasi**: tidak dapat diuji dari log; dipakai karena aturan metode.
4. **Edge terkonsentrasi**: DOGE+ETH = +72,8 R, sisanya −27,6 R; BTC 84% SL → universe luas, filter BTC, batas sinyal.
5. **Pola jam/hari**: ada, tapi berisiko overfit → tidak diimplementasikan.

## Asumsi & batasan (jujur)
- **Belum diuji ke API live** (lingkungan pembuatan tanpa internet). Parser provider diuji dengan fixture berformat dokumentasi publik; detail paging (mis. OKX/Bitget) dapat butuh penyesuaian kecil pada run pertama. Lihat tab *Status Mesin* dan log artifact.
- **Backtest belum dijalankan pada data pasar nyata**; yang dijalankan hanya data sintetis untuk tes pipeline. Tidak ada klaim performa.
- Backtest punya survivorship bias (universe = koin hari ini), data historis penyedia bisa berbeda dari live, sinyal antar-koin berkorelasi. Ukuran sampel kecil → CI lebar.
- Simulasi konservatif: stop dulu bila ambigu dalam satu candle 1m (ditandai), ENTRY ZONE diisi di open candle berikutnya, fee+slippage kasar. Bukan hasil eksekusi nyata.
- Heatmap/likuiditas **tidak tersedia gratis** → hanya proksi struktur. Funding/OI/order book tidak dipakai.
- Indikator ditulis sendiri (EMA, RSI, ATR, OBV, fractal, pola candle) agar mesin tidak gagal karena dependensi; `pandas-ta-classic` **tidak dipakai**.
- Kalender: hanya keputusan FOMC 9 Des 2026 (17:00–22:00 UTC, blok). **Verifikasi tanggal di sumber resmi**; tambah CPI/libur di `gates.no_trade_windows`.
- Bobot skor dan ambang adalah hipotesis; jangan diubah tanpa bukti walk-forward/forward test.
