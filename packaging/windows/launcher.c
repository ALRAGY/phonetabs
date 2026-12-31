/* PhoneTabs.exe: starts the program with the Python of its own folder. */
#ifndef UNICODE
#define UNICODE
#endif
#include <windows.h>
#include <wchar.h>

#define LONGEST 32768

static wchar_t command[LONGEST], folder[LONGEST];

int WINAPI wWinMain(HINSTANCE instance, HINSTANCE previous, PWSTR arguments, int show) {
    DWORD length = GetModuleFileNameW(NULL, folder, LONGEST);
    wchar_t *slash = length && length < LONGEST ? wcsrchr(folder, L'\\') : NULL;
    if (!slash)
        return 1;
    *slash = 0;
    if (_snwprintf(command, LONGEST - 1, L"\"%ls\\bin\\pythonw.exe\" -I \"%ls\\app\\start.py\" %ls", folder, folder, arguments) < 0)
        return 1;
    STARTUPINFOW startup = {sizeof startup};
    PROCESS_INFORMATION process;
    if (!CreateProcessW(NULL, command, NULL, NULL, FALSE, 0, NULL, NULL, &startup, &process)) {
        MessageBoxW(NULL, L"The folder of PhoneTabs is not complete. Please install it again.", L"PhoneTabs", MB_ICONERROR);
        return 1;
    }
    WaitForSingleObject(process.hProcess, INFINITE);
    DWORD code = 1;
    GetExitCodeProcess(process.hProcess, &code);
    return (int)code;
}
