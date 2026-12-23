#include "crashes.h"

#include <signal.h>
#include <stdint.h>
#include <string.h>
#include <unistd.h>

#if !defined(__arm64__)
#error "The crash puts text in arm64's registers, so build this program for Apple silicon."
#endif

static void end(int number) { _exit(128 + number); }

void crashes_end_quietly(void) {
  const int numbers[] = {SIGABRT, SIGBUS, SIGFPE, SIGILL, SIGSEGV, SIGTRAP};
  for (size_t index = 0; index < sizeof(numbers) / sizeof(*numbers); index++) {
    signal(numbers[index], end);
  }
}

_Noreturn void crashes_with_registers(const char *text, const char *pointed_at) {
  uint64_t bytes = 0;
  memcpy(&bytes, text, strnlen(text, sizeof(bytes)));
  register uint64_t value __asm__("x0") = bytes;
  register const char *pointer __asm__("x1") = pointed_at;
  // All but the platform's x18, and x29 and sp, which only ever hold addresses of the stack.
  __asm__ volatile(".irp number, 2,3,4,5,6,7,8,9,10,11,12,13,14,15,16,17,19,20,21,22,23,24,25,26,27,28,30\n"
                   "mov x\\number, x0\n"
                   ".endr\n"
                   ".irp number, 0,1,2,3,4,5,6,7\n"
                   "dup v\\number\\().2d, x0\n"
                   ".endr\n"
                   "brk #1\n"
                   :
                   : "r"(value), "r"(pointer));
  __builtin_unreachable();
}

_Noreturn void crashes_at_address(const char *text) {
  uint64_t address = 0;
  memcpy(&address, text, strnlen(text, 6));
  (void)*(volatile const char *)address;
  _exit(1);
}
