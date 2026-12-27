CFLAGS ?= -std=c99 -O2 -Wall -Wextra -Werror
test: tests/test_kvlog
	./tests/test_kvlog
tests/test_kvlog: kvlog.c kvlog.h tests/test_kvlog.c ../ftl/ftl.c ../ftl/ftl.h
	$(CC) $(CFLAGS) -o $@ kvlog.c ../ftl/ftl.c tests/test_kvlog.c
tools/kv_point: kvlog.c kvlog.h tools/kv_point.c ../ftl/ftl.c ../ftl/ftl.h
	$(CC) $(CFLAGS) -o $@ kvlog.c ../ftl/ftl.c tools/kv_point.c
clean:
	rm -f tests/test_kvlog tools/kv_point
.PHONY: test clean
