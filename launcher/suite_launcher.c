/* Lancador nativo da Suite (Windows).

   Abre uma janela na hora com o texto "A Suite esta abrindo" e so depois
   inicia o .exe da Suite. A janela fecha quando a janela da Suite fica
   visivel.

   O texto nao tem acento de proposito. Nao e splash do PyInstaller.
   Entrada: WinMain. Nao compilar com -DUNICODE nem -municode.
*/

#define _WIN32_WINNT 0x0601
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <shellapi.h>
#include <tlhelp32.h>
#include <winver.h>

#define POLL_MS 100
#define EXIT_GRACE_MS 5000
#define GIVE_UP_MS 180000
#define PID_CAP 128
#define PATH_CAP 1024

static const wchar_t *k_opening = L"A Suite esta abrindo";
static const wchar_t *k_missing = L"Nao achei o .exe da Suite.";
static const wchar_t *k_many = L"Ha mais de um .exe nesta pasta. Informe o caminho.";
static const wchar_t *k_fail = L"Nao foi possivel abrir a Suite.";

static HWND g_hwnd;
static HFONT g_font;
static const wchar_t *g_text;
static HANDLE g_process;
static DWORD g_pid;
static DWORD g_started_tick;
static int g_saw_exit;
static DWORD g_exit_tick;
static HWND g_focus;
static wchar_t g_title[512];

static int wlen(const wchar_t *s) {
    int n = 0;
    while (s[n]) {
        n++;
    }
    return n;
}

static int wcopy(wchar_t *dst, int cap, const wchar_t *src) {
    int i = 0;
    if (cap <= 0) {
        return 0;
    }
    while (src[i] && i + 1 < cap) {
        dst[i] = src[i];
        i++;
    }
    dst[i] = 0;
    return src[i] == 0;
}

static int wcat(wchar_t *dst, int cap, const wchar_t *src) {
    int n = wlen(dst);
    if (n >= cap) {
        return 0;
    }
    return wcopy(dst + n, cap - n, src);
}

static int eq_i(const wchar_t *a, const wchar_t *b) {
    return CompareStringW(LOCALE_INVARIANT, NORM_IGNORECASE, a, -1, b, -1) == CSTR_EQUAL;
}

static int contains_i(const wchar_t *hay, const wchar_t *needle) {
    int i;
    for (i = 0; hay[i]; i++) {
        int j = 0;
        while (needle[j] && hay[i + j]) {
            wchar_t a = hay[i + j];
            wchar_t b = needle[j];
            if (a >= L'a' && a <= L'z') {
                a = (wchar_t)(a - 32);
            }
            if (b >= L'a' && b <= L'z') {
                b = (wchar_t)(b - 32);
            }
            if (a != b) {
                break;
            }
            j++;
        }
        if (!needle[j]) {
            return 1;
        }
    }
    return 0;
}

static int dirname_of(const wchar_t *path, wchar_t *out, int cap) {
    int n;
    int cut = -1;
    int i;
    if (!wcopy(out, cap, path)) {
        return 0;
    }
    n = wlen(out);
    for (i = 0; i < n; i++) {
        if (out[i] == L'\\' || out[i] == L'/') {
            cut = i;
        }
    }
    if (cut < 0) {
        return wcopy(out, cap, L".");
    }
    if (cut == 2 && out[1] == L':') {
        out[3] = 0;
        return 1;
    }
    if (cut == 0) {
        out[1] = 0;
        return 1;
    }
    out[cut] = 0;
    return 1;
}

static int path_join(wchar_t *out, int cap, const wchar_t *dir, const wchar_t *name) {
    int n;
    if (!wcopy(out, cap, dir)) {
        return 0;
    }
    n = wlen(out);
    if (n > 0 && out[n - 1] != L'\\' && out[n - 1] != L'/') {
        if (!wcat(out, cap, L"\\")) {
            return 0;
        }
    }
    return wcat(out, cap, name);
}

static int same_file(const wchar_t *a, const wchar_t *b) {
    wchar_t fa[PATH_CAP];
    wchar_t fb[PATH_CAP];
    DWORD na = GetFullPathNameW(a, PATH_CAP, fa, NULL);
    DWORD nb = GetFullPathNameW(b, PATH_CAP, fb, NULL);
    if (!na || !nb || na >= PATH_CAP || nb >= PATH_CAP) {
        return eq_i(a, b);
    }
    return eq_i(fa, fb);
}

static int file_exists(const wchar_t *path) {
    DWORD attr = GetFileAttributesW(path);
    return attr != INVALID_FILE_ATTRIBUTES && (attr & FILE_ATTRIBUTE_DIRECTORY) == 0;
}

static int same_text(const wchar_t *a, const wchar_t *b) {
    int i = 0;
    while (a[i] == b[i]) {
        if (!a[i]) {
            return 1;
        }
        i++;
    }
    return 0;
}

static void hex4_append(wchar_t *dst, int cap, unsigned value) {
    wchar_t tmp[5];
    const wchar_t *digits = L"0123456789abcdef";
    tmp[0] = digits[(value >> 12) & 0xF];
    tmp[1] = digits[(value >> 8) & 0xF];
    tmp[2] = digits[(value >> 4) & 0xF];
    tmp[3] = digits[value & 0xF];
    tmp[4] = 0;
    wcat(dst, cap, tmp);
}

/* ProductName do .exe (o mesmo app.name que vira titulo da janela no pack). */
static int read_product_name(const wchar_t *path, wchar_t *out, int cap) {
    DWORD unused = 0;
    DWORD bytes = GetFileVersionInfoSizeW(path, &unused);
    void *data;
    struct {
        WORD lang;
        WORD cp;
    } *tr = NULL;
    UINT n = 0;
    wchar_t key[80];
    wchar_t *value = NULL;
    UINT vlen = 0;
    int ok = 0;
    if (!bytes) {
        return 0;
    }
    data = HeapAlloc(GetProcessHeap(), 0, bytes);
    if (!data) {
        return 0;
    }
    if (!GetFileVersionInfoW(path, 0, bytes, data)) {
        HeapFree(GetProcessHeap(), 0, data);
        return 0;
    }
    if (VerQueryValueW(data, L"\\VarFileInfo\\Translation", (void *)&tr, &n) && tr && n >= sizeof *tr) {
        wcopy(key, 80, L"\\StringFileInfo\\");
        hex4_append(key, 80, tr[0].lang);
        hex4_append(key, 80, tr[0].cp);
        wcat(key, 80, L"\\ProductName");
        if (VerQueryValueW(data, key, (void *)&value, &vlen) && value && value[0]) {
            ok = wcopy(out, cap, value);
        }
    }
    HeapFree(GetProcessHeap(), 0, data);
    return ok;
}

/* 0 = sem argumento, 1 = caminho copiado, -1 = argumento invalido. */
static int target_from_argv(wchar_t *out, int cap) {
    int argc = 0;
    int status = 0;
    wchar_t **argv = CommandLineToArgvW(GetCommandLineW(), &argc);
    if (!argv) {
        return 0;
    }
    if (argc >= 2 && argv[1][0]) {
        DWORD n = GetFullPathNameW(argv[1], cap, out, NULL);
        status = (n > 0 && n < (DWORD)cap) ? 1 : -1;
    }
    LocalFree(argv);
    return status;
}

static int find_sibling_exe(const wchar_t *self, wchar_t *out, int cap, int *too_many) {
    wchar_t dir[PATH_CAP];
    wchar_t pattern[PATH_CAP + 8];
    WIN32_FIND_DATAW fd;
    HANDLE found;
    int count = 0;

    *too_many = 0;
    if (!dirname_of(self, dir, PATH_CAP)) {
        return 0;
    }
    if (!wcopy(pattern, PATH_CAP + 8, dir) || !wcat(pattern, PATH_CAP + 8, L"\\*.exe")) {
        return 0;
    }
    found = FindFirstFileW(pattern, &fd);
    if (found == INVALID_HANDLE_VALUE) {
        return 0;
    }
    do {
        wchar_t full[PATH_CAP];
        if (fd.dwFileAttributes & FILE_ATTRIBUTE_DIRECTORY) {
            continue;
        }
        if (!path_join(full, PATH_CAP, dir, fd.cFileName)) {
            continue;
        }
        if (same_file(full, self)) {
            continue;
        }
        count++;
        if (count == 1) {
            wcopy(out, cap, full);
        }
    } while (FindNextFileW(found, &fd));
    FindClose(found);
    if (count == 1) {
        return 1;
    }
    if (count > 1) {
        *too_many = 1;
    }
    return 0;
}

static int resolve_target(wchar_t *target, int cap, const wchar_t **error) {
    wchar_t self[PATH_CAP];
    DWORD n;
    int arg;
    int too_many = 0;

    n = GetModuleFileNameW(NULL, self, PATH_CAP);
    if (!n || n >= PATH_CAP) {
        *error = k_fail;
        return 0;
    }
    arg = target_from_argv(target, cap);
    if (arg < 0) {
        *error = k_fail;
        return 0;
    }
    if (arg == 0) {
        if (!find_sibling_exe(self, target, cap, &too_many)) {
            *error = too_many ? k_many : k_missing;
            return 0;
        }
    }
    if (!file_exists(target) || same_file(target, self)) {
        *error = file_exists(target) ? k_fail : k_missing;
        return 0;
    }
    return 1;
}

static int start_target(const wchar_t *target) {
    wchar_t cmd[PATH_CAP + 4];
    wchar_t work[PATH_CAP];
    STARTUPINFOW si;
    PROCESS_INFORMATION pi;

    if (!wcopy(cmd, PATH_CAP + 4, L"\"") || !wcat(cmd, PATH_CAP + 4, target) ||
        !wcat(cmd, PATH_CAP + 4, L"\"")) {
        return 0;
    }
    if (!dirname_of(target, work, PATH_CAP)) {
        return 0;
    }
    ZeroMemory(&si, sizeof si);
    ZeroMemory(&pi, sizeof pi);
    si.cb = sizeof si;
    si.dwFlags = STARTF_USESHOWWINDOW;
    si.wShowWindow = SW_SHOWNORMAL;
    if (!CreateProcessW(target, cmd, NULL, NULL, FALSE, 0, NULL, work, &si, &pi)) {
        return 0;
    }
    CloseHandle(pi.hThread);
    g_process = pi.hProcess;
    g_pid = pi.dwProcessId;
    g_started_tick = GetTickCount();
    return 1;
}

typedef struct {
    DWORD pids[PID_CAP];
    int count;
    HWND self;
    HWND titled;
    HWND flutter;
    HWND large;
    int any_flutter;
} Search;

static int pid_in(const Search *s, DWORD pid) {
    int i;
    for (i = 0; i < s->count; i++) {
        if (s->pids[i] == pid) {
            return 1;
        }
    }
    return 0;
}

static void collect_pids(Search *s, DWORD root) {
    int pass;
    s->count = 0;
    if (!root) {
        return;
    }
    s->pids[s->count++] = root;
    for (pass = 0; pass < 16; pass++) {
        HANDLE snap = CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0);
        PROCESSENTRY32W pe;
        int grew = 0;
        if (snap == INVALID_HANDLE_VALUE) {
            return;
        }
        pe.dwSize = sizeof pe;
        if (Process32FirstW(snap, &pe)) {
            do {
                if (pid_in(s, pe.th32ParentProcessID) && !pid_in(s, pe.th32ProcessID) &&
                    s->count < PID_CAP) {
                    s->pids[s->count++] = pe.th32ProcessID;
                    grew = 1;
                }
            } while (Process32NextW(snap, &pe));
        }
        CloseHandle(snap);
        if (!grew) {
            return;
        }
    }
}

static void set_proc(void *dst, FARPROC src) {
    unsigned char *to = (unsigned char *)dst;
    unsigned char *from = (unsigned char *)&src;
    size_t i;
    for (i = 0; i < sizeof src; i++) {
        to[i] = from[i];
    }
}

static int is_cloaked(HWND hwnd) {
    typedef HRESULT(WINAPI * DwmGetWindowAttributeFn)(HWND, DWORD, PVOID, DWORD);
    static DwmGetWindowAttributeFn fn;
    static int ready;
    DWORD cloaked = 0;
    if (!ready) {
        HMODULE mod = LoadLibraryW(L"dwmapi.dll");
        fn = NULL;
        if (mod) {
            set_proc(&fn, GetProcAddress(mod, "DwmGetWindowAttribute"));
        }
        ready = 1;
    }
    if (!fn) {
        return 0;
    }
    if (fn(hwnd, 14, &cloaked, sizeof cloaked) != 0) {
        return 0;
    }
    return cloaked != 0;
}

static int title_matches(HWND hwnd) {
    wchar_t buf[512];
    int n;
    if (!g_title[0]) {
        return 0;
    }
    n = GetWindowTextLengthW(hwnd);
    if (n <= 0 || n >= 512) {
        return 0;
    }
    if (!GetWindowTextW(hwnd, buf, 512)) {
        return 0;
    }
    return same_text(buf, g_title);
}

static int window_big_enough(HWND hwnd, int min_w, int min_h) {
    RECT rect;
    if (!GetWindowRect(hwnd, &rect)) {
        return 0;
    }
    return (rect.right - rect.left) >= min_w && (rect.bottom - rect.top) >= min_h;
}

static BOOL CALLBACK on_enum(HWND hwnd, LPARAM lp) {
    Search *s = (Search *)(LONG_PTR)lp;
    LONG_PTR ex;
    wchar_t cls[256];
    DWORD pid = 0;
    int flutter;

    if (hwnd == s->self || !IsWindowVisible(hwnd) || IsIconic(hwnd) || is_cloaked(hwnd)) {
        return TRUE;
    }
    ex = GetWindowLongPtrW(hwnd, GWL_EXSTYLE);
    if (ex & WS_EX_TOOLWINDOW) {
        return TRUE;
    }
    if (title_matches(hwnd) && window_big_enough(hwnd, 200, 150) && !s->titled) {
        s->titled = hwnd;
    }
    if (!GetClassNameW(hwnd, cls, 256)) {
        return TRUE;
    }
    if (eq_i(cls, L"SuiteLauncherWindow")) {
        return TRUE;
    }
    if (eq_i(cls, L"ConsoleWindowClass") || eq_i(cls, L"PseudoConsoleWindow") ||
        eq_i(cls, L"#32770") || eq_i(cls, L"Chrome_WidgetWin_0") ||
        eq_i(cls, L"Chrome_WidgetWin_1") || eq_i(cls, L"MozillaWindowClass")) {
        return TRUE;
    }
    flutter = contains_i(cls, L"FLUTTER");
    GetWindowThreadProcessId(hwnd, &pid);
    if (s->any_flutter) {
        if (flutter && window_big_enough(hwnd, 200, 150) && !s->flutter) {
            s->flutter = hwnd;
        }
        return TRUE;
    }
    if (!pid_in(s, pid)) {
        return TRUE;
    }
    if (flutter && window_big_enough(hwnd, 200, 150)) {
        if (!s->flutter) {
            s->flutter = hwnd;
        }
    } else if (!flutter && window_big_enough(hwnd, 320, 200)) {
        if (!s->large) {
            s->large = hwnd;
        }
    }
    return TRUE;
}

/* Titulo do ProductName, janela Flutter do processo ou outra janela grande
   dele. any_flutter cobre a Suite que ja estava aberta quando a segunda
   instancia sai e a janela antiga continua. */
static HWND find_suite_window(int any_flutter) {
    Search s;
    ZeroMemory(&s, sizeof s);
    s.self = g_hwnd;
    s.any_flutter = any_flutter;
    if (!any_flutter) {
        collect_pids(&s, g_pid);
    }
    EnumWindows(on_enum, (LPARAM)(LONG_PTR)&s);
    if (s.titled) {
        return s.titled;
    }
    if (s.flutter) {
        return s.flutter;
    }
    return s.large;
}

static int child_exited(void) {
    DWORD code = STILL_ACTIVE;
    if (!g_process || !GetExitCodeProcess(g_process, &code)) {
        return 0;
    }
    return code != STILL_ACTIVE;
}

static int should_close(void) {
    HWND suite = find_suite_window(0);
    if (suite) {
        g_focus = suite;
        return 1;
    }
    if (child_exited()) {
        if (!g_saw_exit) {
            g_saw_exit = 1;
            g_exit_tick = GetTickCount();
        }
        suite = find_suite_window(1);
        if (suite) {
            g_focus = suite;
            return 1;
        }
        return (GetTickCount() - g_exit_tick) > EXIT_GRACE_MS;
    }
    return (GetTickCount() - g_started_tick) > GIVE_UP_MS;
}

static void paint(HWND hwnd) {
    PAINTSTRUCT ps;
    HDC hdc = BeginPaint(hwnd, &ps);
    RECT rc;
    HBRUSH brush;
    HFONT old = NULL;
    GetClientRect(hwnd, &rc);
    brush = CreateSolidBrush(RGB(14, 21, 18));
    FillRect(hdc, &rc, brush);
    DeleteObject(brush);
    SetBkMode(hdc, TRANSPARENT);
    SetTextColor(hdc, RGB(234, 243, 238));
    if (g_font) {
        old = (HFONT)SelectObject(hdc, g_font);
    }
    DrawTextW(hdc, g_text, -1, &rc, DT_CENTER | DT_VCENTER | DT_SINGLELINE | DT_NOPREFIX);
    if (old) {
        SelectObject(hdc, old);
    }
    EndPaint(hwnd, &ps);
}

static void present(HWND hwnd) {
    typedef HRESULT(WINAPI * DwmFlushFn)(void);
    HMODULE mod;
    DwmFlushFn flush = NULL;
    RedrawWindow(hwnd, NULL, NULL, RDW_INVALIDATE | RDW_UPDATENOW);
    mod = LoadLibraryW(L"dwmapi.dll");
    if (!mod) {
        return;
    }
    set_proc(&flush, GetProcAddress(mod, "DwmFlush"));
    if (flush) {
        flush();
    }
}

static LRESULT CALLBACK wnd_proc(HWND hwnd, UINT msg, WPARAM wp, LPARAM lp) {
    switch (msg) {
    case WM_ERASEBKGND:
        return 1;
    case WM_PAINT:
        paint(hwnd);
        return 0;
    case WM_TIMER:
        if (should_close()) {
            KillTimer(hwnd, 1);
            if (g_focus) {
                SetWindowPos(hwnd, HWND_NOTOPMOST, 0, 0, 0, 0,
                              SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE);
                AllowSetForegroundWindow(ASFW_ANY);
                BringWindowToTop(g_focus);
                SetForegroundWindow(g_focus);
            }
            DestroyWindow(hwnd);
        }
        return 0;
    case WM_DESTROY:
        if (g_font) {
            DeleteObject(g_font);
            g_font = NULL;
        }
        if (g_process) {
            CloseHandle(g_process);
            g_process = NULL;
        }
        PostQuitMessage(0);
        return 0;
    default:
        break;
    }
    return DefWindowProcW(hwnd, msg, wp, lp);
}

static int screen_dpi(void) {
    HDC dc = GetDC(NULL);
    int dpi = 96;
    if (dc) {
        dpi = GetDeviceCaps(dc, LOGPIXELSX);
        ReleaseDC(NULL, dc);
    }
    if (dpi < 96) {
        return 96;
    }
    return dpi;
}

int WINAPI WinMain(HINSTANCE instance, HINSTANCE prev, LPSTR cmd, int show) {
    WNDCLASSEXW wc;
    RECT area;
    int dpi;
    int width;
    int height;
    int x;
    int y;
    wchar_t target[PATH_CAP];
    const wchar_t *error = k_fail;
    MSG msg;

    (void)prev;
    (void)cmd;
    (void)show;
    g_text = k_opening;
    SetProcessDPIAware();
    dpi = screen_dpi();

    ZeroMemory(&wc, sizeof wc);
    wc.cbSize = sizeof wc;
    wc.lpfnWndProc = wnd_proc;
    wc.hInstance = instance;
    wc.hCursor = LoadCursorW(NULL, (LPCWSTR)IDC_ARROW);
    wc.hIcon = LoadIconW(NULL, (LPCWSTR)IDI_APPLICATION);
    wc.hbrBackground = CreateSolidBrush(RGB(14, 21, 18));
    wc.lpszClassName = L"SuiteLauncherWindow";
    if (!RegisterClassExW(&wc)) {
        return 1;
    }

    g_font = CreateFontW(-MulDiv(22, dpi, 96), 0, 0, 0, FW_SEMIBOLD, FALSE, FALSE, FALSE,
                          DEFAULT_CHARSET, OUT_DEFAULT_PRECIS, CLIP_DEFAULT_PRECIS,
                          CLEARTYPE_QUALITY, DEFAULT_PITCH | FF_SWISS, L"Segoe UI");
    width = MulDiv(460, dpi, 96);
    height = MulDiv(170, dpi, 96);
    if (!SystemParametersInfoW(SPI_GETWORKAREA, 0, &area, 0)) {
        area.left = 0;
        area.top = 0;
        area.right = GetSystemMetrics(SM_CXSCREEN);
        area.bottom = GetSystemMetrics(SM_CYSCREEN);
    }
    x = area.left + ((area.right - area.left) - width) / 2;
    y = area.top + ((area.bottom - area.top) - height) / 2;
    g_hwnd = CreateWindowExW(WS_EX_TOPMOST | WS_EX_APPWINDOW, wc.lpszClassName, L"Suite",
                              WS_OVERLAPPED | WS_CAPTION | WS_SYSMENU, x, y, width, height,
                              NULL, NULL, instance, NULL);
    if (!g_hwnd) {
        return 1;
    }

    ShowWindow(g_hwnd, SW_SHOW);
    present(g_hwnd);

    if (!resolve_target(target, PATH_CAP, &error)) {
        g_text = error;
        InvalidateRect(g_hwnd, NULL, FALSE);
        UpdateWindow(g_hwnd);
    } else {
        g_title[0] = 0;
        if (!read_product_name(target, g_title, 512)) {
            g_title[0] = 0;
        }
        if (!start_target(target)) {
            g_text = k_fail;
            InvalidateRect(g_hwnd, NULL, FALSE);
            UpdateWindow(g_hwnd);
        } else {
            SetTimer(g_hwnd, 1, POLL_MS, NULL);
        }
    }

    while (GetMessageW(&msg, NULL, 0, 0) > 0) {
        TranslateMessage(&msg);
        DispatchMessageW(&msg);
    }
    return (int)msg.wParam;
}
