# Build the hello-plymouth Plymouth splash plugin.
# Requires: gcc, make, pkg-config, libplymouth-dev (ply-splash-core), libcairo-dev, zlib1g-dev

PKG_CONFIG ?= pkg-config
CC ?= gcc
CFLAGS ?= -O2 -g -Wall -Wextra -Wno-unused-parameter
PLY_CFLAGS := $(shell $(PKG_CONFIG) --cflags ply-splash-core)
PLY_LIBS := $(shell $(PKG_CONFIG) --libs ply-splash-core)
CAIRO_CFLAGS := $(shell $(PKG_CONFIG) --cflags cairo 2>/dev/null)
CAIRO_LIBS := $(shell $(PKG_CONFIG) --libs cairo 2>/dev/null || echo -lcairo)

OUT ?= ../build/hello-plymouth.so

all: $(OUT)

$(OUT): hello-plymouth.c
	@mkdir -p $(dir $(OUT))
	$(CC) $(CFLAGS) -fPIC -shared $(PLY_CFLAGS) $(CAIRO_CFLAGS) -o $(OUT) hello-plymouth.c $(PLY_LIBS) $(CAIRO_LIBS) -lz -lm
	@echo "built $(OUT)"

clean:
	rm -f $(OUT)

.PHONY: all clean
