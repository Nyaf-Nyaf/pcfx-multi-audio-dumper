# PC-FX Multi Audio Dumper

[日本語版 README](README.md)

> ⚠️ **IMPORTANT: VOLUME WARNING**  
> This program outputs maximum-amplitude square waves (loud modem-like high-pitched beep tones) for data transmission. **The audio output from the PC-FX will be very loud. Please lower the volume on your TV, monitor, PC speakers, or headphones before running this software.**

---

## 1. Overview & Key Features

**PC-FX Multi Audio Dumper** is a homebrew utility suite for dumping **System BIOS (1MB)**, **Internal Backup RAM (32KB)**, and **External Backup Memory Pack FX-BMP (128KB)** from a real NEC PC-FX console to a PC via its stereo RCA audio output.

### Key Features
* **Stereo / Mono Output Toggle**: Choose between `STEREO (L/R 2CH)`—which assigns two separate blocks to PSG Ch0 (Left) and Ch1 (Right) simultaneously for 2x throughput—and `MONO (SAME L+R)`, which outputs the exact same signal in-phase on both channels.
* **3-Step Transfer Speed Selection**: Switch between `1X (600bps)`, `2X (1200bps)`, and `4X (2400bps)` *(for practical dumping, **`2X` Stereo mode is strongly recommended**)*.
* **Intuitive Cursor UI & Custom Block Range**: Navigate options with `UP/DOWN` and adjust values with `LEFT/RIGHT`. If specific blocks are missing, use `CUSTOM RANGE` to specify exact start and end block numbers and retransmit only the missing blocks.
* **Streaming Demodulation, Auto-Caching & SHA-1 Verification**: Designed with low memory usage so even large continuous stereo recordings (such as a full 35-minute 1MB BIOS capture) decode smoothly. Once all 10 BIOS parts are complete, they are automatically merged into `pcfx_bios.rom` and verified against known SHA-1 hashes (`PC-FX BIOS v1.00` / `v1.01`).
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
  * **Recommended Recording Format**: **Stereo (2ch) / 48,000 Hz / 16-bit WAV** *(or **96,000 Hz** when testing `4X` mode)*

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
   * `SPEED`: `1X(600bps)` / `2X(1200bps)` (**Recommended**) / `4X(2400bps)` *(Experimental / Test only)*
3. Start **Stereo recording** in your PC recording software and wait 1–2 seconds of silence.
4. Press **`I` or `RUN`** on the PC-FX to start transmission (a brief warm-up signal plays first, followed by the data blocks).
5. Once the screen displays `STATUS : COMPLETE!`, wait 1–2 seconds, stop recording, and save the audio as a **WAV** file.
   * *Note: **There are no specific naming rules for the saved WAV files.** During decoding, the script automatically identifies the target type and block ID from each packet header and places the data in the proper position.*

> **Recording Level Tip**: Adjust your PC's input gain so peak levels stay around **60%–80%**. Avoid clipping (peaks hitting 100%), as flat-topped waveforms cause zero-crossing errors.

---

## 3. Decoding on the PC (WAV → Binary)

Requires **Python 3.8 or higher** (uses only standard libraries; no external packages required).

### Recommended Decode Command (With Deep Retry `-rt`)
Using **`2X` Stereo recordings together with the `-rt` option is the most recommended method**. In addition to standard demodulation, `-rt` automatically applies multi-threshold retries, differential filtering, wave-period analysis, and up to 2-bit error correction for maximum recovery accuracy.

```bash
python pc_decoder/decode_pcfx.py -rt recording_part00.wav
```

Processing multiple WAV files at once:
```bash
python pc_decoder/decode_pcfx.py -rt part00.wav part01.wav part02.wav
```

### Fast Mode (Without `-rt`)
If you want to run a quick check without deep retries, omit `-rt`. *(You can re-run the same file with `-rt` afterward; already decoded blocks will be `[SKIP]`ped via cache, and only failed blocks will be retried.)*

```bash
python pc_decoder/decode_pcfx.py recording_part00.wav
```

### Output Files (in `output_dumps/` inside your working directory)
* **SYSTEM BIOS (1MB)**:
  * Individual parts: `part_00.bin` – `part_09.bin` (103 blocks per part; 97 blocks for `part_09.bin`)
  * Once all 10 parts are complete, they are automatically merged into **`pcfx_bios.rom`** (1,048,576 bytes).
  * Automatically computes the SHA-1 hash and verifies whether it matches `PC-FX BIOS v1.00` or `v1.01`.
* **INT SRAM (32KB)**: `internal_sram.bin` (32,768 bytes)
* **EXT BMP (128KB)**: `external_bmp.bin` (131,072 bytes)

### Resetting the Cache
* When dumping a different console or new save data, delete **`output_dumps/block_cache.pkl`** (or the entire `output_dumps` folder) beforehand to avoid mixing data from different dumps.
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
make
```

Upon successful compilation, a bootable **`pcfx_dumper.cue`** and **`pcfx_dumper.bin`** (along with track data files) will be generated.

### Burning to CD-R
1. Insert a blank CD-R into your PC drive and open your burning software (e.g., ImgBurn).
2. Select **"Write image file to disc"** and load the generated **`pcfx_dumper.cue`** file.
3. Set the write speed to the **lowest speed supported by your drive** (e.g., **8x – 16x**) for reliable reading on real PC-FX hardware.
---

## 5. Practical Tips & Troubleshooting

Best practices learned from real-hardware testing to maximize dump reliability.

### Recommended Workflow (Dumping the Full 1MB System Data)

1. **[Pre-Flight Check] Test with a small range (2–4 blocks) first**
   * Before recording an entire part (103 blocks), set `RANGE` to **`CUSTOM RANGE`** on the PC-FX and transmit just `START : 0000` to `END : 0003` (4 blocks, ~10 seconds).
   * Run `python pc_decoder/decode_pcfx.py -rt test.wav` and confirm that **all 4 blocks return `[OK]`** (or recover cleanly). This quickly verifies your input volume, stereo channel separation, and settings.
2. **Main Capture: Use `STEREO` + `2X (1200bps)` with the `-rt` option**
   * Once the test succeeds, switch `RANGE` back to `PART 00` – `09` and capture each part sequentially.
   * Decoding **`2X` Stereo recordings with `-rt` (`python pc_decoder/decode_pcfx.py -rt recording.wav`) is the most recommended method**, offering high speed and excellent accuracy (~3.5 minutes per part).
3. **Pinpoint Recovery When a Few Blocks Are Missing**
   * If the log reports a few missing blocks like this, you do not need to re-record the entire part:
     ```text
     ==> Part 00 incomplete (101/103)
         Missing: [25, 27]
     ```
   * **Recovery Steps**:
     1. Set `RANGE` to **`CUSTOM RANGE`** on the PC-FX.
     2. Set `START` to the first missing block number (e.g., `0025`) and `END` to the last missing block number (e.g., `0027`). *(For a single missing block, set `START` and `END` to the same number.)*
     3. Optionally switch `OUTPUT` to **`MONO(SAME L+R)`** *(or `SPEED` to `1X`)* to eliminate crosstalk and noise completely.
     4. Record just that short range (~10 seconds) and run `python pc_decoder/decode_pcfx.py -rt patch.wav`.
     5. Previously decoded blocks are automatically `[SKIP]`ped via `output_dumps/block_cache.pkl`, and **only the missing blocks are filled in** to complete the file.

### Common Issues & Advanced Tips

* **About `4X (2400bps)` Mode (Experimental / Test Only)**
  * Because `4X` mode uses higher carrier frequencies, it is more sensitive to cable quality, sound card noise, and bandwidth limits, resulting in more `[NG]` errors.
  * Therefore, **`4X` is provided for testing and experimental use**. If you test `4X`, record at **`96,000 Hz`** with `-rt` enabled, and recover any remaining missing blocks using the Pinpoint Recovery steps above. For reliable everyday dumping, use **`2X` Stereo**.
* **Dumping all 1,024 blocks in a single continuous pass**
  * While split into `PART 00` – `09` by default, you can dump all 1,024 blocks in one uninterrupted recording by setting `RANGE` to **`CUSTOM RANGE`** with **`START : 0000`** and **`END : 1023`** *(takes ~35 minutes at `2X` Stereo speed)*.
* **Many blocks fail (`[NG]`) or lose sync mid-transfer**
  * **Cable quality / crosstalk**: Poorly shielded cables can cause L/R channel bleed. Try a better-shielded stereo cable, or switch `OUTPUT` to `MONO(SAME L+R)`.
  * **PC audio dropouts**: Heavy background tasks during recording can drop samples. Close unnecessary apps while capturing.
* **Clipped waveforms (flat tops/bottoms)**
  * Disable any microphone boost and lower your line-in gain so peak levels stay around **60%–80%**.
---

## Disclaimer & License

* This software is intended strictly for **personal backup, preservation, and research purposes using hardware you legally own**. Do **not** upload, share, or distribute dumped system data or commercial game save files online.

### Project License
This software (`main.c` and `decode_pcfx.py`) is released and provided under the **[MIT License](LICENSE)**. For details, please refer to the [Open Source Initiative MIT License page](https://opensource.org).

* Copyright notice example: `Copyright (c) 2026 Nyaf0039`
* Permission is granted to freely use, copy, modify, merge, publish, distribute, sublicense, and/or sell copies of the Software, provided that the copyright and permission notices are retained. The software is provided "as is", without warranty of any kind, and the author assumes no liability for any damages arising from its use.
* The pre-built CD-ROM binary links against `libpcfx` (derived from `liberis`), which is licensed under the MIT License. See [THIRD_PARTY_LICENSES.txt](THIRD_PARTY_LICENSES.txt) for details.
