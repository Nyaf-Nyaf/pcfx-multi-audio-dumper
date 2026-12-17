import hashlib
import os
import pickle
# import struct
import sys
import wave
from bisect import bisect_left
import array  
import gc  # 20261216 巨大なwavファイルを分割して処理するため
import time

# PC-FX Multi Audio Dumper V2.2 用のwavからbinデータへ変換するツール
# 2026/12/17 ウォームアップのスキップ処理を修正、2x,4xでウォームアップ時間が長くなった処理に対応
# 2026/12/16 ストリーミング処理（約20秒ごとのチャンク分割＋即時メモリ解放）、動作時間表示、リトライ動作表示
#           コミットメッセージ例：Add streaming WAV decoding and processing time display
# 2026/12/15 arrayを使用してメモリ節約、4xの変換精度向上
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


#def extract_crossings(samples, threshold=80, min_gap=2.2):
# 1) extract_crossings のデフォルト min_gap を 2.2 -> 1.3 に緩和 20261215 4x
def extract_crossings(samples, threshold=80, min_gap=1.3):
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
    if n_cross < 42000:
        return "WARMUP", known_spb

    first_pos = cross_positions[0]
    last_pos = cross_positions[-1]
    total_span = last_pos - first_pos

    # 1) known_spb がある場合はその周辺を最優先で探索（ほとんどここで即決する）
    spb_candidates = []
    if known_spb is not None:
        for step in (0, -1, 1, -2, 2, -3, 3, -5, 5, -8, 8, -12, 12):
            spb_candidates.append(known_spb + step * 0.001)

    # 2) 初回チャンク、または known_spb で見つからなかった場合のみ全体長から探索
    # 20261216 ステップ１じゃなくて0.5にすることで初期の時間軸ズレの対策
    adj_list = [0.0]
    for d in range(1, 70):
        val = d * 0.5
        adj_list.extend([-val, val])
    for adj in adj_list:
        spb_candidates.append(total_span / (10900.0 + adj))

    # チャンクの総クロス数から適切なエッジ数しきい値を1つだけ自動決定
    if n_cross >= 62000:
        fast_edge_thresh = 9
    elif n_cross >= 46000:
        fast_edge_thresh = 7
    else:
        fast_edge_thresh = 5

    for spb in spb_candidates:
        period_thresh = spb / 6.0

        for phase_step in range(16):
            start_pos = first_pos - (spb * 0.5) + (spb * phase_step / 16.0)
            num_bits = int((last_pos - start_pos) / spb) + 2

            counts = []
            bits_period = []
            border_indices = []
            c_idx = 0
            while c_idx < n_cross and cross_positions[c_idx] < start_pos:
                c_idx += 1

            win_end = start_pos
            for idx_b in range(num_bits):
                win_end += spb
                first_c = c_idx
                while c_idx < n_cross and cross_positions[c_idx] < win_end:
                    c_idx += 1
                cnt = c_idx - first_c
                counts.append(cnt)

                if cnt >= 2:
                    p_val = (cross_positions[c_idx - 1] - cross_positions[first_c]) / (cnt - 1)
                else:
                    p_val = spb

                bits_period.append(1 if p_val <= period_thresh else 0)
                if abs(p_val - period_thresh) < (period_thresh * 0.12):
                    border_indices.append(idx_b)

            # 1) 高精度な「平均周期判定 ＋ 1bit訂正」で試行
            decoded = decode_uart_packet(bits_period, border_indices)
            if decoded is not None:
                return decoded, spb

            # 2) 自動決定した最適な1しきい値で「エッジ回数判定」を試行
            bits_cnt = [1 if c >= fast_edge_thresh else 0 for c in counts]
            decoded = decode_uart_packet(bits_cnt)
            if decoded is not None:
                return decoded, spb

    return None, known_spb


def decode_uart_packet(bits, border_indices=None):
    n = len(bits)
    max_limit = n - (PACKET_BYTES * 10) + 1
    if max_limit <= 0:
        return None

    # ヘッダ("FX"等)は必ずプリアンブル直後(先頭1500ビット以内)にあるため探索上限を制限して高速化
    limit = min(max_limit, 1500)
    border_set = set(border_indices) if border_indices else None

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
        uncertain_bits = []
        pos = start_offset + 20
        ok = True
        for byte_pos in range(2, PACKET_BYTES):
            val = read_uart_byte(bits, pos)
            if val is None:
                ok = False
                break
            packet.append(val)
            if border_set is not None and byte_pos < PACKET_BYTES - 2:
                for b_i in range(8):
                    if (pos + 1 + b_i) in border_set:
                        uncertain_bits.append((byte_pos, b_i))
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

        # CRC不一致でも、境界ギリギリのビットが20個以内なら高速1bit反転で即救出
        if 0 < len(uncertain_bits) <= 20:
            for byte_idx, bit_idx in uncertain_bits:
                packet[byte_idx] ^= (1 << bit_idx)
                if calc_crc16(packet[:-2]) == expected_crc:
                    block_id = (packet[2] << 8) | packet[3]
                    payload = bytes(packet[4:-2])
                    if 0 <= block_id < max_blocks:
                        return dtype, block_id, payload
                packet[byte_idx] ^= (1 << bit_idx)

    return None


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

def decode_single_chunk(cross_list, chunk_idx, ch_samples_slice, slice_offset, framerate, results, known_spb, enable_retry, auto_min_gap):
    """1チャンク（1ブロック分のゼロクロス列）を即座にデコードし、(known_spb, dtype, block_id) を返す"""
    decoded, new_spb = decode_chunk_pll(cross_list, known_spb)
    if new_spb is not None:
        known_spb = new_spb

    if decoded == "WARMUP":
        print(f"  [INFO] Chunk #{chunk_idx}: Warm-up signal skipped")
        return known_spb, "WARMUP", None
    elif decoded is not None:
        dtype, block_id, payload = decoded
        results[dtype][block_id] = payload
        print(f"  [OK] [{dtype}] Block {block_id:04d}")
        return known_spb, dtype, block_id

    # 通常PLLで失敗した場合、このチャンク部分だけ(約0.4秒)で高速ソフトPLLを試行
    start_smp = cross_list[0] - slice_offset
    end_smp = cross_list[-1] - slice_offset
    margin = int(framerate * 0.15)
    s_idx = max(0, int(start_smp) - margin)
    e_idx = min(len(ch_samples_slice), int(end_smp) + margin)
    sub_samples = ch_samples_slice[s_idx:e_idx]

    cand_spbs = []
    if known_spb is not None:
        cand_spbs.append(known_spb)
    chunk_spb = (end_smp - start_smp) / 10900.0
    if not cand_spbs or abs(chunk_spb - cand_spbs[0]) > 0.005:
        cand_spbs.append(chunk_spb)

    for fast_th in (40, 25):
        sub_cross = extract_crossings(sub_samples, threshold=fast_th, min_gap=auto_min_gap)
        n_c = len(sub_cross)
        if n_c < 5000:
            continue

        search_hi = max(1, n_c - 5000)
        for spb_val in cand_spbs:
            for start_c in range(search_hi):
                t_cur = sub_cross[start_c]
                b0, t_next, idx_next, _ = read_byte_at_time_ext(
                    t_cur, sub_cross, n_c, spb_val, start_idx=start_c, check_fb=True, mode="period"
                )
                if b0 is None:
                    continue

                b1, t_next, idx_next, _ = read_byte_at_time_ext(
                    t_next, sub_cross, n_c, spb_val, start_idx=idx_next, mode="period"
                )
                if (b0, b1) not in VALID_MAGICS:
                    continue

                pkt = bytearray([b0, b1])
                uncertain = []
                ok = True
                for byte_pos in range(2, PACKET_BYTES):
                    bv, t_next, idx_next, u_bits = read_byte_at_time_ext(
                        t_next, sub_cross, n_c, spb_val, start_idx=idx_next, mode="period"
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
                    if not crc_ok and 0 < len(uncertain) <= 40:
                        crc_ok = try_fix_2bit_crc(pkt, uncertain)

                    if crc_ok:
                        block_id = (pkt[2] << 8) | pkt[3]
                        dtype, max_blocks = VALID_MAGICS[(b0, b1)]
                        if 0 <= block_id < max_blocks:
                            results[dtype][block_id] = bytes(pkt[4:-2])
                            print(f"  [OK-PLL] [{dtype}] Block {block_id:04d} (thresh={fast_th})")
                            return known_spb, dtype, block_id
    if not enable_retry:
        print(f"  [NG] Chunk #{chunk_idx} (len={int(end_smp - start_smp)} samples) [Skipped retry: use -rt to retry]")
        return known_spb, None, None

    # -rt 指定時：フル救出処理（進捗を1行上書きでリアルタイム表示）
    print(f"  [Retry] Chunk #{chunk_idx} (len={int(end_smp - start_smp)} samples)")
    for alt_th in (40, 150):
        print(f"\r    Trying: PLL fallback (thresh={alt_th})...          ", end="", flush=True)
        alt_c = extract_crossings(sub_samples, threshold=alt_th, min_gap=auto_min_gap)
        decoded_alt, new_spb_alt = decode_chunk_pll(alt_c, known_spb)
        if decoded_alt is not None and decoded_alt != "WARMUP":
            print("\r" + " " * 60 + "\r", end="", flush=True)
            dtype, block_id, payload = decoded_alt
            results[dtype][block_id] = payload
            print(f"  [OK-ALT] [{dtype}] Block {block_id:04d} (thresh={alt_th})")
            return (new_spb_alt if new_spb_alt is not None else known_spb), dtype, block_id

    diff1_sub = [sub_samples[i] - sub_samples[i - 1] for i in range(1, len(sub_samples))]
    diff2_sub = [sub_samples[i] - sub_samples[i - 2] for i in range(2, len(sub_samples))]
    wave_variants = [("raw", sub_samples), ("diff1", diff1_sub), ("diff2", diff2_sub)]
    magic_found_count = 0

    for w_name, w_samples in wave_variants:
        thresh_list = (40, 80, 150, 300, 20, 500, 1000) if w_name == "raw" else (20, 40, 80, 10, 150)
        for alt_thresh in thresh_list:
            alt_cross = extract_crossings(w_samples, threshold=alt_thresh, min_gap=1.1)
            n_c = len(alt_cross)
            if n_c < 5000:
                continue

            for mode in ("period", "count"):
                print(
                    f"\r    Trying: wave={w_name:<5}, thresh={alt_thresh:<4}, mode={mode:<6} (hits={magic_found_count})...",
                    end="",
                    flush=True,
                )
                min_cnt_list = (7,) if mode == "period" else (7, 6, 5)
                for min_cnt in min_cnt_list:
                    for b_spb in cand_spbs:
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
                                            print("\r" + " " * 72 + "\r    -> Bit error corrected!", end="\n", flush=True)

                                    if crc_ok:
                                        print("\r" + " " * 72 + "\r", end="", flush=True)
                                        block_id = (pkt[2] << 8) | pkt[3]
                                        dtype, max_blocks = VALID_MAGICS[(b0, b1)]
                                        if 0 <= block_id < max_blocks:
                                            results[dtype][block_id] = bytes(pkt[4:-2])
                                            print(f"  [OK-SYNC] [{dtype}] Block {block_id:04d} (wave={w_name}, thresh={alt_thresh}, mode={mode}, min_cnt={min_cnt})")
                                            return known_spb, dtype, block_id

    print("\r" + " " * 72 + "\r", end="", flush=True)
    print(f"  [NG] Chunk #{chunk_idx} (magic_hits={magic_found_count})")
    return known_spb, None, None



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

def process_wav_streaming(filepath: str, results, enable_retry=False):
    """3億サンプル超の巨大WAVでも数MBのメモリしか使わないストリーミング復調処理"""
    with wave.open(filepath, "rb") as wf:
        n_channels = wf.getnchannels()
        sampwidth = wf.getsampwidth()
        framerate = wf.getframerate()
        n_frames = wf.getnframes()

    if sampwidth not in (1, 2):
        raise ValueError(f"Unsupported bit depth: {sampwidth * 8}bit")

    print(f"Sample rate: {framerate} Hz, Channels: {n_channels}, Total frames: {n_frames}")
    silence_thresh = framerate * 0.015
    auto_min_gap = max(1.3, framerate / 34000.0)
    read_block_frames = framerate * 20  # 約20秒分ずつ小分けに読み込む

    shared_spb = None

    for ch in range(n_channels):
        ch_label = f"CH{ch} ({'L' if ch == 0 else 'R'})" if n_channels > 1 else "MONO"
        print(f"\n>>> Decoding {ch_label} (Streaming mode) <<<")

        known_spb = shared_spb
        chunk_idx = 0
        last_dtype = None
        last_block_id = None
        id_step = None
        carry_samples = array.array("h")
        carry_start_frame = 0
        current_frame = 0
        active_detected = False

        with wave.open(filepath, "rb") as wf:
            while current_frame < n_frames:
                frames_to_read = min(read_block_frames, n_frames - current_frame)
                raw_data = wf.readframes(frames_to_read)

                if sampwidth == 2:
                    blk = array.array("h")
                    blk.frombytes(raw_data)
                    if sys.byteorder != "little":
                        blk.byteswap()
                else:
                    blk = array.array("h", ((b - 128) * 256 for b in raw_data))

                del raw_data
                ch_blk = blk[ch::n_channels] if n_channels > 1 else blk
                del blk

                if not active_detected:
                    step = max(1, len(ch_blk) // 1000)
                    if sum(abs(x) for x in ch_blk[::step]) > 0:
                        active_detected = True

                carry_samples.extend(ch_blk)
                del ch_blk
                current_frame += frames_to_read
                is_eof = (current_frame >= n_frames)

                if not active_detected:
                    carry_samples = array.array("h")
                    carry_start_frame = current_frame
                    continue

                crossings = extract_crossings(carry_samples, threshold=45, min_gap=auto_min_gap)
                if not crossings:
                    if len(carry_samples) > framerate * 5:
                        keep = int(framerate * 0.5)
                        drop = len(carry_samples) - keep
                        carry_samples = carry_samples[drop:]
                        carry_start_frame += drop
                    continue

                completed_chunks = []
                cur_chunk = [crossings[0]]
                for i in range(1, len(crossings)):
                    if crossings[i] - crossings[i - 1] > silence_thresh:
                        if len(cur_chunk) > 500:
                            completed_chunks.append(cur_chunk)
                        cur_chunk = [crossings[i]]
                    else:
                        cur_chunk.append(crossings[i])

                if is_eof and len(cur_chunk) > 500:
                    completed_chunks.append(cur_chunk)
                    cur_chunk = []

                for c_list in completed_chunks:
                    # キャッシュ済みブロックのスキップ判定
                    if last_dtype is not None and last_block_id is not None and id_step is not None:
                        expected_next_id = last_block_id + id_step
                        if expected_next_id in results[last_dtype]:
                            print(f"  [SKIP] [{last_dtype}] Block {expected_next_id:04d} (Already cached)")
                            last_block_id = expected_next_id
                            chunk_idx += 1
                            continue

                    abs_c_list = [x + carry_start_frame for x in c_list]
                    known_spb, dec_dtype, dec_id = decode_single_chunk(
                        abs_c_list, chunk_idx, carry_samples, carry_start_frame,
                        framerate, results, known_spb, enable_retry, auto_min_gap
                    )

                    if dec_dtype == "WARMUP":
                        pass
                    elif dec_id is not None:
                        if last_dtype == dec_dtype and last_block_id is not None:
                            diff = dec_id - last_block_id
                            if diff in (1, 2):
                                id_step = diff
                        last_dtype = dec_dtype
                        last_block_id = dec_id
                    else:
                        if last_block_id is not None and id_step is not None:
                            last_block_id += id_step

                    chunk_idx += 1

                if completed_chunks:
                    last_done_pos = completed_chunks[-1][-1]
                    cut_idx = max(0, int(last_done_pos) + int(framerate * 0.005))
                    if cut_idx > 0:
                        carry_samples = carry_samples[cut_idx:]
                        carry_start_frame += cut_idx

                del crossings
                gc.collect()

        if known_spb is not None:
            shared_spb = known_spb
        save_block_cache(results)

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

    start_time = time.perf_counter()

    if enable_retry:
        print("[Option] Deep retry mode (-rt) ENABLED")

    results = load_block_cache()

    for wav_path in wav_files:
        print(f"\n--- Loading: {wav_path} ---")
        process_wav_streaming(wav_path, results, enable_retry=enable_retry)

    save_all_results(results)

    elapsed = time.perf_counter() - start_time
    mins, secs = divmod(elapsed, 60)
    if mins >= 1:
        print(f"\n[Done] Total processing time: {int(mins)}m {secs:.2f}s ({elapsed:.2f}s)")
    else:
        print(f"\n[Done] Total processing time: {elapsed:.2f}s")

if __name__ == "__main__":
    main()
