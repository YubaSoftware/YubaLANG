#include <stdarg.h>
#include <stdint.h>

#ifdef _WIN32
#define YUBALANG_EXPORT __declspec(dllexport)
#else
#define YUBALANG_EXPORT __attribute__((visibility("default")))
#endif

YUBALANG_EXPORT int32_t yubalang_add_i32(int32_t left, int32_t right) {
    return left + right;
}

YUBALANG_EXPORT void yubalang_accumulate_i32(int32_t *target, int32_t delta) {
    if (target != 0) {
        *target += delta;
    }
}

YUBALANG_EXPORT int32_t yubalang_sum_i32(int32_t count, ...) {
    va_list arguments;
    int64_t total = 0;
    va_start(arguments, count);
    for (int32_t index = 0; index < count; index++) {
        total += va_arg(arguments, int32_t);
    }
    va_end(arguments);
    return (int32_t)total;
}
