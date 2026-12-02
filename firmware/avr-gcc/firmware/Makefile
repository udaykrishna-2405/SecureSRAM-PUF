# SecureSRAM-PUF firmware build (avr-gcc bare-metal)
#   make                 build all images into build/
#   make check           verify the SRAM dumpers use no stack (no push/call/rcall)
#   make flash-selftest  Phase 1: Uno as stand-in DUT   (remove 10 uF RESET cap first)
#   make flash-controller  Phase 2+: Uno as controller
#   make PORT=/dev/ttyACM0 UPLOAD_BAUD=57600 ...   override for your clone
MCU         ?= atmega328p
PORT        ?= /dev/ttyUSB0
UPLOAD_BAUD ?= 115200
FW_VERSION  := $(shell git describe --always --dirty 2>/dev/null || echo dev)

CC      = avr-gcc
OBJCOPY = avr-objcopy
OBJDUMP = avr-objdump
SIZE    = avr-size
CFLAGS  = -mmcu=$(MCU) -Os -std=gnu11 -Wall -Wextra -DFW_VERSION=\"$(FW_VERSION)\"

B = build
IMAGES = $(B)/uno_puf.hex $(B)/controller.hex $(B)/dut_dumper.hex

all: $(IMAGES) check
	@$(SIZE) -C --mcu=$(MCU) $(B)/uno_puf.elf $(B)/controller.elf $(B)/dut_dumper.elf | grep -E 'Program|Data|elf'

$(B):
	mkdir -p $(B)

$(B)/uno_puf.elf: uno_selftest/uno_puf.c | $(B)
	$(CC) $(CFLAGS) -DF_CPU=16000000UL -o $@ $<

$(B)/controller.elf: controller/controller.c | $(B)
	$(CC) $(CFLAGS) -DF_CPU=16000000UL -o $@ $<

$(B)/dut_dumper.elf: dut/dut_dumper.c | $(B)
	$(CC) $(CFLAGS) -DF_CPU=8000000UL -o $@ $<

$(B)/%.hex: $(B)/%.elf
	$(OBJCOPY) -O ihex -R .eeprom $< $@

# The dumpers must not touch SRAM: fail the build if puf_dump contains push/call/rcall.
# (crt's own .init9 'call main' follows puf_dump without a label, so it is excluded.)
check: $(B)/uno_puf.elf $(B)/dut_dumper.elf
	@for f in $^; do \
	  if $(OBJDUMP) -d $$f | awk '/<puf_dump>:/,/^$$/' | grep -Ev '<(main|_exit)>' | grep -Eq '[[:space:]](push|call|rcall)[[:space:]]'; then \
	    echo "FAIL $$f: puf_dump touches the stack"; exit 1; \
	  else echo "OK   $$f: puf_dump is register-only"; fi; \
	done

flash-selftest: $(B)/uno_puf.hex
	avrdude -c arduino -p m328p -P $(PORT) -b $(UPLOAD_BAUD) -U flash:w:$<:i

flash-controller: $(B)/controller.hex
	avrdude -c arduino -p m328p -P $(PORT) -b $(UPLOAD_BAUD) -U flash:w:$<:i

# Phase 0: confirm the board answers and the chip signature is 0x1e950f (ATmega328P)
identify:
	avrdude -c arduino -p m328p -P $(PORT) -b $(UPLOAD_BAUD) -v 2>&1 | grep -Ei 'signature|bootloader|version'

clean:
	rm -rf $(B)

.PHONY: all check flash-selftest flash-controller identify clean
