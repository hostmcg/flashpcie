CFLAGS ?= -std=c99 -O2 -Wall -Wextra -Werror
test: tests/test_slice_gc
	./tests/test_slice_gc
tests/test_slice_gc: slice_gc.c slice_gc.h tests/test_slice_gc.c
	$(CC) $(CFLAGS) -o $@ slice_gc.c tests/test_slice_gc.c
libslice_gc.so: slice_gc.c slice_gc.h
	$(CC) $(CFLAGS) -shared -fPIC -o $@ slice_gc.c
clean:
	rm -f tests/test_slice_gc libslice_gc.so
.PHONY: test clean
