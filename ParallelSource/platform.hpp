// SPDX-License-Identifier: GPL-3.0-or-later
// Local Win64 first-frame launcher. All paths are wide strings. Never attach to a running Blender.
#pragma once
#define NOMINMAX
#define WIN32_LEAN_AND_MEAN
#define _WIN32_WINNT 0x0A00
#include <windows.h>
#include <bcrypt.h>
#include <tlhelp32.h>
#include <psapi.h>
#include <algorithm>
#include <array>
#include <atomic>
#include <cstdio>
#include <cstring>
#include <cstdint>
#include <exception>
#include <filesystem>
#include <map>
#include <set>
#include <string>
#include <thread>
#include <vector>
#include <utility>
#include <stdexcept>
#include <cmath>
#include <cwchar>
namespace fs = std::filesystem;
using Path = fs::path;
using W = std::wstring;
using S = std::string;
using U = uint64_t;
constexpr U GiB = 1ull << 30;
struct Busy : std::runtime_error {
  using runtime_error::runtime_error;
};
static void need(bool ok, const char *msg) {
  if (!ok)
    throw std::runtime_error(msg);
}
static void idle(bool ok, const char *msg) {
  if (!ok)
    throw Busy(msg);
}
static U ticks() {
  LARGE_INTEGER t{};
  QueryPerformanceCounter(&t);
  return t.QuadPart;
}
static U hz() {
  LARGE_INTEGER f{};
  QueryPerformanceFrequency(&f);
  return f.QuadPart;
}
static U raw(FILETIME f) { return (U(f.dwHighDateTime) << 32) | f.dwLowDateTime; }
static U nanos(FILETIME f) {
  U n = raw(f);
  need(n >= 116444736000000000ull && n < 300000000000000000ull, "file time out of range");
  return (n - 116444736000000000ull) * 100;
}
static W num(U v) { return std::to_wstring(v); }
static W decode(const S &s) {
  if (s.empty())
    return {};
  int n = MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, s.data(), int(s.size()), nullptr, 0);
  need(n > 0, "expected UTF-8");
  W w(n, L' ');
  need(MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, s.data(), int(s.size()), w.data(), n) ==
               n &&
           w.find(L'\0') == W::npos,
       "bad UTF-8");
  return w;
}
[[maybe_unused]] static S encode(const W &s) {
  if (s.empty())
    return {};
  int n = WideCharToMultiByte(CP_UTF8, WC_ERR_INVALID_CHARS, s.data(), int(s.size()), nullptr, 0,
                              nullptr, nullptr);
  need(n > 0, "expected Unicode");
  S x(n, ' ');
  need(WideCharToMultiByte(CP_UTF8, WC_ERR_INVALID_CHARS, s.data(), int(s.size()), x.data(), n,
                           nullptr, nullptr) == n,
       "bad Unicode");
  return x;
}
struct Handle {
  HANDLE h = nullptr;
  explicit Handle(HANDLE v = nullptr) : h(v) {}
  Handle(const Handle &) = delete;
  Handle(Handle &&x) noexcept : h(std::exchange(x.h, nullptr)) {}
  ~Handle() { close(); }
  void close() {
    if (*this)
      CloseHandle(h);
    h = nullptr;
  }
  explicit operator bool() const { return h && h != INVALID_HANDLE_VALUE; }
};
static W value(const wchar_t *key) {
  DWORD n = GetEnvironmentVariableW(key, nullptr, 0);
  if (!n)
    return {};
  W v(n, L'\0');
  need(GetEnvironmentVariableW(key, v.data(), n) == n - 1, "variable changed");
  v.resize(n - 1);
  return v;
}
static W lower(W s) {
  for (auto &c : s)
    if (c >= L'A' && c <= L'Z')
      c += 32;
  return s;
}
static bool same(const W &a, const W &b) {
  return CompareStringOrdinal(a.c_str(), -1, b.c_str(), -1, TRUE) == CSTR_EQUAL;
}
static W hex(const uint8_t *b, size_t n) {
  W x;
  const wchar_t *s = L"0123456789abcdef";
  x.reserve(n * 2);
  for (size_t i = 0; i < n; i++) {
    x += s[b[i] >> 4];
    x += s[b[i] & 15];
  }
  return x;
}
static Path full(const Path &p) {
  W v(32768, L'\0');
  DWORD n = GetFullPathNameW(p.c_str(), DWORD(v.size()), v.data(), nullptr);
  need(n && n < v.size(), "invalid path");
  v.resize(n);
  need(n >= 3 && v[1] == L':' && v[2] == L'\\' && v.find(L':', 2) == W::npos &&
           v.find_first_of(L"\n\r\"") == W::npos,
       "only local drive paths accepted");
  Path x(v);
  while (!x.has_filename() && x.has_relative_path())
    x = x.parent_path();
  for (auto c : x.relative_path())
    need(!c.empty() && c.native().back() != L' ' && c.native().back() != L'.', "ambiguous path");
  return x;
}
static bool regular(const Path &p, bool dir = false) {
  DWORD a = GetFileAttributesW(p.c_str());
  return a != INVALID_FILE_ATTRIBUTES && !(a & FILE_ATTRIBUTE_REPARSE_POINT) &&
         bool(a & FILE_ATTRIBUTE_DIRECTORY) == dir;
}
static bool present(const Path &p) {
  auto a = GetFileAttributesW(p.c_str());
  if (a != INVALID_FILE_ATTRIBUTES)
    return true;
  auto err = GetLastError();
  return !(err == ERROR_FILE_NOT_FOUND || err == ERROR_PATH_NOT_FOUND);
}
static Path simple(Path p, bool dir = false) {
  p = full(p);
  need(regular(p, dir), "missing file, folder, or redirected path");
  for (Path k = p.parent_path(); k.has_relative_path(); k = k.parent_path())
    need(regular(k, true), "redirected parent");
  return p;
}
static Path module_dir() {
  W s(32768, L' ');
  auto n = GetModuleFileNameW(nullptr, s.data(), DWORD(s.size()));
  need(n && n < s.size(), "launcher path unavailable");
  s.resize(n);
  return simple(s).parent_path();
}
static Path search(const W &name) {
  auto path = value(L"PATH");
  W s(32768, L' ');
  auto n = SearchPathW(path.c_str(), name.c_str(), nullptr, DWORD(s.size()), s.data(), nullptr);
  need(n && n < s.size(), "expected Python, Blender and nvidia-smi on local machine");
  s.resize(n);
  return simple(s);
}
static void reserve_disk(const Path &p) {
  ULARGE_INTEGER n{};
  idle(GetDiskFreeSpaceExW(p.c_str(), &n, nullptr, nullptr), "Unable to verify free space");
  if (n.QuadPart <= 6 * GiB) {
    char note[210]{};
    std::snprintf(note, sizeof(note),
                  "Drive %s has %.2f GiB free. Keep more than 6 GiB free on both the Blender and "
                  "output drives.",
                  p.root_name().string().c_str(), double(n.QuadPart) / GiB);
    throw Busy(note);
  }
}
static void paused(const Path &root) { idle(!present(root / L"PAUSE"), "FrameShuttle paused"); }
static W random_id() {
  std::array<uint8_t, 12> v{};
  need(BCryptGenRandom(nullptr, v.data(), (ULONG)v.size(), BCRYPT_USE_SYSTEM_PREFERRED_RNG) == 0,
       "job entropy unavailable");
  return hex(v.data(), v.size());
}
static Path new_dir(const Path &base) {
  SYSTEMTIME t{};
  GetLocalTime(&t);
  wchar_t b[48];
  std::swprintf(b, 48, L"%04d%02d%02d_%02d%02d%02d_", t.wYear, t.wMonth, t.wDay, t.wHour, t.wMinute,
                t.wSecond);
  auto dir = base / (W(b) + random_id().substr(0, 10));
  need(CreateDirectoryW(dir.c_str(), nullptr), "cannot make job");
  simple(dir, true);
  for (auto s : {L"config", L"data", L"output", L"temp"})
    need(CreateDirectoryW((dir / s).c_str(), nullptr), "cannot initialize job");
  return dir;
}
static W quote(const W &arg) {
  need(arg.find_first_of(L"\"\r\n") == W::npos, "invalid argument");
  W v = L"\"" + arg;
  for (auto it = arg.rbegin(); it != arg.rend() && *it == L'\\'; ++it)
    v += L'\\';
  v += L'"';
  return v;
}
static W arguments(const std::vector<W> &args) {
  W out;
  for (auto &a : args) {
    if (!out.empty())
      out += L' ';
    out += quote(a);
  }
  need(out.size() < 32766, "arguments too long");
  return out;
}
