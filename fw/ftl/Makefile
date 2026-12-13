CFLAGS ?= -std=c99 -O2 -Wall -Wextra -Werror
test: tests/test_ftl
	./tests/test_ftl
tests/test_ftl: ftl.c ftl.h tests/test_ftl.c
	$(CC) $(CFLAGS) -o $@ ftl.c tests/test_ftl.c
tools/wa_point: ftl.c ftl.h tools/wa_point.c
	$(CC) $(CFLAGS) -o $@ ftl.c tools/wa_point.c
clean:
	rm -f tests/test_ftl tools/wa_point
.PHONY: test clean
