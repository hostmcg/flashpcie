CFLAGS ?= -std=c99 -O2 -Wall -Wextra -Werror
test: tests/test_ftl
	./tests/test_ftl
tests/test_ftl: ftl.c ftl.h tests/test_ftl.c
	$(CC) $(CFLAGS) -o $@ ftl.c tests/test_ftl.c
clean:
	rm -f tests/test_ftl
.PHONY: test clean
