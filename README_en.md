# PC-FX Multi Audio Dumper V2.1

[日本語版 README](README.md)

> ⚠️ **IMPORTANT: VOLUME WARNING**  
> This program outputs maximum-amplitude square waves (loud modem-like high-pitched beep tones) for data transmission. **The audio output from the PC-FX will be very loud. Please lower the volume on your TV, monitor, PC speakers, or headphones before running this software.**

---

## 1. Overview & Key Features

**PC-FX Multi Audio Dumper** is a homebrew utility suite for dumping **System BIOS (1MB)**, **Internal Backup RAM (32KB)**, and **External Backup Memory Pack FX-BMP (128KB)** from a real NEC PC-FX console to a PC via its stereo RCA audio output.

### Key Features
* **Stereo / Mono Output Toggle**: Choose between `STEREO (L/R 2CH)`—which assigns two separate blocks to PSG Ch0 (Left) and Ch1 (Right) simultaneously for 2x throughput—and `MONO (SAME L+R)`, which outputs the exact same signal in-phase on both channels.
* **3-Step Transfer Speed Selection**: Switch between `1X (600bps)`, `2X (1200bps)`, and `4X (2400bps)` (effective throughput in Stereo parallel mode: **1,200 / 2,400 / 4,800 bps**).
* **Intuitive Cursor UI & Custom Block Range**: Navigate options with `UP/DOWN` and adjust values with `LEFT/RIGHT`. If specific blocks fail to decode, use `CUSTOM RANGE` to specify exact start and end block numbers and retransmit only the missing blocks.
* **Auto-Caching, Merging & SHA-1 Verification (Python Decoder)**: Successfully decoded blocks are automatically cached in `output_dumps/block_cache.pkl` and skipped on subsequent runs. Once all 10 BIOS parts are complete, they are automatically merged into `pcfx_bios.rom` and verified against known SHA-1 hashes (`PC-FX BIOS v1.00` / `v1.01`).
* **AI-Assisted Development**: AI (LLM) was used in the design and implementation of this software (`main.c` and `decode_pcfx.py`).

### File Structure

```text
.
├── README.md                  # Japanese documentation
├── README_en.md               # English documentation
├── LICENSE                    # Project license (MIT License)
├── THIRD_PARTY_LICENSES.txt   # Third-party license notices for the pre-built binary
├── pcfx_src/                  # PC-FX transmitter source files
│   ├── main.c                 # Main C source code
│   ├── Makefile               # Build configuration
│   └── cdlink.txt             # CD-ROM track & boot layout configuration
└── pc_decoder/                # PC-side Python decoder
    └── decode_pcfx.py         # Python script to demodulate WAV files into binary dumps
```
*(A **pre-built bootable CD-ROM image (`pcfx_dumper.cue` / `pcfx_dumper.bin`)** ready to burn to CD-R is available on the [Releases](../../releases) page.)*

---

## 2. Capturing Audio from the PC-FX

### Requirements & Preparation
* NEC PC-FX console (capable of booting CD-R homebrew)
* Stereo RCA audio cable (PC-FX rear L/R audio out ⇔ PC Line-In or USB audio interface)
  * *A well-shielded stereo cable is recommended to prevent crosstalk and audio dropouts.*
* Audio recording software on PC (e.g., Audacity)
  * **Recommended Recording Format**: **Stereo (2ch) / 48,000 Hz / 16-bit WAV** *(or **96,000 Hz** when using `4X` mode)*

### Controller Mapping

| Button | Function |
| :--- | :--- |
| **`UP / DOWN`** | Move menu cursor (`TARGET` / `RANGE` / `START` / `END` / `OUTPUT` / `SPEED`) |
| **`LEFT / RIGHT`** | Change selected setting *(hold to rapidly adjust `START` / `END`)* |
| **`I` or `RUN`** | Start audio transmission |
| **`II` or `SELECT` (Hold)** | Abort current transmission (`ABORT`) |

### Capture Steps
1. **Make sure your TV, speaker, or headphone playback volume is turned down low.**
2. Configure your settings on the PC-FX screen:
   * `TARGET`: Dump target (`SYSTEM BIOS` / `INT SRAM` / `EXT BMP`)
   * `RANGE`: BIOS part (`PART 00` – `09`) or manual block range (`CUSTOM RANGE`)
   * `START` / `END`: Start and end block numbers when `CUSTOM RANGE` is selected
   * `OUTPUT`: `STEREO(L/R 2CH)` (recommended, 2x speed) or `MONO(SAME L+R)`
   * `SPEED`: `1X(600bps)` / `2X(1200bps)` / `4X(2400bps)`
3. Start **Stereo recording** in your PC recording software and wait 1–2 seconds of silence.
4. Press **`I` or `RUN`** on the PC-FX to start transmission (a brief warm-up signal plays first, followed by the data blocks).
5. Once the screen displays `STATUS : COMPLETE!`, wait 1–2 seconds, stop recording, and save the audio as a **WAV** file.
   * *Note: **There are no specific naming rules for the saved WAV files.** During decoding, the script automatically identifies the target type and block ID from each packet header and places the data in the proper position.*

> **Recording Level Tip**: Adjust your PC's input gain so peak levels stay around **60%–80%**. Avoid clipping (peaks hitting 100%), as flat-topped waveforms cause zero-crossing errors.

---

## 3. Decoding on the PC (WAV → Binary)

Requires **Python 3.8 or higher** (uses only standard libraries; no external dependencies).

### Basic Decode Command
Run `decode_pcfx.py` from your terminal or command prompt with one or more WAV files:

```bash
python pc_decoder/decode_pcfx.py recording_part00.wav
```

Processing multiple WAV files at once:
```bash
python pc_decoder/decode_pcfx.py part00.wav part01.wav part02.wav
```

### Deep Retry Mode (`-rt` Option)
If any chunks fail (`[NG]`) during normal decoding, pass the `-rt` flag to enable deep recovery using differential filters, wave-period analysis, and up to 2-bit error correction:

```bash
python pc_decoder/decode_pcfx.py -rt recording_part00.wav
```

### Output Files (in `output_dumps/` inside your working directory)
* **SYSTEM BIOS (1MB)**:
  * Individual parts: `part_00.bin` – `part_09.bin` (103 blocks per part; 97 blocks for `part_09.bin`)
  * Once all 10 parts are complete, they are automatically merged into **`pcfx_bios.rom`** (1,048,576 bytes).
  * Automatically computes the SHA-1 hash and verifies whether it matches `PC-FX BIOS v1.00` or `v1.01`.
* **INT SRAM (32KB)**: `internal_sram.bin` (32,768 bytes)
* **EXT BMP (128KB)**: `external_bmp.bin` (131,072 bytes)

### Recovering Missing Blocks & Resetting Cache
* **Filling in Missing Blocks**: If any blocks are missing, set `RANGE` to `CUSTOM RANGE` on the PC-FX, transmit only the block numbers listed under `Missing: [...]`, and run `decode_pcfx.py` on the new recording. Previously decoded blocks are skipped automatically via cache.
* **Resetting the Cache**: When dumping a different console or new save data, delete **`output_dumps/block_cache.pkl`** (or the entire `output_dumps` folder) beforehand to avoid mixing data from different dumps.

---

## 4. Burning to CD-R (and Building from `main.c`)

> 💡 **Using the Pre-Built Disc Image**  
> If you use the pre-built CD-ROM image (`pcfx_dumper.cue` / `pcfx_dumper.bin`) downloaded from the [Releases](../../releases) page, you can skip the "Prerequisites" and "Build Steps" below and proceed directly to **"Burning to CD-R"**.

### Prerequisites (When Building from Source)
* **v810-gcc** (Cross-compiler toolchain targeting the NEC V810)
* **liberis** (Ensure the `LIBERIS` environment variable is properly configured; compatible with `libpcfx`)
* **pcfxtools** (Ensure `pcfx-cdlink` is available in your `PATH`)
* **Disc Burning Software**: ImgBurn or any software supporting `.bin` + `.cue` disc images

### Build Steps
1. Open your terminal, navigate to the `pcfx_src/` directory, and run `make` *(on Windows, using WSL2 or MSYS2 is recommended)*:

```bash
cd pcfx_src
make clean
make cd
```

Upon successful compilation, a bootable **`pcfx_dumper.cue`** and **`pcfx_dumper.bin`** (along with track data files) will be generated.

### Burning to CD-R
1. Insert a blank CD-R into your PC drive and open your burning software (e.g., ImgBurn).
2. Select **"Write image file to disc"** and load the generated **`pcfx_dumper.cue`** file.
3. Set the write speed to the **lowest speed supported by your drive** (e.g., **8x – 16x**) for reliable reading on real PC-FX hardware.

---

## 5. Practical Tips & Troubleshooting

Best practices learned from real-hardware testing to maximize dump reliability.

### Recommended Workflow (Dumping the Full 1MB BIOS)

1. **[Pre-Flight Check] Test with a small range (2–4 blocks) first**
   * Before recording an entire part (103 blocks), set `RANGE` to **`CUSTOM RANGE`** on the PC-FX and transmit just `START : 0000` to `END : 0003` (4 blocks, ~10 seconds).
   * Run `python pc_decoder/decode_pcfx.py test.wav` and confirm that **all 4 blocks return `[OK]`**. This quickly verifies your input volume, stereo channel separation, and whether your setup handles `2X` or `4X` speed cleanly.
2. **Main Capture: Record parts sequentially using `STEREO` + `2X (1200bps)`**
   * Once the test succeeds, switch `RANGE` back to `PART 00` – `09` and capture each part *(at `2X` Stereo, each part takes ~3.5 minutes)*.
3. **Use `-rt` (Deep Retry) if a few blocks fail (`[NG]`)**
   * Run `python pc_decoder/decode_pcfx.py -rt recording.wav` to apply differential filtering and up to 2-bit error correction without re-recording.
4. **Retransmit any remaining missing blocks individually**
   * If specific blocks are still listed under `Missing: [...]`, use `CUSTOM RANGE` with **`MONO(SAME L+R)`** *(and `1X` speed if needed)* to re-capture only those exact block numbers.

### Common Issues & Advanced Tips

* **Dumping the entire 1MB BIOS in a single continuous pass**
  * While the BIOS is split into `PART 00` – `09` by default for convenience, you can dump all 1,024 blocks in one uninterrupted recording by setting `RANGE` to **`CUSTOM RANGE`** with **`START : 0000`** and **`END : 1023`** *(takes ~35 minutes at `2X` Stereo speed)*.
* **Many blocks fail (`[NG]`) or lose sync mid-transfer**
  * **Cable quality / crosstalk**: Poorly shielded cables can cause L/R channel bleed or signal degradation. Try a better-shielded stereo cable, or switch `OUTPUT` to `MONO(SAME L+R)`.
  * **PC audio dropouts**: Heavy background tasks during recording can drop samples. Close unnecessary apps while capturing.
* **Clipped waveforms (flat tops/bottoms)**
  * Disable any microphone boost and lower your line-in gain so peak levels stay around **60%–80%**.
* **Errors in `4X (2400bps)` mode**
  * Because `4X` uses higher carrier frequencies (~9.6 kHz), recording at **`96,000 Hz`** doubles time-axis resolution and improves stability.

---

## Disclaimer & License

* This software is intended strictly for **personal backup, preservation, and research purposes using hardware you legally own**. Do **not** upload, share, or distribute dumped BIOS ROMs or commercial game save files online.

### Project License
This software (`main.c` and `decode_pcfx.py`) is released and provided under the **[MIT License](LICENSE)**. For details, please refer to the [Open Source Initiative MIT License page](https://opensource.org "MIT License Open Source Initiative").

* Copyright notice example: `Copyright (c) 2026 <Nyaf-Nyaf>` *(replace with your name or handle upon publication)*
* Permission is granted to freely use, copy, modify, merge, publish, distribute, sublicense, and/or sell copies of the Software, provided that the copyright and permission notices are retained. The software is provided "as is", without warranty of any kind, and the author assumes no liability for any damages arising from its use.
* The pre-built CD-ROM binary links against `libpcfx` (derived from `liberis`), which is licensed under the MIT License. See [THIRD_PARTY_LICENSES.txt](THIRD_PARTY_LICENSES.txt) for details.
