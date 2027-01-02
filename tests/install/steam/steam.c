/* A stand-in for the Steam client, for tests without the internet and without an account. Nobody can sign in to it.
 *
 * One Windows program that goes by its own file name:
 *   SteamSetup.exe      "installs": puts two copies of itself where the real installer puts Steam
 *   steam.exe           opens the sign-in window and waits; steam.exe -shutdown ends the one that runs
 *   steamwebhelper.exe  the sign-in window itself. The image looks for a window of this program, as with the real Steam
 */
#include <windows.h>
#include <stdio.h>
#include <string.h>

#define FOLDER "C:\\Program Files (x86)\\Steam"
#define CLOSING "PretendSteamCloses"

static LRESULT CALLBACK window(HWND w, UINT message, WPARAM a, LPARAM b) {
  if (message == WM_PAINT) {
    PAINTSTRUCT paint;
    HDC dc = BeginPaint(w, &paint);
    TextOutA(dc, 40, 40, "Sign in to Steam (a stand-in for tests)", 39);
    EndPaint(w, &paint);
    return 0;
  }
  return DefWindowProcA(w, message, a, b);
}

int WINAPI WinMain(HINSTANCE self, HINSTANCE before, LPSTR arguments, int show) {
  char path[MAX_PATH];
  GetModuleFileNameA(NULL, path, sizeof path);
  const char *name = strrchr(path, '\\') ? strrchr(path, '\\') + 1 : path;

  if (!lstrcmpiA(name, "SteamSetup.exe")) {
    CreateDirectoryA(FOLDER, NULL);
    CreateDirectoryA(FOLDER "\\logs", NULL);
    return !(CopyFileA(path, FOLDER "\\steamwebhelper.exe", FALSE) && CopyFileA(path, FOLDER "\\steam.exe", FALSE));
  }
  HANDLE closing = CreateEventA(NULL, TRUE, FALSE, CLOSING);
  if (strstr(arguments, "-shutdown")) return !SetEvent(closing);

  if (!lstrcmpiA(name, "steam.exe")) {
    STARTUPINFOA start = {.cb = sizeof start};
    PROCESS_INFORMATION child;
    char helper[] = FOLDER "\\steamwebhelper.exe";
    if (!CreateProcessA(helper, helper, NULL, NULL, FALSE, 0, NULL, FOLDER, &start, &child)) return 1;
    FILE *log = fopen(FOLDER "\\logs\\steamui_login.txt", "a");
    if (log) { fputs("SetLoginState: WaitingForCredentials\n", log); fclose(log); }
    WaitForSingleObject(closing, INFINITE);
    WaitForSingleObject(child.hProcess, 5000);
    return 0;
  }

  WNDCLASSA look = {.lpfnWndProc = window, .hInstance = self, .lpszClassName = "PretendSteam", .hbrBackground = (HBRUSH)(COLOR_WINDOW + 1)};
  RegisterClassA(&look);
  CreateWindowA("PretendSteam", "Sign in to Steam", WS_OVERLAPPEDWINDOW | WS_VISIBLE, 100, 100, 700, 400, NULL, NULL, self, NULL);
  MSG message;
  while (MsgWaitForMultipleObjects(1, &closing, FALSE, INFINITE, QS_ALLINPUT) != WAIT_OBJECT_0)
    while (PeekMessageA(&message, NULL, 0, 0, PM_REMOVE)) DispatchMessageA(&message);
  return 0;
}
