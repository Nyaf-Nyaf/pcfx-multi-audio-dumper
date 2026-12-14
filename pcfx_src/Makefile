# PC-FX Multi Audio Dumper - Standalone Makefile (for pcfxtools / liberis)

V810GCC       ?= /opt/v810-gcc
LIBERIS       ?= $(V810GCC)/..

CD_OBJECTS     =
OBJECTS        = main.o
ELF_TARGET     = pcfx_dumper.elf
BIN_TARGET     = pcfx_dumper.bin
ADD_FILES      =
CDOUT          = pcfx_dumper_cd

TARGETS       += $(ELF_TARGET) $(BIN_TARGET)
PREFIX         = v810
CC             = $(PREFIX)-gcc
AS             = $(PREFIX)-as
AR             = $(PREFIX)-ar
LD             = $(PREFIX)-ld
OBJCOPY        = $(PREFIX)-objcopy

# リンカスクリプトの自動検索（カレント -> $(LIBERIS)/ldscripts -> ../../ldscripts）
LDSCRIPT      ?= $(firstword $(wildcard v810.x $(LIBERIS)/ldscripts/v810.x $(V810GCC)/ldscripts/v810.x ../../ldscripts/v810.x))

CFLAGS        += -I$(V810GCC)/include/ -I$(V810GCC)/$(PREFIX)/include/ -O2 -Wall -std=gnu99 -mv810 -msda=256 -mprolog-function
LDFLAGS       += -T$(LDSCRIPT) -L$(V810GCC)/lib/ -L$(V810GCC)/$(PREFIX)/lib/ -L$(V810GCC)/lib/gcc/$(PREFIX)/4.9.4/ $(V810GCC)/$(PREFIX)/lib/crt0.o

LIBS           = -leris -lc -lsim -lgcc

.PHONY: all cd clean cdclean .FORCE

all: $(OBJECTS) $(TARGETS)

$(CD_OBJECTS): .FORCE lbas.h

%.o: %.S
	$(AS) $(ASFLAGS) $< -o $@
%.o: %.s
	$(AS) $(ASFLAGS) $< -o $@
%.o: %.c
	$(CC) $(CFLAGS) $< -S -o $*.source
	$(CC) $(CFLAGS) $< -c -o $@
%.elf: $(OBJECTS)
	$(LD) $(LDFLAGS) $(OBJECTS) $(LIBS) -o $@ -Map $*.map
%.bin: %.elf
	$(OBJCOPY) -O binary $< $@

cd: $(TARGETS)
	bincat out.bin lbas.h $(BIN_TARGET) $(ADD_FILES)
	$(MAKE) cdclean -C .
	$(MAKE) all -C .
	bincat out.bin lbas.h $(BIN_TARGET) $(ADD_FILES)
	pcfx-cdlink cdlink.txt $(CDOUT)

lbas.h:
	bincat out.bin lbas.h $(BIN_TARGET) $(ADD_FILES)

clean:
	rm -rf $(OBJECTS) $(TARGETS) lbas.h out.bin $(CDOUT).cue $(CDOUT).bin *.source *.map

cdclean:
	rm -rf $(OBJECTS) $(TARGETS) $(CDOUT).cue $(CDOUT).bin
