// SPDX-License-Identifier: GPL-3.0-or-later
// Read-only admission checks. The controller repeats the full workstation checks
// and requires an idle interval before the worker is allowed to open a project.
#pragma once
#include "platform.hpp"
struct GPU {
  struct Mem {
    unsigned version;
    U total, reserved, free, used;
  };
  struct Util {
    unsigned gpu, memory;
  };
  struct Client {
    unsigned pid;
    U bytes;
    unsigned gi, ci;
  };
  static_assert(sizeof(Mem) == 40 && sizeof(Client) == 24);
  HMODULE lib = nullptr;
  void *device = nullptr;
  bool active = false;
  template <class... T> void call(const char *symbol, T... args) {
    auto f = reinterpret_cast<int(__cdecl *)(T...)>(GetProcAddress(lib, symbol));
    idle(f && f(args...) == 0, "GPU status not available");
  }
  void check(const std::map<DWORD, W> &procs, DWORD allow) {
    lib = LoadLibraryExW(L"nvml.dll", nullptr, LOAD_LIBRARY_SEARCH_SYSTEM32);
    idle(lib, "NVML unavailable");
    call("nvmlInit_v2");
    active = true;
    call("nvmlDeviceGetHandleByIndex_v2", 0u, &device);
    Mem m{};
    m.version = sizeof(Mem) | (2u << 24);
    Util u{};
    unsigned temp = 0;
    call("nvmlDeviceGetMemoryInfo_v2", device, &m);
    call("nvmlDeviceGetUtilizationRates", device, &u);
    call("nvmlDeviceGetTemperature", device, 0u, &temp);
    idle(m.free >= 4350ull * 1024 * 1024 && m.total >= m.free && u.gpu <= 25 && temp <= 83,
         "GPU busy");
    unsigned n = 256;
    std::array<Client, 256> v{};
    call("nvmlDeviceGetComputeRunningProcesses_v3", device, &n, v.data());
    idle(n <= v.size(), "unexpected GPU clients");
    for (unsigned i = 0; i < n; i++) {
      auto pid = v[i].pid;
      if (pid == allow)
        continue;
      auto it = procs.find(pid);
      idle(it != procs.end(), "GPU client changed");
      for (auto *match : {L"blender", L"octane", L"redshift", L"vray", L"houdini", L"cycles",
                          L"maya.exe", L"python.exe", L"pythonw.exe", L"ffmpeg.exe", L"bench",
                          L"render", L"cuda", L"unreal", L"optix"})
        idle(it->second.find(match) == W::npos, "another GPU job is active");
    }
  }
  ~GPU() {
    if (active) {
      auto f = reinterpret_cast<int(__cdecl *)()>(GetProcAddress(lib, "nvmlShutdown"));
      if (f)
        f();
    }
    if (lib)
      FreeLibrary(lib);
  }
};
struct Window {
  DWORD pid = 0;
  unsigned count = 0;
  bool valid = true;
  static BOOL CALLBACK title(HWND h, LPARAM user) {
    auto &w = *reinterpret_cast<Window *>(user);
    DWORD p = 0;
    GetWindowThreadProcessId(h, &p);
    if (p == w.pid && IsWindowVisible(h)) {
      wchar_t names[512]{};
      int n = GetWindowTextW(h, names, 512);
      if (n > 0) {
        w.count++;
        w.valid = w.valid && std::wcscmp(names, L"(Unsaved) \u2014 Blender 5.3.1") == 0;
      }
    }
    return TRUE;
  }
};
struct Workstation {
  DWORD pid = 0;
  U start = 0, used = 0;
  DWORD input = 0;
  bool front = false;
  void sample(const Path &blender, bool strict) {
    MEMORYSTATUSEX stat{};
    stat.dwLength = sizeof(stat);
    idle(GlobalMemoryStatusEx(&stat) &&
             std::min(stat.ullAvailPhys, stat.ullAvailPageFile) >= GiB * 9 / 2,
         "memory reserve");
    std::map<DWORD, W> procs;
    Handle all(CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0));
    PROCESSENTRY32W rec{};
    rec.dwSize = sizeof(rec);
    idle(all && Process32FirstW(all.h, &rec), "cannot check processes");
    do {
      W label = lower(rec.szExeFile);
      procs[rec.th32ProcessID] = label;
      idle(label != L"awe-bench.exe", "other benchmark");
      if (label == L"blender.exe") {
        idle(!strict && !pid, "other Blender process");
        pid = rec.th32ProcessID;
      }
    } while (Process32NextW(all.h, &rec));
    idle(GetLastError() == ERROR_NO_MORE_FILES, "process scan failed");
    if (pid) {
      Handle p(OpenProcess(PROCESS_QUERY_INFORMATION, FALSE, pid));
      W name(32768, L'\0');
      DWORD len = DWORD(name.size());
      PROCESS_MEMORY_COUNTERS m{};
      m.cb = sizeof(m);
      FILETIME c{}, e{}, k{}, u{};
      idle(p && QueryFullProcessImageNameW(p.h, 0, name.data(), &len) &&
               GetProcessTimes(p.h, &c, &e, &k, &u) && GetProcessMemoryInfo(p.h, &m, sizeof(m)),
           "cannot verify idle window");
      name.resize(len);
      start = raw(c);
      used = raw(k) + raw(u);
      idle(same(name, blender.wstring()) && m.WorkingSetSize <= 1300ull * 1024 * 1024,
           "Blender working");
      Window w;
      w.pid = pid;
      idle(EnumWindows(Window::title, reinterpret_cast<LPARAM>(&w)) && w.count == 1 && w.valid,
           "a project, dialog or render is open");
      DWORD foreground = 0;
      GetWindowThreadProcessId(GetForegroundWindow(), &foreground);
      front = foreground == pid;
      LASTINPUTINFO last{sizeof(LASTINPUTINFO), 0};
      idle(GetLastInputInfo(&last), "input status");
      input = last.dwTime;
    }
    GPU g;
    g.check(procs, pid);
  }
};
