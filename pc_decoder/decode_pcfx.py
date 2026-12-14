import hashlib
import os
import pickle
import struct
import sys
import wave
from bisect import bisect_left

# PC-FX Multi Audio Dumper V2.1 用のwavからbinデータへ変換するツール
# 2026/12/14 by にゃふ屋（にゃふ）：Nyaf-Ya (Nyaf)

BLOCK_SIZE = 1024
PACKET_BYTES = 4 + BLOCK_SIZE + 2

BIOS_BLOCKS = 1024
BIOS_BLK_PART = 103
BIOS_PARTS = (BIOS_BLOCKS + BIOS_BLK_PART - 1) // BIOS_BLK_PART

INT_SRAM_BLOCKS = 32
EXT_BMP_BLOCKS = 128

MAGIC_BIOS = (0x46, 0x58)      # FX
MAGIC_INT_SRAM = (0x42, 0x49)  # BI
MAGIC_EXT_BMP = (0x42, 0x45)   # BE

FRAME_F = [0, 0, 1, 1, 0, 0, 0, 1, 0, 1]
FRAME_B = [0, 0, 1, 0, 0, 0, 0, 1, 0, 1]

VALID_MAGICS = {
    MAGIC_BIOS: ("BIOS", BIOS_BLOCKS),
    MAGIC_INT_SRAM: ("INT_SRAM", INT_SRAM_BLOCKS),
    MAGIC_EXT_BMP: ("EXT_BMP", EXT_BMP_BLOCKS),
}

CACHE_PATH = os.path.join("output_dumps", "block_cache.pkl")

KNOWN_BIOS_SHA1 = {
    "1a77fd83e337f906aecab27a1604db064cf10074": "PC-FX BIOS v1.00",
    "8b662f7548078be52a871565e19511ccca28c5c8": "PC-FX BIOS v1.01",
}


def calc_crc16(data: bytes) -> int:
    crc = 0xFFFF
    for byte in data:
        crc ^= (byte << 8)
        for _ in range(8):
            if crc & 0x8000:
                crc = ((crc << 1) ^ 0x1021) & 0xFFFF
            else:
                crc = (crc << 1) & 0xFFFF
    return crc


def load_wav_channels(filepath: str):
    """モノラル・ステレオ両対応：アクティブなチャンネルごとの(名前, サンプル配列)リストを返す"""
    with wave.open(filepath, "rb") as wf:
        n_channels = wf.getnchannels()
        sampwidth = wf.getsampwidth()
        framerate = wf.getframerate()
        n_frames = wf.getnframes()
        raw_data = wf.readframes(n_frames)

    if sampwidth == 2:
        fmt = f"<{n_frames * n_channels}h"
        samples = struct.unpack(fmt, raw_data)
    elif sampwidth == 1:
        samples = [(b - 128) * 256 for b in raw_data]
    else:
        raise ValueError(f"Unsupported bit depth: {sampwidth * 8}bit")

    channels = []
    for ch in range(n_channels):
        ch_samples = samples[ch::n_channels]
        step = max(1, len(ch_samples) // 10000)
        energy = sum(abs(x) for x in ch_samples[::step])
        if energy > 0:
            label = f"CH{ch} ({'L' if ch == 0 else 'R'})" if n_channels > 1 else "MONO"
            channels.append((label, ch_samples))

    return channels, framerate


def extract_crossings(samples, threshold=80, min_gap=2.2):
    """DCオフセット除去 ＋ サブサンプル線形補間付きのゼロクロス検出"""
    if not samples:
        return []

    step = max(1, len(samples) // 5000)
    dc_offset = sum(samples[::step]) / len(samples[::step])

    crossings = []
    state = 0
    last_pos = -100.0
    prev_v = samples[0] - dc_offset

    for i in range(1, len(samples)):
        val = samples[i] - dc_offset
        if state <= 0 and val > threshold:
            denom = val - prev_v
            exact_pos = (i - 1) + (-prev_v / denom) if denom != 0 else float(i)
            if exact_pos - last_pos > min_gap:
                crossings.append(exact_pos)
                last_pos = exact_pos
            state = 1
        elif state >= 0 and val < -threshold:
            denom = prev_v - val
            exact_pos = (i - 1) + (prev_v / denom) if denom != 0 else float(i)
            if exact_pos - last_pos > min_gap:
                crossings.append(exact_pos)
                last_pos = exact_pos
            state = -1
        prev_v = val

    return crossings


def decode_chunk_pll(cross_positions, known_spb=None):
    n_cross = len(cross_positions)
    if n_cross < 12000:
        return "WARMUP", known_spb

    first_pos = cross_positions[0]
    last_pos = cross_positions[-1]
    total_span = last_pos - first_pos

    spb_candidates = []
    if known_spb is not None:
        for step in range(-15, 16):
            spb_candidates.append(known_spb + step * 0.001)

    adj_list = [0]
    for d in range(1, 60):
        adj_list.extend([-d, d])
    for adj in adj_list:
        spb_candidates.append(total_span / (10900.0 + adj))

    for spb in spb_candidates:
        for phase_step in range(16):
            start_pos = first_pos - (spb * 0.5) + (spb * phase_step / 16.0)
            num_bits = int((last_pos - start_pos) / spb) + 2

            counts = []
            c_idx = 0
            while c_idx < n_cross and cross_positions[c_idx] < start_pos:
                c_idx += 1

            win_end = start_pos
            for _ in range(num_bits):
                win_end += spb
                cnt = 0
                while c_idx < n_cross and cross_positions[c_idx] < win_end:
                    cnt += 1
                    c_idx += 1
                counts.append(cnt)

            for edge_thresh in (9, 8, 7, 6, 5):
                bits = [1 if c >= edge_thresh else 0 for c in counts]
                decoded = decode_uart_packet(bits)
                if decoded is not None:
                    return decoded, spb

    return None, known_spb


def read_uart_byte(bits, idx):
    if idx + 10 > len(bits):
        return None
    if bits[idx] != 0 or bits[idx + 9] != 1:
        return None
    val = 0
    for b in range(8):
        if bits[idx + 1 + b]:
            val |= (1 << b)
    return val


def decode_uart_packet(bits):
    n = len(bits)
    limit = n - (PACKET_BYTES * 10) + 1
    if limit <= 0:
        return None

    for start_offset in range(limit):
        if bits[start_offset] != 0 or bits[start_offset + 1] != 0:
            continue

        first_frame = bits[start_offset : start_offset + 10]
        if first_frame == FRAME_F:
            b0 = 0x46
        elif first_frame == FRAME_B:
            b0 = 0x42
        else:
            continue

        b1 = read_uart_byte(bits, start_offset + 10)
        magic_info = VALID_MAGICS.get((b0, b1))
        if magic_info is None:
            continue

        dtype, max_blocks = magic_info

        packet = bytearray([b0, b1])
        pos = start_offset + 20
        ok = True
        for _ in range(PACKET_BYTES - 2):
            val = read_uart_byte(bits, pos)
            if val is None:
                ok = False
                break
            packet.append(val)
            pos += 10

        if not ok:
            continue

        expected_crc = (packet[-2] << 8) | packet[-1]
        actual_crc = calc_crc16(packet[:-2])
        if expected_crc == actual_crc:
            block_id = (packet[2] << 8) | packet[3]
            payload = bytes(packet[4:-2])
            if 0 <= block_id < max_blocks:
                return dtype, block_id, payload

    return None


def try_fix_2bit_crc(packet: bytearray, uncertain_bits: list) -> bool:
    """CRC不一致時、エッジ数が境界ギリギリだったビットを1〜2個反転してCRC再検証"""
    expected_crc = (packet[-2] << 8) | packet[-1]
    valid_bits = [(b_idx, bit_i) for b_idx, bit_i in uncertain_bits if b_idx < PACKET_BYTES - 2]

    for byte_idx, bit_idx in valid_bits:
        packet[byte_idx] ^= (1 << bit_idx)
        if calc_crc16(packet[:-2]) == expected_crc:
            return True
        packet[byte_idx] ^= (1 << bit_idx)

    n = len(valid_bits)
    if 2 <= n <= 40:
        for i in range(n):
            b1, bit1 = valid_bits[i]
            packet[b1] ^= (1 << bit1)
            for j in range(i + 1, n):
                b2, bit2 = valid_bits[j]
                packet[b2] ^= (1 << bit2)
                if calc_crc16(packet[:-2]) == expected_crc:
                    return True
                packet[b2] ^= (1 << bit2)
            packet[b1] ^= (1 << bit1)

    return False


def read_byte_at_time_ext(t0, alt_cross, n_c, spb, start_idx=0, check_fb=False, mode="period", min_cnt=7):
    val = 0
    uncertain_bits = []
    cur_idx = bisect_left(alt_cross, t0, lo=start_idx)
    period_thresh = spb / 6.0

    for bit_i in range(10):
        w_e = t0 + (bit_i + 1) * spb
        r_idx = bisect_left(alt_cross, w_e, lo=cur_idx)
        cnt = r_idx - cur_idx

        if mode == "period" and cnt >= 2:
            avg_half_period = (alt_cross[r_idx - 1] - alt_cross[cur_idx]) / (cnt - 1)
            b = 1 if avg_half_period <= period_thresh else 0
            is_border = abs(avg_half_period - period_thresh) < (period_thresh * 0.12)
        else:
            b = 1 if cnt >= min_cnt else 0
            is_border = cnt in (min_cnt - 1, min_cnt)

        cur_idx = r_idx

        if bit_i == 0 and b != 0:
            return None, t0, cur_idx, uncertain_bits
        if bit_i == 9 and b != 1:
            return None, t0, cur_idx, uncertain_bits
        if 1 <= bit_i <= 8:
            if check_fb:
                if bit_i in (1, 4, 5, 6, 8) and b != 0:
                    return None, t0, cur_idx, uncertain_bits
                if bit_i in (2, 7) and b != 1:
                    return None, t0, cur_idx, uncertain_bits
            if is_border:
                uncertain_bits.append(bit_i - 1)
            if b == 1:
                val |= (1 << (bit_i - 1))

    ideal_next_t = t0 + 10.0 * spb
    sync_idx = bisect_left(alt_cross, ideal_next_t - spb * 0.25, lo=max(0, cur_idx - 10))
    if sync_idx < n_c and alt_cross[sync_idx] <= ideal_next_t + spb * 0.25:
        next_t = ideal_next_t + (alt_cross[sync_idx] - ideal_next_t) * 0.3
    else:
        next_t = ideal_next_t

    return val, next_t, sync_idx, uncertain_bits
def decode_wav_blocks(samples, framerate, results, enable_retry=False):
    print("Analyzing zero-crossings...")
    crossings = extract_crossings(samples)
    if len(crossings) < 1000:
        print("Error: No valid audio signal found.")
        return

    silence_thresh = framerate * 0.015
    chunks = []
    current_chunk = [crossings[0]]

    for i in range(1, len(crossings)):
        if crossings[i] - crossings[i - 1] > silence_thresh:
            if len(current_chunk) > 500:
                chunks.append(current_chunk)
            current_chunk = [crossings[i]]
        else:
            current_chunk.append(crossings[i])
    if len(current_chunk) > 500:
        chunks.append(current_chunk)

    print(f"Detected audio chunks: {len(chunks)}")
    known_spb = None
    ng_chunks = []
    last_dtype = None
    last_block_id = None
    id_step = None

    for chunk_idx, cross_list in enumerate(chunks):
        if last_dtype is not None and last_block_id is not None and id_step is not None:
            expected_next_id = last_block_id + id_step
            if expected_next_id in results[last_dtype]:
                print(f"  [SKIP] [{last_dtype}] Block {expected_next_id:04d} (Already cached)")
                last_block_id = expected_next_id
                continue

        decoded, known_spb = decode_chunk_pll(cross_list, known_spb)
        if decoded == "WARMUP":
            print(f"  [INFO] Chunk #{chunk_idx}: Warm-up signal skipped")
        elif decoded is not None:
            dtype, block_id, payload = decoded
            results[dtype][block_id] = payload
            if last_dtype == dtype and last_block_id is not None:
                diff = block_id - last_block_id
                if diff in (1, 2):
                    id_step = diff
            last_dtype = dtype
            last_block_id = block_id
            print(f"  [OK] [{dtype}] Block {block_id:04d}")
        else:
            ng_chunks.append((chunk_idx, cross_list[0], cross_list[-1]))
            if last_block_id is not None and id_step is not None:
                last_block_id += id_step

    if not enable_retry:
        for chunk_idx, start_smp, end_smp in ng_chunks:
            print(f"  [NG] Chunk #{chunk_idx} (len={int(end_smp - start_smp)} samples) [Skipped retry: use -rt to retry]")
        return

    for chunk_idx, start_smp, end_smp in ng_chunks:
        print(f"  [Retry] Chunk #{chunk_idx} (len={int(end_smp - start_smp)} samples)")
        rescued = False
        margin = int(framerate * 0.15)
        s_idx = max(0, int(start_smp) - margin)
        e_idx = min(len(samples), int(end_smp) + margin)
        raw_sub = samples[s_idx:e_idx]

        diff1_sub = [raw_sub[i] - raw_sub[i - 1] for i in range(1, len(raw_sub))]
        diff2_sub = [raw_sub[i] - raw_sub[i - 2] for i in range(2, len(raw_sub))]
        wave_variants = [("raw", raw_sub), ("diff1", diff1_sub), ("diff2", diff2_sub)]

        base_spbs = []
        if known_spb is not None:
            base_spbs.append(known_spb)
        base_spbs.append((end_smp - start_smp) / 10900.0)

        magic_found_count = 0

        for w_name, sub_samples in wave_variants:
            if w_name == "raw":
                thresh_list = (40, 80, 150, 300, 20, 500, 1000)
            elif w_name == "diff1":
                thresh_list = (20, 40, 80, 10, 150)
            else:
                thresh_list = (40, 80, 150, 20, 300)

            for alt_thresh in thresh_list:
                alt_cross = extract_crossings(sub_samples, threshold=alt_thresh)
                n_c = len(alt_cross)
                if n_c < 5000:
                    continue

                for mode in ("period", "count"):
                    min_cnt_list = (7,) if mode == "period" else (7, 6, 5)
                    for min_cnt in min_cnt_list:
                        for b_spb in base_spbs:
                            for spb_adj in (0.0, -0.02, 0.02, -0.04, 0.04, -0.08, 0.08):
                                spb = b_spb + spb_adj

                                max_start_c = max(1, n_c - 5000)
                                for start_c in range(max_start_c):
                                    t_cur = alt_cross[start_c]
                                    b0, t_next, idx_next, _ = read_byte_at_time_ext(
                                        t_cur, alt_cross, n_c, spb, start_idx=start_c, check_fb=True, mode=mode, min_cnt=min_cnt
                                    )
                                    if b0 is None:
                                        continue

                                    b1, t_next, idx_next, _ = read_byte_at_time_ext(
                                        t_next, alt_cross, n_c, spb, start_idx=idx_next, mode=mode, min_cnt=min_cnt
                                    )
                                    if (b0, b1) not in VALID_MAGICS:
                                        continue

                                    magic_found_count += 1
                                    pkt = bytearray([b0, b1])
                                    uncertain = []
                                    ok = True
                                    for byte_pos in range(2, PACKET_BYTES):
                                        bv, t_next, idx_next, u_bits = read_byte_at_time_ext(
                                            t_next, alt_cross, n_c, spb, start_idx=idx_next, mode=mode, min_cnt=min_cnt
                                        )
                                        if bv is None:
                                            ok = False
                                            break
                                        pkt.append(bv)
                                        for b_pos in u_bits:
                                            uncertain.append((byte_pos, b_pos))

                                    if ok:
                                        exp_crc = (pkt[-2] << 8) | pkt[-1]
                                        crc_ok = (exp_crc == calc_crc16(pkt[:-2]))
                                        if not crc_ok and 0 < len(uncertain) <= 80:
                                            crc_ok = try_fix_2bit_crc(pkt, uncertain)
                                            if crc_ok:
                                                print("    -> Bit error corrected!")

                                        if crc_ok:
                                            block_id = (pkt[2] << 8) | pkt[3]
                                            dtype, max_blocks = VALID_MAGICS[(b0, b1)]
                                            if 0 <= block_id < max_blocks:
                                                results[dtype][block_id] = bytes(pkt[4:-2])
                                                print(f"  [OK-SYNC] [{dtype}] Block {block_id:04d} (wave={w_name}, thresh={alt_thresh}, mode={mode}, min_cnt={min_cnt})")
                                                rescued = True
                                                break
                                if rescued:
                                    break
                            if rescued:
                                break
                        if rescued:
                            break
                    if rescued:
                        break
                if rescued:
                    break
            if rescued:
                break

        if not rescued:
            print(f"  [NG] Chunk #{chunk_idx} (magic_hits={magic_found_count})")
def load_block_cache(cache_path=CACHE_PATH):
    if os.path.exists(cache_path):
        try:
            with open(cache_path, "rb") as f:
                cached = pickle.load(f)
            total = sum(len(v) for v in cached.values())
            print(f"[Cache] Loaded {total} previously decoded blocks from {cache_path}")
            return cached
        except Exception as e:
            print(f"[Cache] Failed to load cache: {e}")
    return {"BIOS": {}, "INT_SRAM": {}, "EXT_BMP": {}}


def save_block_cache(results, cache_path=CACHE_PATH):
    os.makedirs(os.path.dirname(cache_path), exist_ok=True)
    with open(cache_path, "wb") as f:
        pickle.dump(results, f)
    total = sum(len(v) for v in results.values())
    print(f"[Cache] Saved {total} blocks to {cache_path}")


def save_all_results(results, out_dir="output_dumps"):
    os.makedirs(out_dir, exist_ok=True)

    bios_blocks = results["BIOS"]
    if bios_blocks:
        print("\n[SYSTEM BIOS]")
        for part_id in range(BIOS_PARTS):
            start_b = part_id * BIOS_BLK_PART
            end_b = min(start_b + BIOS_BLK_PART - 1, BIOS_BLOCKS - 1)
            expected_count = end_b - start_b + 1

            present = [b for b in range(start_b, end_b + 1) if b in bios_blocks]
            if not present:
                continue

            if len(present) == expected_count:
                out_path = os.path.join(out_dir, f"part_{part_id:02d}.bin")
                with open(out_path, "wb") as f:
                    for b in range(start_b, end_b + 1):
                        f.write(bios_blocks[b])
                print(f"  ==> Saved: {out_path} ({expected_count * BLOCK_SIZE} bytes)")
            else:
                missing = [b for b in range(start_b, end_b + 1) if b not in bios_blocks]
                print(f"  ==> Part {part_id:02d} incomplete ({len(present)}/{expected_count})")
                print(f"      Missing: {missing[:10]}")

        part_files = [os.path.join(out_dir, f"part_{p:02d}.bin") for p in range(BIOS_PARTS)]
        if all(os.path.exists(pf) for pf in part_files):
            merged_path = os.path.join(out_dir, "pcfx_bios.rom")
            sha1 = hashlib.sha1()

            with open(merged_path, "wb") as out_f:
                for pf in part_files:
                    with open(pf, "rb") as in_f:
                        data = in_f.read()
                        out_f.write(data)
                        sha1.update(data)

            total_size = os.path.getsize(merged_path)
            actual_sha1 = sha1.hexdigest().lower()

            print(f"  ==> [COMPLETE!] Merged BIOS saved: {merged_path} ({total_size} bytes)")
            print(f"      Actual SHA-1 : {actual_sha1}")

            matched_version = KNOWN_BIOS_SHA1.get(actual_sha1)
            if matched_version:
                print(f"      [VERIFIED OK] Matched: {matched_version} (Perfect dump!)")
            else:
                print("      [WARNING] Unknown SHA-1 hash! (Check for corrupted blocks or another revision)")

    int_blocks = results["INT_SRAM"]
    if int_blocks:
        print("\n[INT SRAM (32KB)]")
        if len(int_blocks) == INT_SRAM_BLOCKS:
            out_path = os.path.join(out_dir, "internal_sram.bin")
            with open(out_path, "wb") as f:
                for b in range(INT_SRAM_BLOCKS):
                    f.write(int_blocks[b])
            print(f"  ==> Saved: {out_path} ({INT_SRAM_BLOCKS * BLOCK_SIZE} bytes)")
        else:
            missing = [b for b in range(INT_SRAM_BLOCKS) if b not in int_blocks]
            print(f"  ==> Incomplete ({len(int_blocks)}/{INT_SRAM_BLOCKS}): {missing}")

    ext_blocks = results["EXT_BMP"]
    if ext_blocks:
        print("\n[EXT BMP (128KB)]")
        if len(ext_blocks) == EXT_BMP_BLOCKS:
            out_path = os.path.join(out_dir, "external_bmp.bin")
            with open(out_path, "wb") as f:
                for b in range(EXT_BMP_BLOCKS):
                    f.write(ext_blocks[b])
            print(f"  ==> Saved: {out_path} ({EXT_BMP_BLOCKS * BLOCK_SIZE} bytes)")
        else:
            missing = [b for b in range(EXT_BMP_BLOCKS) if b not in ext_blocks]
            print(f"  ==> Incomplete ({len(ext_blocks)}/{EXT_BMP_BLOCKS}): {missing[:15]}")


def main():
    enable_retry = False
    wav_files = []

    for arg in sys.argv[1:]:
        if arg == "-rt":
            enable_retry = True
        else:
            wav_files.append(arg)

    if not wav_files:
        print("Usage: python decode_pcfx.py [-rt] <wav_file1> [wav_file2 ...]")
        sys.exit(1)

    if enable_retry:
        print("[Option] Deep retry mode (-rt) ENABLED")

    results = load_block_cache()

    for wav_path in wav_files:
        print(f"\n--- Loading: {wav_path} ---")
        channels, framerate = load_wav_channels(wav_path)
        print(f"Sample rate: {framerate} Hz, Active channels: {len(channels)}")

        for ch_name, ch_samples in channels:
            print(f"\n>>> Decoding {ch_name} (Samples: {len(ch_samples)}) <<<")
            decode_wav_blocks(ch_samples, framerate, results, enable_retry=enable_retry)
            save_block_cache(results)

    save_all_results(results)


if __name__ == "__main__":
    main()
