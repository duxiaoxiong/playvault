ifndef PS5_PAYLOAD_SDK
    $(error PS5_PAYLOAD_SDK is undefined)
endif

include $(PS5_PAYLOAD_SDK)/toolchain/prospero.mk

ELF := ps4-trophy-dump.elf
CFLAGS := -Wall -Wextra -O2
LDFLAGS := -lSceFsInternalForVsh

all: $(ELF)

$(ELF): main.c
	$(CC) $(CFLAGS) -o $@ $^ $(LDFLAGS)

clean:
	rm -f $(ELF)

.PHONY: all clean
