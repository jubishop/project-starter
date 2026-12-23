#pragma once

/// Has a crash end the program with 128 plus its signal's number once Sentry has written its
/// report, so macOS writes none of its own. Call it before Sentry starts, since Sentry puts back the
/// handlers it found.
void crashes_end_quietly(void);

/// Crashes with text's first 8 bytes in every register that code can put a string in, but for one
/// that points at pointed_at.
_Noreturn void crashes_with_registers(const char *text, const char *pointed_at);

/// Crashes by reading memory at the address that text's first 6 bytes make, as code that takes text
/// for a pointer does.
_Noreturn void crashes_at_address(const char *text);
