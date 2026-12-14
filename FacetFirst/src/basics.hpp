// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once
// Orthographic illustration of opaque triangulated surfaces. Right-handed, Z up.
#define WIN32_LEAN_AND_MEAN
#define NOMINMAX
#include <windows.h>
#include <algorithm>
#include <array>
#include <atomic>
#include <chrono>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <cstdlib>
#include <cmath>
#include <exception>
#include <filesystem>
#include <limits>
#include <mutex>
#include <stdexcept>
#include <string>
#include <thread>
#include <vector>

namespace facet {
using std::max;
using std::min;
using std::size_t;
using std::vector;
namespace fs = std::filesystem;
using Clock = std::chrono::steady_clock;
inline double elapsed(Clock::time_point t) {
  return std::chrono::duration<double, std::milli>(Clock::now() - t).count();
}
inline void ensure(bool ok, const char *message) {
  if (!ok)
    throw std::runtime_error(message);
}
struct File {
  HANDLE h = INVALID_HANDLE_VALUE;
  explicit File(HANDLE handle) : h(handle) {}
  File(const File &) = delete;
  File &operator=(const File &) = delete;
  ~File() {
    if (h != INVALID_HANDLE_VALUE)
      CloseHandle(h);
  }
  bool close() {
    HANDLE old = h;
    h = INVALID_HANDLE_VALUE;
    return CloseHandle(old) != 0;
  }
};
struct Point {
  double x, y, z;
  Point operator+(Point b) const { return {x + b.x, y + b.y, z + b.z}; }
  Point operator-(Point b) const { return {x - b.x, y - b.y, z - b.z}; }
  Point operator*(double s) const { return {x * s, y * s, z * s}; }
  double dot(Point b) const { return x * b.x + y * b.y + z * b.z; }
  Point cross(Point b) const { return {y * b.z - z * b.y, z * b.x - x * b.z, x * b.y - y * b.x}; }
  Point unit() const {
    double d = std::sqrt(dot(*this));
    ensure(std::isfinite(d) && d > 0, "zero or non-finite direction");
    return *this * (1 / d);
  }
};
struct Color {
  int r, g, b;
};
inline int linear(int raw) {
  const double s = raw / 255.;
  return int(std::round(65535. * (s <= .04045 ? s / 12.92 : std::pow((s + .055) / 1.055, 2.4))));
}
inline Color color(unsigned v) { return {linear(v >> 16), linear(v >> 8 & 255), linear(v & 255)}; }
inline Color mix(Color a, Color b, double k) {
  auto f = [&](int x, int y) { return int(x + k * (y - x) + .5); };
  return {f(a.r, b.r), f(a.g, b.g), f(a.b, b.b)};
}
struct Settings {
  int w = 1200, h = 900, n = 8, threads = 8, level = 1;
  double azimuth = 31, elevation = 26, margin = .085;
  bool transparent = false, area = false;
  Color dark = color(0x102438), midtone = color(0x238783), light = color(0xffd88a),
        paper = color(0xf6f4eb);
  Point direction = {-.48, .74, .48};
  fs::path input, output;
};
constexpr int MaxTriangles = 1000000;
struct Face {
  Point a, b, c;
};
inline double argument(const std::wstring &text, double low, double high) {
  wchar_t *last = nullptr;
  const wchar_t *start = text.c_str();
  auto parsed = std::wcstod(start, &last);
  ensure(start != last && !*last && std::isfinite(parsed) && parsed >= low && parsed <= high,
         "invalid numeric option");
  return parsed;
}
inline int whole(const std::wstring &text, int low, int high) {
  double v = argument(text, low, high);
  ensure(std::floor(v) == v, "integer expected");
  return int(v);
}
inline Color swatch(const std::wstring &text) {
  ensure(text.size() == 6 &&
             text.find_first_not_of(L"0123456789abcdefABCDEF") == std::wstring::npos,
         "expected six hex digits RRGGBB");
  return color(std::wcstoul(text.c_str(), nullptr, 16));
}
inline Settings parse(int argc, wchar_t **argv) {
  Settings a;
  ensure(argc >= 2, "specify an input STL");
  a.input = fs::absolute(argv[1]);
  bool grid = false;
  for (int i = 2; i < argc;) {
    std::wstring k = argv[i++];
    auto next = [&]() -> std::wstring {
      ensure(i < argc, "missing option value");
      return argv[i++];
    };
    if (k == L"--out")
      a.output = fs::absolute(next());
    else if (k == L"--size") {
      a.w = whole(next(), 16, 8192);
      a.h = whole(next(), 16, 8192);
    } else if (k == L"--aa") {
      a.n = whole(next(), 1, 256);
      grid = true;
    } else if (k == L"--area")
      a.area = true;
    else if (k == L"--threads")
      a.threads = whole(next(), 1, 16);
    else if (k == L"--compression")
      a.level = whole(next(), 0, 9);
    else if (k == L"--azimuth")
      a.azimuth = argument(next(), -360, 360);
    else if (k == L"--elevation")
      a.elevation = argument(next(), -90, 90);
    else if (k == L"--margin")
      a.margin = argument(next(), 0, .49);
    else if (k == L"--key") {
      a.direction.x = argument(next(), -1.e4, 1.e4);
      a.direction.y = argument(next(), -1.e4, 1.e4);
      a.direction.z = argument(next(), -1.e4, 1.e4);
    } else if (k == L"--shadow")
      a.dark = swatch(next());
    else if (k == L"--mid")
      a.midtone = swatch(next());
    else if (k == L"--light")
      a.light = swatch(next());
    else if (k == L"--paper")
      a.paper = swatch(next());
    else if (k == L"--transparent")
      a.transparent = true;
    else
      throw std::runtime_error("unrecognized option");
  }
  ensure(!(grid && a.area), "choose either a sample grid or analytic area");
  if (a.area)
    a.n = 1;
  a.direction = a.direction.unit();
  ensure(int64_t(a.w) * a.h <= 16777216, "pixel limit is 16777216");
#if defined(FACET_NATIVE_BLEND)
  ensure(!_wcsicmp(a.input.extension().c_str(), L".blend"), "BLEND input required");
#else
  ensure(!_wcsicmp(a.input.extension().c_str(), L".stl"), "STL input required");
#endif
  if (a.output.empty()) {
    auto stem = a.input.stem().wstring() + L"-facet-" + std::to_wstring(GetCurrentProcessId()) +
                L"-" + std::to_wstring(GetTickCount64()) + L".png";
    a.output = a.input.parent_path() / stem;
  }
  ensure(!_wcsicmp(a.output.extension().c_str(), L".png"), "PNG output required");
  for (const auto *path : {&a.input, &a.output}) {
    auto full = path->native();
    ensure(full.size() > 3 && full[1] == L':' && full.find(L':', 2) == std::wstring::npos,
           "use a local drive path");
  }
  ensure(!fs::exists(a.output) && fs::is_directory(a.output.parent_path()),
         "choose a new output name in an existing directory");
  return a;
}
} // namespace facet
