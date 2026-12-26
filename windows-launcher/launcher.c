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
static int probe_python(const char *prefix) {
    char cmd[4096];
    char buf[256] = {0};
    snprintf(cmd, sizeof(cmd), "%s --version", prefix);
    FILE *f = _popen(cmd, "r");
    if (!f) return 0;
    char *line = fgets(buf, sizeof(buf), f);
    int rc = _pclose(f);
    return line && rc == 0 && strncmp(buf, "Python", 6) == 0;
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
    int rc = system(cmd);
    if (rc != 0) {
        printf("Installer returned code %d.\n", rc);
        return 0;
    }
    return find_existing_python(base, prefix, prefix_size);
}

int main(int argc, char **argv) {
    char base[MAX_PATH * 2];
    char script[MAX_PATH * 2];
    char prefix[1024];
    char cmd[16384];
    CoInitializeEx(NULL, COINIT_MULTITHREADED);

    base_dir(base, sizeof(base));
    ensure_dir(base);
    snprintf(script, sizeof(script), "%s\\GRAM-Miner-OneClick.py", base);

    printf("GRAM Miner OneClick launcher\n");
    printf("Extracting embedded program to %s\n", script);
    if (!write_embedded_script(script)) {
        printf("ERROR: cannot write program file. Check folder permissions.\n");
        system("pause");
        return 1;
    }

    if (!find_existing_python(base, prefix, sizeof(prefix))) {
        if (!install_python(base, prefix, sizeof(prefix))) {
            printf("\nPython was not installed automatically.\n");
            printf("Install Python 3.11+ manually: https://www.python.org/downloads/\n");
            printf("IMPORTANT: tick \"Add python.exe to PATH\" during setup, then run this exe again.\n");
            ShellExecuteA(NULL, "open", "https://www.python.org/downloads/", NULL, NULL, SW_SHOWNORMAL);
            system("pause");
            return 1;
        }
    }
    printf("Using Python: %s\n\n", prefix);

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
    int rc = system(cmd);
    if (rc != 0) {
        printf("\nProgram exited with code %d.\n", rc);
        printf("Screenshot this window if it happens again and send it.\n");
    }
    /* При двойном клике консоль иначе закрывается сразу — ошибка не видна.
       Пауза оставляет окно открытым; автоматике — флаг --no-pause. */
    if (!no_pause) system("pause");
    return rc == -1 ? 1 : rc;
}
