#include <eris/types.h>
#include <eris/std.h>
#include <eris/v810.h>
#include <eris/king.h>
#include <eris/tetsu.h>
#include <eris/romfont.h>
#include <eris/pad.h>
#include <eris/low/soundbox.h>

/* PC-FX Multi Audio Dumper */
/* 2026/12/14 V2.1 リリースバージョン */
/* 2026/12/16 V2.2 SRAM読み込み修正、ウォームアップ時間変更 */
/*  コミットメッセージ：Fix backup RAM even-address offset and extend warm-up signal */
/* - Remove +1 odd-address offset in read_backup_block() for INT SRAM and EXT BMP */
/* - Adjust warm-up duration to remain consistent across all speed modes */


/* パッドボタン定数（liberis fxpadサンプルのビット配置に準拠） */
#define JOY_I            (1 << 0)
#define JOY_II           (1 << 1)
#define JOY_III          (1 << 2)
#define JOY_IV           (1 << 3)
#define JOY_V            (1 << 4)
#define JOY_VI           (1 << 5)
#define JOY_SELECT       (1 << 6)
#define JOY_RUN          (1 << 7)
#define JOY_UP           (1 << 8)
#define JOY_RIGHT        (1 << 9)
#define JOY_DOWN         (1 << 10)
#define JOY_LEFT         (1 << 11)

#define MODE_BIOS        0
#define MODE_INT_SRAM    1
#define MODE_EXT_BMP     2
#define TOTAL_MODES      3

#define BIOS_BASE_ADDR   0xFFF00000
#define INT_SRAM_BASE    0xE0000000
#define EXT_BMP_BASE     0xE8000000

#define BLOCK_SIZE       1024
#define BIOS_BLOCKS      1024
#define BIOS_BLK_PART    103
#define BIOS_PARTS       ((BIOS_BLOCKS + BIOS_BLK_PART - 1) / BIOS_BLK_PART)

#define INT_SRAM_BLOCKS  32
#define EXT_BMP_BLOCKS   128

#define SPEED_1X         0
#define SPEED_2X         1
#define SPEED_4X         2
#define TOTAL_SPEEDS     3

#define OUT_STEREO       0
#define OUT_MONO         1
#define TOTAL_OUT_MODES  2

static const int SPEED_WAITS[TOTAL_SPEEDS] = { 228, 111, 53 };
static const char *SPEED_LABELS[TOTAL_SPEEDS] = { "1X(600bps) ", "2X(1200bps)", "4X(2400bps)" };
static const char *OUT_LABELS[TOTAL_OUT_MODES] = { "STEREO(L/R 2CH)", "MONO(SAME L+R) " };
static int current_slot_wait = 228;
static volatile int abort_requested = 0;

/* テキスト画面バッファ（32桁 x 28行：256x224ドット相当） */
static char screen_buf[28][33];
static char prev_screen_buf[28][33];

static void int_to_dec4(int val, char *buf) {
    buf[0] = '0' + ((val / 1000) % 10);
    buf[1] = '0' + ((val / 100) % 10);
    buf[2] = '0' + ((val / 10) % 10);
    buf[3] = '0' + (val % 10);
    buf[4] = '\0';
}

static void int_to_dec2(int val, char *buf) {
    buf[0] = '0' + ((val / 10) % 10);
    buf[1] = '0' + (val % 10);
    buf[2] = '\0';
}

/* liberis標準のCGモードに合わせて1文字(8x8)をKRAMへ直接描画 */
static void draw_char_kram(u8 ch, int tx, int ty) {
    u16 px;
    int x, y;
    u32 kram = tx + ((ty * 8) << 5);
    u8 *glyph = eris_romfont_get((u32)ch, ROMFONT_ANK_8x8);

    for (y = 0; y < 8; y++) {
        eris_king_set_kram_write(kram + (y << 5), 1);
        px = 0;
        for (x = 0; x < 8; x++) {
            if ((glyph[y] >> x) & 1) {
                px |= 1 << (x << 1);
            }
        }
        eris_king_kram_write(px);
    }
}

static void print_at(int x, int y, const char *str) {
    if (y < 0 || y >= 28) return;
    while (*str && x < 32) {
        screen_buf[y][x++] = *str++;
    }
}

/* 差分がある文字だけをKRAMに転送 */
static void update_screen(void) {
    for (int y = 0; y < 28; y++) {
        for (int x = 0; x < 32; x++) {
            if (screen_buf[y][x] != prev_screen_buf[y][x]) {
                prev_screen_buf[y][x] = screen_buf[y][x];
                draw_char_kram((u8)screen_buf[y][x], x, y);
            }
        }
    }
}

static void init_video(void) {
    int i, x, y;
    u16 microprog[16];

    eris_king_init();
    eris_tetsu_init();

    eris_tetsu_set_priorities(0, 0, 1, 0, 0, 0, 0);
    eris_tetsu_set_7up_palette(0, 0);
    eris_tetsu_set_king_palette(0, 0, 0, 0);
    eris_tetsu_set_rainbow_palette(0);

    eris_king_set_bg_prio(KING_BGPRIO_3, KING_BGPRIO_HIDE, KING_BGPRIO_HIDE, KING_BGPRIO_HIDE, 0);
    eris_king_set_bg_mode(KING_BGMODE_4_PAL, 0, 0, 0);
    eris_king_set_kram_pages(0, 0, 0, 0);

    for (i = 0; i < 16; i++) {
        microprog[i] = KING_CODE_NOP;
    }
    microprog[0] = KING_CODE_BG0_CG_0;
    eris_king_disable_microprogram();
    eris_king_write_microprogram(microprog, 0, 16);
    eris_king_enable_microprogram();

    eris_tetsu_set_palette(0, 0x0088);
    eris_tetsu_set_palette(1, 0xE088);
    eris_tetsu_set_palette(2, 0xE0F0);
    eris_tetsu_set_palette(3, 0x602C);

    eris_tetsu_set_video_mode(TETSU_LINES_262, 0, TETSU_DOTCLOCK_5MHz, TETSU_COLORS_16,
                            TETSU_COLORS_16, 0, 0, 1, 0, 0, 0, 0);

    eris_king_set_bat_cg_addr(KING_BG0, 0, 0);
    eris_king_set_bat_cg_addr(KING_BG0SUB, 0, 0);
    eris_king_set_scroll(KING_BG0, 0, 0);
    eris_king_set_bg_size(KING_BG0, KING_BGSIZE_256, KING_BGSIZE_256, KING_BGSIZE_256, KING_BGSIZE_256);

    eris_king_set_kram_read(0, 1);
    eris_king_set_kram_write(0, 1);
    for (i = 0; i < 0x1E00; i++) {
        eris_king_kram_write(0);
    }

    for (y = 0; y < 28; y++) {
        for (x = 0; x < 32; x++) {
            screen_buf[y][x] = ' ';
            prev_screen_buf[y][x] = ' ';
        }
        screen_buf[y][32] = '\0';
        prev_screen_buf[y][32] = '\0';
    }
}

static void init_sound_stereo(void) {
    eris_low_psg_set_main_volume(0x0F, 0x0F);

    for (u8 ch = 0; ch < 6; ch++) {
        eris_low_psg_set_channel(ch);
        eris_low_psg_set_balance(0x00, 0x00);
        eris_low_psg_set_volume(0x00, 0, 0);
    }

    /* チャンネル0：左（L）専用・DDAモード */
    eris_low_psg_set_channel(0);
    eris_low_psg_set_balance(0x0F, 0x00);
    eris_low_psg_set_volume(0x1F, 1, 1);
    eris_low_psg_waveform_data(0x10);

    /* チャンネル1：右（R）専用・DDAモード */
    eris_low_psg_set_channel(1);
    eris_low_psg_set_balance(0x00, 0x0F);
    eris_low_psg_set_volume(0x1F, 1, 1);
    eris_low_psg_waveform_data(0x10);
}

static void send_stereo_bit(int bit_l, int bit_r, int has_r, int is_mono) {
    for (int slot = 0; slot < 8; slot++) {
        u8 val_l = bit_l ? ((slot & 1) ? 0x1F : 0x00) : ((slot & 2) ? 0x1F : 0x00);
        u8 val_r = 0x10;

        if (is_mono) {
            val_r = val_l;
        } else if (has_r) {
            int slot_r = (slot + 2) & 7;
            val_r = bit_r ? ((slot_r & 1) ? 0x1F : 0x00) : ((slot_r & 2) ? 0x1F : 0x00);
        }

        eris_low_psg_set_channel(0);
        eris_low_psg_waveform_data(val_l);

        eris_low_psg_set_channel(1);
        eris_low_psg_waveform_data(val_r);

        for (volatile int w = 0; w < current_slot_wait; w++);
    }
}

static void send_stereo_byte(u8 data_l, u8 data_r, int has_r, int is_mono) {
    send_stereo_bit(0, 0, has_r, is_mono);
    for (int i = 0; i < 8; i++) {
        send_stereo_bit((data_l >> i) & 1, (data_r >> i) & 1, has_r, is_mono);
    }
    send_stereo_bit(1, 1, has_r, is_mono);
}

/* ウォームアップをカウントではなく速度を変えても一定時間的になるよう変更 20261216 */
static void send_warmup_signal(int is_mono) {
    int warmup_bytes = 24000 / current_slot_wait;
    if (warmup_bytes < 100) warmup_bytes = 100;

    for (int i = 0; i < warmup_bytes; i++) {
        send_stereo_byte(0x55, 0x55, 1, is_mono);
    }

    eris_low_psg_set_channel(0);
    eris_low_psg_waveform_data(0x10);
    eris_low_psg_set_channel(1);
    eris_low_psg_waveform_data(0x10);

    for (volatile int w = 0; w < 180000; w++);
}

static u16 calc_crc16(const u8 *data, int len) {
    u16 crc = 0xFFFF;
    for (int i = 0; i < len; i++) {
        crc ^= ((u16)data[i] << 8);
        for (int b = 0; b < 8; b++) {
            if (crc & 0x8000) {
                crc = (crc << 1) ^ 0x1021;
            } else {
                crc <<= 1;
            }
        }
    }
    return crc;
}

static void read_backup_block(int is_ext, u16 block_id, u8 *dst_buf) {
    __asm__ volatile (
        "mov 0x03, r10\n\t"
        "out.h r10, 0x0C80[r0]\n\t"
        ::: "r10"
    );

    u32 base = is_ext ? EXT_BMP_BASE : INT_SRAM_BASE;
    // 20261215 変更const volatile u8 *sram_ptr = (const volatile u8 *)(base + 1 + ((u32)block_id * BLOCK_SIZE * 2));
    /* "+ 1" を削除して偶数アドレス（base + 0, +2, +4...）を読む、SRAMの読み込みアドレス修正 */
    const volatile u8 *sram_ptr = (const volatile u8 *)(base + ((u32)block_id * BLOCK_SIZE * 2));

    for (int i = 0; i < BLOCK_SIZE; i++) {
        dst_buf[i] = sram_ptr[i * 2];
    }

    __asm__ volatile (
        "out.h r0, 0x0C80[r0]\n\t"
    );
}

static void build_packet(int mode, u16 block_id, u8 *packet) {
    if (mode == MODE_BIOS) {
        packet[0] = 0x46;
        packet[1] = 0x58;
    } else if (mode == MODE_INT_SRAM) {
        packet[0] = 0x42;
        packet[1] = 0x49;
    } else {
        packet[0] = 0x42;
        packet[1] = 0x45;
    }

    packet[2] = (u8)((block_id >> 8) & 0xFF);
    packet[3] = (u8)(block_id & 0xFF);

    if (mode == MODE_BIOS) {
        const volatile u8 *bios_ptr = (const volatile u8 *)(BIOS_BASE_ADDR + (u32)block_id * BLOCK_SIZE);
        for (int i = 0; i < BLOCK_SIZE; i++) {
            packet[4 + i] = bios_ptr[i];
        }
    } else if (mode == MODE_INT_SRAM) {
        read_backup_block(0, block_id, &packet[4]);
    } else {
        read_backup_block(1, block_id, &packet[4]);
    }

    u16 crc = calc_crc16(packet, 4 + BLOCK_SIZE);
    packet[4 + BLOCK_SIZE]     = (u8)((crc >> 8) & 0xFF);
    packet[4 + BLOCK_SIZE + 1] = (u8)(crc & 0xFF);
}

static void transmit_stereo_blocks(int mode, u16 block_id_l, int has_r, u16 block_id_r, int is_mono) {
    static u8 packet_l[4 + BLOCK_SIZE + 2];
    static u8 packet_r[4 + BLOCK_SIZE + 2];

    build_packet(mode, block_id_l, packet_l);
    if (!is_mono && has_r) {
        build_packet(mode, block_id_r, packet_r);
    }

    for (int i = 0; i < 60; i++) {
        send_stereo_byte(0x55, 0x55, has_r, is_mono);
    }

    for (int i = 0; i < (4 + BLOCK_SIZE + 2); i++) {
        send_stereo_byte(packet_l[i], packet_r[i], has_r, is_mono);
    }

    eris_low_psg_set_channel(0);
    eris_low_psg_waveform_data(0x10);
    eris_low_psg_set_channel(1);
    eris_low_psg_waveform_data(0x10);

    int checks = 10;
    int sub_wait = (current_slot_wait * 350) / checks;
    for (int c = 0; c < checks; c++) {
        for (volatile int w = 0; w < sub_wait; w++);
        if (eris_pad_read(0) & (JOY_II | JOY_SELECT)) {
            abort_requested = 1;
        }
    }
}
int main(int argc, char *argv[]) {
    int menu_cursor = 0;  /* 0:TARGET, 1:RANGE, 2:START, 3:END, 4:OUTPUT, 5:SPEED */
    int current_mode = MODE_BIOS;
    int current_part = 0;
    int current_speed = SPEED_1X;
    int current_out_mode = OUT_STEREO;
    int custom_range_mode = 0;

    u16 custom_start = 0;
    u16 custom_end   = 0;

    u32 pad_prev = 0;
    u32 hold_timer = 0;
    char buf2[3];
    char buf4[5];

    /* 割り込み禁止を解除してパッド通信を有効化 */
    __asm__ volatile (
        "stsr 5, r10\n\t"
        "andi 0xEFFF, r10, r10\n\t"
        "ldsr r10, 5\n\t"
        ::: "r10"
    );

    init_video();
    init_sound_stereo();
    eris_pad_init(0);

    print_at(1, 1,  "PC-FX MULTI AUDIO DUMPER V2.2");
    print_at(1, 3,  "U/D   : SELECT ITEM");
    print_at(1, 4,  "L/R   : CHANGE VALUE");
    print_at(1, 5,  "I/RUN : START TRANSMIT");
    print_at(1, 6,  "II/SEL: STOP (HOLD)");

    while (1) {
        u32 pad = eris_pad_read(0);
        u32 trg = pad & ~pad_prev;
        pad_prev = pad;

        if ((menu_cursor == 2 || menu_cursor == 3) && (pad & (JOY_LEFT | JOY_RIGHT))) {
            hold_timer++;
            if (hold_timer > 18 && (hold_timer % 3 == 0)) {
                trg |= (pad & (JOY_LEFT | JOY_RIGHT));
            }
        } else {
            hold_timer = 0;
        }

        u16 max_blocks = BIOS_BLOCKS;
        if (current_mode == MODE_INT_SRAM) max_blocks = INT_SRAM_BLOCKS;
        else if (current_mode == MODE_EXT_BMP) max_blocks = EXT_BMP_BLOCKS;

        if (trg & JOY_DOWN) {
            menu_cursor = (menu_cursor + 1) % 6;
            if (!custom_range_mode && (menu_cursor == 2 || menu_cursor == 3)) {
                menu_cursor = 4;
            }
        }
        if (trg & JOY_UP) {
            menu_cursor = (menu_cursor + 5) % 6;
            if (!custom_range_mode && (menu_cursor == 2 || menu_cursor == 3)) {
                menu_cursor = 1;
            }
        }

        if (trg & (JOY_LEFT | JOY_RIGHT)) {
            int dir = (trg & JOY_RIGHT) ? 1 : -1;

            if (menu_cursor == 0) {
                current_mode = (current_mode + TOTAL_MODES + dir) % TOTAL_MODES;
                custom_range_mode = 0;
                current_part = 0;
                custom_start = 0;
                custom_end   = 0;
            } else if (menu_cursor == 1) {
                if (current_mode == MODE_BIOS) {
                    int state = custom_range_mode ? BIOS_PARTS : current_part;
                    int total_states = BIOS_PARTS + 1;
                    state = (state + total_states + dir) % total_states;
                    if (state == BIOS_PARTS) {
                        custom_range_mode = 1;
                        custom_start = current_part * BIOS_BLK_PART;
                        custom_end   = custom_start + BIOS_BLK_PART - 1;
                        if (custom_end >= BIOS_BLOCKS) custom_end = BIOS_BLOCKS - 1;
                    } else {
                        custom_range_mode = 0;
                        current_part = state;
                    }
                } else {
                    custom_range_mode = !custom_range_mode;
                    if (custom_range_mode) {
                        custom_start = 0;
                        custom_end   = max_blocks - 1;
                    }
                }
            } else if (menu_cursor == 2 && custom_range_mode) {
                custom_start = (custom_start + max_blocks + dir) % max_blocks;
                if (custom_end < custom_start) custom_end = custom_start;
            } else if (menu_cursor == 3 && custom_range_mode) {
                custom_end = (custom_end + max_blocks + dir) % max_blocks;
                if (custom_end < custom_start) custom_start = custom_end;
            } else if (menu_cursor == 4) {
                current_out_mode = (current_out_mode + TOTAL_OUT_MODES + dir) % TOTAL_OUT_MODES;
            } else if (menu_cursor == 5) {
                current_speed = (current_speed + TOTAL_SPEEDS + dir) % TOTAL_SPEEDS;
                current_slot_wait = SPEED_WAITS[current_speed];
            }
        }

        u16 start_block = 0;
        u16 end_block   = 0;

        print_at(1, 8, (menu_cursor == 0) ? ">" : " ");
        if (current_mode == MODE_BIOS) {
            print_at(2, 8,  "TARGET : SYSTEM BIOS (1MB)   ");
        } else if (current_mode == MODE_INT_SRAM) {
            print_at(2, 8,  "TARGET : INT SRAM (32KB)     ");
        } else {
            print_at(2, 8,  "TARGET : EXT BMP (128KB)     ");
        }

        print_at(1, 9, (menu_cursor == 1) ? ">" : " ");
        if (!custom_range_mode) {
            if (current_mode == MODE_BIOS) {
                start_block = current_part * BIOS_BLK_PART;
                end_block   = start_block + BIOS_BLK_PART - 1;
                if (end_block >= BIOS_BLOCKS) end_block = BIOS_BLOCKS - 1;
                print_at(2, 9, "RANGE  : PART ");
                int_to_dec2(current_part, buf2);
                print_at(16, 9, buf2);
                print_at(18, 9, " / 09        ");
            } else {
                start_block = 0;
                end_block   = max_blocks - 1;
                print_at(2, 9, "RANGE  : ALL BLOCKS          ");
            }
        } else {
            start_block = custom_start;
            end_block   = custom_end;
            print_at(2, 9, "RANGE  : CUSTOM RANGE        ");
        }

        print_at(1, 10, (menu_cursor == 2) ? ">" : " ");
        print_at(2, 10, "START  : ");
        int_to_dec4(start_block, buf4);
        print_at(11, 10, buf4);
        print_at(15, 10, "                ");

        print_at(1, 11, (menu_cursor == 3) ? ">" : " ");
        print_at(2, 11, "END    : ");
        int_to_dec4(end_block, buf4);
        print_at(11, 11, buf4);
        if (start_block == end_block) {
            print_at(16, 11, "(1 BLK)        ");
        } else {
            print_at(16, 11, "               ");
        }

        print_at(1, 12, (menu_cursor == 4) ? ">" : " ");
        print_at(2, 12, "OUTPUT : ");
        print_at(11, 12, OUT_LABELS[current_out_mode]);

        print_at(1, 13, (menu_cursor == 5) ? ">" : " ");
        print_at(2, 13, "SPEED  : ");
        print_at(11, 13, SPEED_LABELS[current_speed]);

        print_at(1, 15, "STATUS : READY                ");
        print_at(1, 16, "                              ");
        print_at(1, 17, "                              ");
        update_screen();

        if (trg & (JOY_I | JOY_RUN)) {
            int is_mono = (current_out_mode == OUT_MONO) ? 1 : 0;
            u16 step = is_mono ? 1 : 2;
            u16 total_to_send = (end_block - start_block) + 1;
            u16 sent_count = 0;

            abort_requested = 0;

            print_at(1, 15, "STATUS : TRANSMITTING...      ");
            update_screen();
            send_warmup_signal(is_mono);

            for (u16 b = start_block; b <= end_block; b += step) {
                int has_r = (!is_mono && ((b + 1) <= end_block)) ? 1 : 0;

                if (is_mono) {
                    print_at(1, 16, "SEND   : ");
                    int_to_dec4(b, buf4);
                    print_at(10, 16, buf4);
                    print_at(14, 16, " (MONO L+R)    ");
                } else {
                    print_at(1, 16, "SEND   : ");
                    int_to_dec4(b, buf4);
                    print_at(10, 16, buf4);
                    if (has_r) {
                        print_at(14, 16, " & ");
                        int_to_dec4(b + 1, buf4);
                        print_at(17, 16, buf4);
                        print_at(21, 16, " (L/R)  ");
                    } else {
                        print_at(14, 16, " & ---- (L)   ");
                    }
                }

                print_at(1, 17, "PROG   : ");
                int_to_dec4(sent_count, buf4);
                print_at(10, 17, buf4);
                print_at(14, 17, " / ");
                int_to_dec4(total_to_send, buf4);
                print_at(17, 17, buf4);
                print_at(21, 17, "        ");
                update_screen();

                transmit_stereo_blocks(current_mode, b, has_r, b + 1, is_mono);
                sent_count += (is_mono ? 1 : (has_r ? 2 : 1));

                if (abort_requested) {
                    print_at(1, 15, "STATUS : ABORTED!             ");
                    update_screen();
                    while (eris_pad_read(0) & (JOY_II | JOY_SELECT)) {
                        for (volatile int pw = 0; pw < 0x4000; pw++);
                    }
                    goto next_loop;
                }
            }

            print_at(1, 17, "PROG   : ");
            int_to_dec4(total_to_send, buf4);
            print_at(10, 17, buf4);
            print_at(14, 17, " / ");
            int_to_dec4(total_to_send, buf4);
            print_at(17, 17, buf4);

            print_at(1, 15, "STATUS : COMPLETE!            ");
            update_screen();
            for (volatile int w = 0; w < 300000; w++);
        }

        for (volatile int w = 0; w < 0x8000; w++) {
            __asm__ volatile ("mov r0, r0");
        }
next_loop:;
    }

    return 0;
}
