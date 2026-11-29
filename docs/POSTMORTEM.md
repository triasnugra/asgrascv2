# Post-mortem mesin lama (sctn) — dasar desain mesin baru

Sumber: `trades.csv` (406 sinyal, backtest 45 hari, 5 Okt – 19 Nov 2026, 8 koin), `summary.json`, `signal_log.csv` (25 sinyal live), `forward_test.json` (7 trade).
Semua angka dihitung ulang dari berkas, bukan dari ringkasan. Kolom ATR dan konfirmasi trigger **tidak ada** di log, jadi hipotesis yang butuh itu ditandai "tidak dapat diuji".

## Gambaran umum
| Metrik | Nilai |
|---|---|
| Sinyal / CLOSED / CANCELLED / OPEN | 406 / 282 / 122 / 2 |
| Hasil trade tertutup | SL 174 (61,7%), TP2 78, TP1_BE 27, TIMEOUT 3 |
| Win rate / rata-rata R / PF | 37,9% / +0,161 R / 1,23 |
| Rata-rata menang / rata-rata kalah | +2,25 R / −1,12 R (impas win rate sekitar 33%) |
| CI95 rata-rata R | −0,05 … +0,37 (belum signifikan) |
| Status | UNVERIFIABLE (minggu 6,3 dari 20) |

## Hipotesis (maks. 5, berbukti angka)
| # | Hipotesis | Bukti | Status | Tindakan di mesin baru |
|---|---|---|---|---|
| H1 | **Entry basi / terlalu jauh**: limit menunggu retest yang tidak datang | 122 CANCELLED (30,0% dari 406), 119 di antaranya "TP1 tercapai sebelum entry terisi". Semua dari PENDING LIMIT (253): 48,2% dibatalkan; ENTRY ZONE 0 batal. Di `signal_log`, jarak entry–harga pada 20 pending: median 1,01%, rata-rata 1,59%, maks 4,84%, padahal SL hanya 0,7–1,5% | **Terbukti** | Sinyal ditolak bila entry > 0,8 ATR dari harga, harga sudah menempuh >35% jarak entry→TP1, atau sudah melewati zona. Pending kedaluwarsa 3 jam (lama: 24 jam) dan dicatat sebagai EXPIRED, terpisah dari CANCELED |
| H2 | **Biaya memakan edge karena SL dipatok 0,7%** | 282 dari 406 sinyal punya SL tepat 0,70% (lantai tetap, bukan struktur). Fee 0,1% ÷ 0,7% = 0,143 R per trade; rata-rata biaya 0,125 R × 282 trade = **35,2 R**. R bruto rata-rata 0,285 vs neto 0,161: biaya memakan **44%** edge kotor. 28% SL terjadi ≤1 jam, 48% ≤2 jam. **Catatan jujur:** SL% tidak berbeda antar-lebar SL (62,5% pada 0,5–0,8% vs 55,9% pada 1,2–2%), jadi "SL terlalu sempit → lebih banyak SL" **tidak terbukti**; yang terbukti hanya beban biaya | **Sebagian terbukti** (biaya), sebagian tidak (penyebab SL) | SL = ekstrem sweep/level + buffer 0,5 ATR. Sinyal dibuang bila SL > 4% atau biaya > 0,08 R (artinya SL < ±1,5%). Tidak ada pelebaran/penyempitan SL |
| H3 | **deviation_reclaim tanpa konfirmasi close/volume** | 196 dari 282 trade (69,5%) adalah deviation; 63,8% SL vs breakout 59,2% (n=71). Selisih tidak signifikan (z = 0,68). Log tidak menyimpan apakah ada close konfirmasi atau volume | **Tidak dapat diuji** | Dipakai karena aturan metode, bukan karena data: T1 wajib sweep → close 15m kembali ke range → lonjakan volume. Tanpa itu statusnya ARMED (watchlist) |
| H4 | **Edge terkonsentrasi & rapuh** | DOGE (+39,6 R) dan ETH (+33,2 R) = +72,8 R dari total +45,3 R; **tanpa keduanya −27,6 R** (210 trade, −0,13 R/trade). BTC: 38 trade, 84,2% SL, −22,9 R. SHORT 257 vs LONG 25 (91% short; LONG 80% SL, n kecil). Per hari (40 hari): rata-rata +1,13 R, CI95 −1,46…+3,72. Per minggu: dari −0,67 R sampai +0,82 R | **Terbukti** (konsentrasi), arah LONG tidak dapat disimpulkan | Universe Top-30 dengan filter likuiditas; filter bias BTC untuk altcoin; batas 5 sinyal aktif dan 8/hari agar tidak menumpuk sinyal berkorelasi; laporan per koin/arah/trigger/grade/sesi. Tidak ada konklusi "mesin profit" sebelum syarat sampel terpenuhi |
| H5 | **Jam/hari tertentu rugi** | Sesi Asia 00–07 UTC: 82 trade, −0,33 R, PF 0,61; AS 14–21: 131 trade, +0,33 R, PF 1,51. Selasa −0,54 R (n=54), Jumat +1,50 R (n=39). Hanya 288 timestamp unik dalam 40 hari, sinyal berkorelasi | **Tidak diimplementasikan** (risiko overfit) | Tidak ada filter jam dari data ini. Hanya gate dari metode: kalender no-trade dan mode ketat akhir pekan. Laporan per sesi disediakan untuk dipantau di forward test |

## Beda dari mesin lama
| Aspek | Mesin lama | Mesin baru |
|---|---|---|
| Nama trigger | deviation_reclaim, breakout_retest, fib_075 | T1_DEV_SWEEP, T2_BREAK_RETEST, T3_RECLAIM, T3B_IMPULS_PULLBACK (aturan ditulis ulang) |
| Konfirmasi deviation | tidak tercatat | wajib close 15m kembali ke range + lonjakan volume, kalau tidak ARMED |
| Breakout | tidak ada syarat volume | close H1 di luar level + volume ≥1,3× rata-rata, wajib retest |
| SL | lantai tetap 0,7% | ekstrem sweep/level + 0,5 ATR; dibuang bila >4% atau biaya >0,08 R |
| Entry basi | tidak ada uji | jarak entry ≤0,8 ATR, progres ke TP1 ≤35%, belum melewati zona |
| Pending | 24 jam (default simulator lama) | 3 jam, status EXPIRED terpisah |
| Evaluasi | candle 15m | candle 1m; ambigu → stop dulu, ditandai; ENTRY ZONE diisi pada open candle berikutnya |
| Biaya | 0,1% / SL% | (fee 0,08% + slippage 0,04%) / SL%, dan jadi gerbang |
| Target | level lama | struktural (EQ/range, swing, FVG, level bulat), RR ke TP1 ≥1,5, jarak ≤6 ATR |
| Batas sinyal | rata-rata ±9,7 sinyal/hari, 288 timestamp berbeda | maks 5 aktif, 8/hari, 3 pending, cooldown 6 jam setelah SL, dedup zona |
| Universe | 8 koin tetap | Top-30 USDT per volume + filter stablecoin/leveraged/spread/ATR |
| Data | Binance REST/ccxt | Binance → Bitget → OKX → Bybit → Gate (REST publik, fallback otomatis) |
| State | jurnal CSV | JSON append-only, hash rencana, verifikasi tidak ada perubahan |
