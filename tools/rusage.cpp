// Tiny helper: run a command and print its peak RSS (KB) from wait4 rusage.
#include <cstdio>
#include <sys/resource.h>
#include <sys/wait.h>
#include <unistd.h>

int main(int argc, char** argv) {
    if (argc < 2) return 2;
    pid_t pid = fork();
    if (pid == 0) {
        FILE* n = std::fopen("/dev/null", "w");
        if (n) {
            dup2(fileno(n), 1);
            dup2(fileno(n), 2);
        }
        execvp(argv[1], &argv[1]);
        _exit(127);
    }
    int status = 0;
    struct rusage ru {};
    if (wait4(pid, &status, 0, &ru) < 0) return 3;
    std::printf("%ld\n", ru.ru_maxrss);
    return WIFEXITED(status) ? WEXITSTATUS(status) : 1;
}
