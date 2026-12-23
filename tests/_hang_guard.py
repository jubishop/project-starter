"""The limit this folder's tests share for a wait that only a hang would outlast."""
# How many seconds the tests, and the fakes they write, give anything that only a hang would keep from happening. A
# passing test never waits this long, so it leaves room for a Mac busy with other sessions' tests. It exceeds
# bin/knowledge's own 60-second refresh limit, which a lookup reaches before this guard does. A process that waits for
# its test has a limit too, since a stopped suite leaves it running with nothing to release it.
HANG_GUARD = 300
