CC ?= cc
AR ?= ar
PYTHON ?= python
PROFILE ?= debug

# BUG: ignores $(PROFILE) in BUILD_DIR so debug/release overwrite each other
BUILD_DIR := build
CFLAGS := -std=c11 -Wall -Wextra -Werror -fPIC -Iinclude

# BUG: omits src/ringbuf.c
SRCS := src/metrics.c
OBJS := $(patsubst src/%.c,$(BUILD_DIR)/%.o,$(SRCS))

STATIC_LIB := $(BUILD_DIR)/libfastmetrics.a
# BUG: hardcodes Linux .so and -soname flags (broken on macOS Darwin)
SHLIB := $(BUILD_DIR)/libfastmetrics.so
SHLIB_FLAGS := -shared -Wl,-soname,libfastmetrics.so.1
RPATH_FLAG := -Wl,-rpath,'$$ORIGIN'

CLI_BIN := $(BUILD_DIR)/fastmetrics
TEST_BIN := $(BUILD_DIR)/test_metrics

.PHONY: all test clean

all: $(STATIC_LIB) $(SHLIB) $(CLI_BIN)

$(BUILD_DIR):
	mkdir -p $(BUILD_DIR)

$(BUILD_DIR)/%.o: src/%.c include/metrics.h | $(BUILD_DIR)
	$(CC) $(CFLAGS) -c $< -o $@

$(STATIC_LIB): $(OBJS)
	$(AR) rcs $@ $^

$(SHLIB): $(OBJS)
	$(CC) $(SHLIB_FLAGS) $^ -o $@

$(CLI_BIN): src/cli.c $(SHLIB) | $(BUILD_DIR)
	$(CC) $(CFLAGS) $< $(SHLIB) $(RPATH_FLAG) -o $@

$(TEST_BIN): c_tests/test_metrics.c $(STATIC_LIB) | $(BUILD_DIR)
	$(CC) $(CFLAGS) $< $(STATIC_LIB) -o $@

test: all $(TEST_BIN)
	./$(TEST_BIN)
	$(PYTHON) checks/test_fastmetrics.py

clean:
	rm -rf build
