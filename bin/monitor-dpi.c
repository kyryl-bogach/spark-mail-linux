/* Give each monitor its own DPI. Wine's X11 driver reports one DPI for every
   monitor, although Wine stores the value per display source. Wine also never
   sends WM_DPICHANGED, so Chromium keeps its scale when a window changes monitor.
   Each argument is X,Y=DPI, where X,Y is the monitor position on the X11 screen.
   The prefix runs only Spark, so every Chromium frame belongs to Spark. */
#include <windows.h>
#include <stdio.h>
#include <string.h>
#include <strings.h>

#define MACHINE "\\Registry\\Machine\\"
#define CURRENT "System\\CurrentControlSet\\"

/* Return 1 after a change, 0 if the value is current, and -1 on failure. */
static int set_dpi(const char *device_key, DWORD dpi)
{
    char path[512];
    DWORD current = 0, size = sizeof(current);
    LSTATUS status;
    HKEY key;

    if (strncasecmp(device_key, MACHINE CURRENT, strlen(MACHINE CURRENT))) return -1;
    /* Wine keeps the live source settings under the current hardware profile. */
    if (snprintf(path, sizeof(path), CURRENT "Hardware Profiles\\Current\\%s",
                 device_key + strlen(MACHINE)) >= (int)sizeof(path)) return -1;
    if (RegOpenKeyExA(HKEY_LOCAL_MACHINE, path, 0, KEY_READ | KEY_WRITE, &key)) return -1;
    status = RegQueryValueExA(key, "Dpi", NULL, NULL, (BYTE *)&current, &size);
    if (!status && current != dpi)
        status = RegSetValueExA(key, "Dpi", 0, REG_DWORD, (const BYTE *)&dpi, sizeof(dpi));
    RegCloseKey(key);
    if (status) return -1;
    return current != dpi;
}

/* Wine processes read the sources again only if this key is newer than their cache. */
static BOOL touch_sources(void)
{
    static const char name[] = "SparkMonitorDpi";
    LSTATUS status;
    HKEY key;

    if (RegOpenKeyExA(HKEY_LOCAL_MACHINE, "HARDWARE\\DEVICEMAP\\VIDEO", 0, KEY_WRITE, &key)) return FALSE;
    status = RegSetValueExA(key, name, 0, REG_SZ, (const BYTE *)"", 1);
    if (!status) status = RegDeleteValueA(key, name);
    RegCloseKey(key);
    return !status;
}

/* A new process loads the values and makes the Wine server announce them. */
static BOOL announce(void)
{
    char command[MAX_PATH + 16], self[MAX_PATH];
    STARTUPINFOA startup = {.cb = sizeof(startup)};
    PROCESS_INFORMATION process;
    DWORD code = 1;

    if (!GetModuleFileNameA(NULL, self, sizeof(self))) return FALSE;
    /* Wine omits the .so suffix. The file without it is a shell wrapper. */
    snprintf(command, sizeof(command), "\"%s.so\" --load", self);
    if (!CreateProcessA(NULL, command, NULL, NULL, FALSE, 0, NULL, NULL, &startup, &process)) return FALSE;
    WaitForSingleObject(process.hProcess, 5000);
    GetExitCodeProcess(process.hProcess, &code);
    CloseHandle(process.hThread);
    CloseHandle(process.hProcess);
    return !code;
}

/* Chromium reads the suggested rectangle from its own address space. */
static BOOL send_dpi(HWND window, UINT dpi)
{
    DWORD pid = 0;
    DWORD_PTR result;
    HANDLE process;
    BOOL sent = FALSE;
    RECT rect, *remote;

    if (!GetWindowRect(window, &rect) || !GetWindowThreadProcessId(window, &pid)) return FALSE;
    if (!(process = OpenProcess(PROCESS_VM_OPERATION | PROCESS_VM_WRITE, FALSE, pid))) return FALSE;
    if ((remote = VirtualAllocEx(process, NULL, sizeof(rect), MEM_COMMIT | MEM_RESERVE, PAGE_READWRITE)))
    {
        if (WriteProcessMemory(process, remote, &rect, sizeof(rect), NULL))
            sent = SendMessageTimeoutA(window, WM_DPICHANGED, MAKEWPARAM(dpi, dpi), (LPARAM)remote,
                                       SMTO_ABORTIFHUNG, 3000, &result) != 0;
        /* After a timeout Spark can still read the rectangle. Leave the page allocated. */
        if (sent) VirtualFreeEx(process, remote, 0, MEM_RELEASE);
    }
    CloseHandle(process);
    return sent;
}

static BOOL CALLBACK update_window(HWND window, LPARAM unused)
{
    static const char sent[] = "SparkMonitorDpi";
    char name[32];
    UINT dpi;
    (void)unused;
    if (!GetClassNameA(window, name, sizeof(name)) || strcmp(name, "Chrome_WidgetWin_1")) return TRUE;
    dpi = GetDpiForWindow(window);
    if (!dpi || (UINT_PTR)GetPropA(window, sent) == dpi) return TRUE;
    if (send_dpi(window, dpi)) SetPropA(window, sent, (HANDLE)(UINT_PTR)dpi);
    return TRUE;
}

int main(int argc, char **argv)
{
    BOOL changed = FALSE;
    int arg;

    if (argc == 2 && !strcmp(argv[1], "--load")) return GetSystemMetrics(SM_CMONITORS) ? 0 : 1;
    if (argc < 2) return 2;
    SetProcessDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2);
    for (arg = 1; arg < argc; arg++)
    {
        DISPLAY_DEVICEA device = {.cb = sizeof(device)};
        BOOL found = FALSE;
        unsigned int dpi;
        DWORD i;
        int x, y;

        if (sscanf(argv[arg], "%d,%d=%u", &x, &y, &dpi) != 3 || dpi < 48 || dpi > 960) return 2;
        for (i = 0; !found && EnumDisplayDevicesA(NULL, i, &device, 0); i++)
        {
            DEVMODEA mode = {.dmSize = sizeof(mode)};
            int result;

            if (!(device.StateFlags & DISPLAY_DEVICE_ATTACHED_TO_DESKTOP)) continue;
            if (!EnumDisplaySettingsExA(device.DeviceName, ENUM_CURRENT_SETTINGS, &mode, 0)) continue;
            if (mode.dmPosition.x != x || mode.dmPosition.y != y) continue;
            if ((result = set_dpi(device.DeviceKey, dpi)) < 0) return 1;
            changed |= result;
            found = TRUE;
        }
        if (!found) return 1;
    }
    if (changed)
    {
        if (!touch_sources() || !announce()) return 1;
        /* Chromium reads the monitors again only after this message. */
        SendMessageTimeoutA(HWND_BROADCAST, WM_DISPLAYCHANGE, 32,
                            MAKELPARAM(GetSystemMetrics(SM_CXSCREEN), GetSystemMetrics(SM_CYSCREEN)),
                            SMTO_ABORTIFHUNG, 3000, NULL);
    }
    /* Wine learns the new position of a moved window from X11 after a short delay. */
    for (arg = 0; arg < 10; arg++)
    {
        EnumWindows(update_window, 0);
        Sleep(100);
    }
    return 0;
}
