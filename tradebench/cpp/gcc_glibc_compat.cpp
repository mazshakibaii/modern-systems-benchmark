// Compatibility shims for Homebrew GCC 16 static libstdc++ built against
// newer glibc C23 strtol symbols. Forward to the legacy glibc symbols so the
// resulting binary only requires glibc symbols available on Ubuntu 22.04.
extern "C" unsigned long tb_legacy_strtoul_shim(const char* nptr, char** endptr, int base)
    __asm__("strtoul");
extern "C" unsigned long long tb_legacy_strtoull_shim(const char* nptr, char** endptr, int base)
    __asm__("strtoull");

extern "C" unsigned long __isoc23_strtoul(const char* nptr, char** endptr, int base) {
    return tb_legacy_strtoul_shim(nptr, endptr, base);
}
extern "C" unsigned long long __isoc23_strtoull(const char* nptr, char** endptr, int base) {
    return tb_legacy_strtoull_shim(nptr, endptr, base);
}
