/*
 * GRAM-Miner-OneClick.exe — Windows launcher (single file).
 *
 * Что делает:
 *   1. Распаковывает встроенную программу GRAM-Miner-OneClick.py в %USERPROFILE%\.gram-miner\
 *   2. Находит Python (py launcher / PATH / обычную установку), а если нет —
 *      сам качает официальный Python 3.11.9 (python.org, подписан PSF) и ставит его
 *      в текущего пользователя (/quiet InstallAllUsers=0)
 *   3. Запускает программу с теми же аргументами и возвращает её код завершения
 *
 * Сборка (из корня репозитория, нужен только zig):
 *   python3 windows-launcher/build-exe.py
 *   -> dist/GRAM-Miner-OneClick.exe
 */
#include <windows.h>
#include <shellapi.h>
#include <urlmon.h>
#include <stdio.h>
#include <string.h>
#include <stdlib.h>
#include <conio.h>
#include "script_bytes.h" /* генерируется build-exe.py из ../GRAM-Miner-OneClick.py */

#define PYTHON_INSTALLER_URL "https://www.python.org/ftp/python/3.11.9/python-3.11.9-amd64.exe"

static int file_exists(const char *p) {
    DWORD a = GetFileAttributesA(p);
    return a != INVALID_FILE_ATTRIBUTES && !(a & FILE_ATTRIBUTE_DIRECTORY);
}

static void ensure_dir(const char *path) {
    char tmp[MAX_PATH * 2];
    size_t len = strlen(path);
    if (len >= sizeof(tmp)) return;
    memcpy(tmp, path, len + 1);
    for (char *s = tmp + 1; *s; s++) {
        if (*s == '\\' || *s == '/') {
            *s = 0;
            CreateDirectoryA(tmp, NULL);
            *s = '\\';
        }
    }
    CreateDirectoryA(tmp, NULL);
}

static void base_dir(char *out, size_t out_size) {
    const char *home = getenv("USERPROFILE");
    if (!home || !*home) home = ".";
    snprintf(out, out_size, "%s\\.gram-miner", home);
}

static char g_log_path[MAX_PATH * 2] = {0};

/* Лог шагов лаунчера: если окно закрылось — файл рядом с exe покажет, где именно. */
static void log_line(const char *msg) {
    if (!g_log_path[0]) return;
    SYSTEMTIME st;
    GetLocalTime(&st);
    FILE *f = fopen(g_log_path, "a");
    if (!f) return;
    fprintf(f, "%02d:%02d:%02d  %s\n", st.wHour, st.wMinute, st.wSecond, msg);
    fclose(f);
}

static void init_log(void) {
    char exe[MAX_PATH * 2];
    DWORD n = GetModuleFileNameA(NULL, exe, sizeof(exe));
    if (n > 0 && n < sizeof(exe)) {
        char *slash = strrchr(exe, '\\');
        if (slash) {
            *slash = 0;
            snprintf(g_log_path, sizeof(g_log_path), "%s\\GRAM-Miner-debug.log", exe);
            FILE *f = fopen(g_log_path, "a");
            if (f) { fclose(f); return; }
        }
    }
    char base[MAX_PATH * 2];
    base_dir(base, sizeof(base));
    ensure_dir(base);
    snprintf(g_log_path, sizeof(g_log_path), "%s\\launcher.log", base);
}

static LONG WINAPI unhandled_filter(EXCEPTION_POINTERS *ep) {
    char buf[512];
    DWORD code = (ep && ep->ExceptionRecord) ? ep->ExceptionRecord->ExceptionCode : 0;
    void *addr = (ep && ep->ExceptionRecord) ? ep->ExceptionRecord->ExceptionAddress : NULL;
    snprintf(buf, sizeof(buf), "CRASH code=0x%08lx addr=%p", (unsigned long)code, addr);
    log_line(buf);
    MessageBoxA(NULL,
        "GRAM Miner launcher crashed.\n\n"
        "Open GRAM-Miner-debug.log next to the exe (Downloads folder)\n"
        "and send a screenshot of its contents.",
        "GRAM Miner OneClick", MB_OK | MB_ICONERROR);
    return EXCEPTION_EXECUTE_HANDLER;
}

static int write_embedded_script(const char *script_path) {
    char dir[MAX_PATH * 2];
    snprintf(dir, sizeof(dir), "%s", script_path);
    char *slash = strrchr(dir, '\\');
    if (slash) { *slash = 0; ensure_dir(dir); }
    FILE *f = fopen(script_path, "wb");
    if (!f) return 0;
    size_t written = fwrite(SCRIPT_BYTES, 1, SCRIPT_LEN, f);
    fclose(f);
    return written == SCRIPT_LEN;
}

/* Проверяет, что кандидат — настоящий рабочий Python, а не заглушка WindowsApps
   (Microsoft Store stub: файл есть, но мгновенно завершается/открывает Store)
   и не "py launcher без установленного Python" (ошибка "No installed Python found"). */
static int pause_console(void) {
    printf("\nPress any key to close . . . ");
    fflush(stdout);
    return _getch();
}

/* Проверка кандидата: запуск через CreateProcess с перехватом stdout (без cmd.exe). */
static int probe_python(const char *prefix) {
    SECURITY_ATTRIBUTES sa;
    HANDLE read_end = NULL, write_end = NULL;
    char cmdline[4096];
    char buf[256] = {0};
    sa.nLength = sizeof(sa);
    sa.lpSecurityDescriptor = NULL;
    sa.bInheritHandle = TRUE;
    if (!CreatePipe(&read_end, &write_end, &sa, 0)) return 0;
    SetHandleInformation(read_end, HANDLE_FLAG_INHERIT, 0);
    STARTUPINFOA si;
    PROCESS_INFORMATION pi;
    memset(&si, 0, sizeof(si));
    si.cb = sizeof(si);
    si.dwFlags = STARTF_USESTDHANDLES;
    si.hStdInput = GetStdHandle(STD_INPUT_HANDLE);
    si.hStdOutput = write_end;
    si.hStdError = write_end;
    snprintf(cmdline, sizeof(cmdline), "%s --version", prefix);
    char *copy = (char *)malloc(strlen(cmdline) + 1);
    if (!copy) { CloseHandle(read_end); CloseHandle(write_end); return 0; }
    strcpy(copy, cmdline);
    BOOL ok = CreateProcessA(NULL, copy, NULL, NULL, TRUE, 0, NULL, NULL, &si, &pi);
    free(copy);
    CloseHandle(write_end);
    if (!ok) { CloseHandle(read_end); return 0; }
    DWORD got = 0;
    ReadFile(read_end, buf, sizeof(buf) - 1, &got, NULL);
    WaitForSingleObject(pi.hProcess, INFINITE);
    DWORD exit_code = 1;
    GetExitCodeProcess(pi.hProcess, &exit_code);
    CloseHandle(pi.hProcess);
    CloseHandle(pi.hThread);
    CloseHandle(read_end);
    return exit_code == 0 && got >= 6 && strncmp(buf, "Python", 6) == 0;
}

static int try_prefix(const char *candidate, char *prefix, size_t prefix_size) {
    if (probe_python(candidate)) {
        snprintf(prefix, prefix_size, "%s", candidate);
        return 1;
    }
    return 0;
}

static int find_existing_python(const char *base, char *prefix, size_t prefix_size) {
    char path[MAX_PATH * 2];
    char cand[1024];
    DWORD n;

    /* 1) портативный Python рядом с программой (от прошлых запусков) */
    snprintf(path, sizeof(path), "%s\\python\\python.exe", base);
    if (file_exists(path)) {
        snprintf(cand, sizeof(cand), "\"%s\"", path);
        if (try_prefix(cand, prefix, prefix_size)) return 1;
    }

    /* 2) официальный py launcher (только если за ним есть настоящий Python) */
    n = SearchPathA(NULL, "py.exe", NULL, (DWORD)sizeof(path), path, NULL);
    if (n > 0 && n < sizeof(path) && !strstr(path, "WindowsApps")) {
        snprintf(cand, sizeof(cand), "\"%s\" -3", path);
        if (try_prefix(cand, prefix, prefix_size)) return 1;
    }

    /* 3) обычная установка python.org (текущий пользователь и все пользователи) */
    static const int versions[] = {313, 312, 311, 310, 309};
    const char *local = getenv("LOCALAPPDATA");
    for (size_t i = 0; i < sizeof(versions) / sizeof(versions[0]); i++) {
        if (local && *local) {
            snprintf(path, sizeof(path), "%s\\Programs\\Python\\Python%d\\python.exe", local, versions[i]);
            if (file_exists(path)) {
                snprintf(cand, sizeof(cand), "\"%s\"", path);
                if (try_prefix(cand, prefix, prefix_size)) return 1;
            }
        }
        snprintf(path, sizeof(path), "C:\\Python%d\\python.exe", versions[i]);
        if (file_exists(path)) {
            snprintf(cand, sizeof(cand), "\"%s\"", path);
            if (try_prefix(cand, prefix, prefix_size)) return 1;
        }
    }

    /* 4) python.exe в PATH — последним и только настоящий (не Store-заглушка) */
    n = SearchPathA(NULL, "python.exe", NULL, (DWORD)sizeof(path), path, NULL);
    if (n > 0 && n < sizeof(path) && !strstr(path, "WindowsApps")) {
        snprintf(cand, sizeof(cand), "\"%s\"", path);
        if (try_prefix(cand, prefix, prefix_size)) return 1;
    }
    return 0;
}

static int run_command(char *cmdline); /* ниже, через CreateProcess без cmd.exe */

static int install_python(const char *base, char *prefix, size_t prefix_size) {
    char installer[MAX_PATH * 2];
    char cmd[4096];
    ensure_dir(base);
    snprintf(installer, sizeof(installer), "%s\\python-installer.exe", base);
    if (!file_exists(installer)) {
        printf("Python not found. Downloading official Python 3.11.9 from python.org...\n");
        HRESULT hr = URLDownloadToFileA(NULL, PYTHON_INSTALLER_URL, installer, 0, NULL);
        if (hr != S_OK || !file_exists(installer)) {
            printf("Download failed (HRESULT 0x%08lx).\n", (unsigned long)hr);
            return 0;
        }
        printf("Downloaded. Installing for current user (quiet, no admin)...\n");
    }
    snprintf(cmd, sizeof(cmd), "\"%s\" /quiet InstallAllUsers=0 Include_test=0 PrependPath=1", installer);
    { char tmp[1200]; snprintf(tmp, sizeof(tmp), "launching installer: %.1100s", cmd); log_line(tmp); }
    int rc = run_command(cmd);
    log_line("python program finished");
    if (rc != 0) {
        printf("Installer returned code %d.\n", rc);
        return 0;
    }
    return find_existing_python(base, prefix, prefix_size);
}

/* Запуск дочернего процесса напрямую (НЕ через system/cmd.exe):
   cmd.exe ломает командную строку с двумя путями в кавычках
   ("py.exe" -3 "C:\Users\<кириллица>\...py") -> "Синтаксическая ошибка в имени файла...". */
static int run_command(char *cmdline) {
    char *copy = (char *)malloc(strlen(cmdline) + 1);
    if (!copy) return -1;
    strcpy(copy, cmdline);
    STARTUPINFOA si;
    PROCESS_INFORMATION pi;
    memset(&si, 0, sizeof(si));
    si.cb = sizeof(si);
    si.dwFlags = STARTF_USESTDHANDLES;
    si.hStdInput = GetStdHandle(STD_INPUT_HANDLE);
    si.hStdOutput = GetStdHandle(STD_OUTPUT_HANDLE);
    si.hStdError = GetStdHandle(STD_ERROR_HANDLE);
    if (!CreateProcessA(NULL, copy, NULL, NULL, TRUE, 0, NULL, NULL, &si, &pi)) {
        printf("CreateProcess failed, error %lu\n", (unsigned long)GetLastError());
        free(copy);
        return -1;
    }
    free(copy);
    WaitForSingleObject(pi.hProcess, INFINITE);
    DWORD exit_code = 1;
    GetExitCodeProcess(pi.hProcess, &exit_code);
    CloseHandle(pi.hProcess);
    CloseHandle(pi.hThread);
    return (int)exit_code;
}

static int launcher_main(int argc, char **argv) {
    char base[MAX_PATH * 2];
    char script[MAX_PATH * 2];
    char prefix[1024];
    char cmd[16384];
    CoInitializeEx(NULL, COINIT_MULTITHREADED);

    base_dir(base, sizeof(base));
    ensure_dir(base);
    snprintf(script, sizeof(script), "%s\\GRAM-Miner-OneClick.py", base);

    printf("GRAM Miner OneClick launcher v1.0.3\n");
    log_line("launcher start");
    printf("Extracting embedded program to %s\n", script);
    if (!write_embedded_script(script)) {
        printf("ERROR: cannot write program file. Check folder permissions.\n");
        pause_console();
        return 1;
    }

    log_line("embedded script written ok");
    if (!find_existing_python(base, prefix, sizeof(prefix))) {
        if (!install_python(base, prefix, sizeof(prefix))) {
            printf("\nPython was not installed automatically.\n");
            printf("Install Python 3.11+ manually: https://www.python.org/downloads/\n");
            printf("IMPORTANT: tick \"Add python.exe to PATH\" during setup, then run this exe again.\n");
            ShellExecuteA(NULL, "open", "https://www.python.org/downloads/", NULL, NULL, SW_SHOWNORMAL);
            pause_console();
            return 1;
        }
    }
    printf("Using Python: %s\n\n", prefix);
    log_line(prefix);

    int no_pause = 0;
    for (int i = 1; i < argc; i++) {
        if (strcmp(argv[i], "--no-pause") == 0) no_pause = 1;
    }
    snprintf(cmd, sizeof(cmd), "%s \"%s\"", prefix, script);
    for (int i = 1; i < argc; i++) {
        if (strcmp(argv[i], "--no-pause") == 0) continue; /* служебный флаг лаунчера, не программы */
        strncat(cmd, " \"", sizeof(cmd) - strlen(cmd) - 1);
        strncat(cmd, argv[i], sizeof(cmd) - strlen(cmd) - 1);
        strncat(cmd, "\"", sizeof(cmd) - strlen(cmd) - 1);
    }
    { char tmp[1200]; snprintf(tmp, sizeof(tmp), "launching python program: %.1100s", cmd); log_line(tmp); }
    int rc = run_command(cmd);
    log_line("python program finished");
    if (rc != 0) {
        printf("\nProgram exited with code %d.\n", rc);
        printf("Screenshot this window if it happens again and send it.\n");
    }
    /* При двойном клике консоль иначе закрывается сразу — ошибка не видна.
       Пауза оставляет окно открытым; автоматике — флаг --no-pause. */
    if (!no_pause) pause_console();
    return rc == -1 ? 1 : rc;
}

int main(int argc, char **argv) {
    init_log();
    log_line("=== launcher process start ===");
    SetUnhandledExceptionFilter(unhandled_filter);
    int rc = launcher_main(argc, argv);
    char tmp[256];
    snprintf(tmp, sizeof(tmp), "launcher exit code %d", rc);
    log_line(tmp);
    if (rc != 0) {
        char msg[1024];
        snprintf(msg, sizeof(msg),
            "GRAM Miner exited with code %d.\n\n"
            "Details are written to:\n%s\n\n"
            "Send a screenshot of this window (or open that log with Notepad).",
            rc, g_log_path[0] ? g_log_path : "(log unavailable)");
        MessageBoxA(NULL, msg, "GRAM Miner OneClick", MB_OK | MB_ICONERROR);
    }
    return rc;
}
