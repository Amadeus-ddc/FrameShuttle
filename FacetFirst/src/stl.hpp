// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once
#include "basics.hpp"
namespace facet {
inline vector<char> contents(const fs::path &path) {
  File f(CreateFileW(path.c_str(), GENERIC_READ, FILE_SHARE_READ, nullptr, OPEN_EXISTING,
                     FILE_ATTRIBUTE_NORMAL | FILE_FLAG_SEQUENTIAL_SCAN, nullptr));
  ensure(f.h != INVALID_HANDLE_VALUE && GetFileType(f.h) == FILE_TYPE_DISK, "could not open STL");
  LARGE_INTEGER size{};
  ensure(GetFileSizeEx(f.h, &size) && size.QuadPart >= 5 && size.QuadPart <= (128ll << 20),
         "unexpected input size (limit 128 MiB)");
  vector<char> data(size_t(size.QuadPart) + 1, 0);
  DWORD count = 0;
  ensure(ReadFile(f.h, data.data(), DWORD(size.QuadPart), &count, nullptr) &&
             count == size.QuadPart,
         "short input read");
  return data;
}
inline Point checked(float x, float y, float z) {
  ensure(std::isfinite(x) && std::isfinite(y) && std::isfinite(z), "non-finite coordinate");
  return {x, y, z};
}
struct TextReader {
  const char *p;
  const char *last;
  vector<Face> faces;
  static bool sep(char c) { return c == ' ' || c == '\n' || c == '\r' || c == '\t'; }
  void skip() {
    while (p < last && sep(*p))
      ++p;
  }
  void line() {
    while (p < last && *p != '\n' && *p != '\r')
      ++p;
    skip();
  }
  void expect(const char *key) {
    skip();
    for (; *key; ++key, ++p)
      ensure(p < last && (*p | 32) == *key, "malformed ASCII STL");
    ensure(p == last || sep(*p), "missing separator");
  }
  float number() {
    skip();
    const char *start = p;
    ensure(p != last, "expected number");
    bool neg = (*p == '-');
    if (neg || *p == '+')
      ++p;
    uint64_t mant = 0;
    int n = 0, scale = 0;
    auto digits = [&]() {
      while (*p >= '0' && *p <= '9') {
        if (n < 17)
          mant = mant * 10 + unsigned(*p - '0');
        ++p;
        ++n;
      }
    };
    digits();
    if (*p == '.') {
      int before = n;
      ++p;
      digits();
      scale = before - n;
    }
    ensure(n > 0, "expected coordinate");
    if (*p == 'e' || *p == 'E') {
      ++p;
      bool minus = (*p == '-');
      if (minus || *p == '+')
        ++p;
      ensure(*p >= '0' && *p <= '9', "invalid exponent");
      int power = 0;
      for (; *p >= '0' && *p <= '9'; ++p)
        power = min(power * 10 + int(*p - '0'), 10000);
      scale += minus ? -power : power;
    }
    ensure(p - start <= 128 && (p == last || sep(*p)), "bad number in STL");
    static const std::array<double, 46> powers = []() {
      std::array<double, 46> v{};
      v[0] = 1;
      for (size_t i = 1; i < v.size(); ++i)
        v[i] = v[i - 1] * 10;
      return v;
    }();
    if (n > 15 || scale > 22 || scale < -22) {
      char *end = nullptr;
      float f = std::strtof(start, &end);
      ensure(end == p, "invalid real number");
      return f;
    }
    const double d = scale >= 0 ? mant * powers[scale] : mant / powers[-scale];
    return float(neg ? -d : d);
  }
  Point vertex() {
    expect("vertex");
    float x = number();
    float y = number();
    float z = number();
    return checked(x, y, z);
  }
  vector<Face> read() {
    if (last - p >= 3 && std::memcmp(p, "\xef\xbb\xbf", 3) == 0)
      p += 3;
    faces.reserve(min(size_t((last - p) / 160), size_t(MaxTriangles)));
    skip();
    while (p < last) {
      expect("solid");
      line();
      while ((*p | 32) == 'f') {
        expect("facet");
        expect("normal");
        number();
        number();
        number();
        expect("outer");
        expect("loop");
        ensure(faces.size() < MaxTriangles, "face limit reached");
        faces.push_back({vertex(), vertex(), vertex()});
        expect("endloop");
        expect("endfacet");
        skip();
      }
      expect("endsolid");
      line();
    }
    return std::move(faces);
  }
};
inline vector<Face> read_stl(const fs::path &name, bool &binary) {
  const auto data = contents(name);
  const char *start = data.data();
  const auto size = data.size() - 1;
  uint32_t n = 0;
  if (size >= 84)
    std::memcpy(&n, start + 80, sizeof(n));
  binary = size == 84ull + 50ull * n;
  if (binary) {
    ensure(n && n <= MaxTriangles, "empty STL or face limit reached");
    vector<Face> out;
    out.reserve(n);
    for (uint32_t i = 0; i < n; ++i) {
      float v[9];
      std::memcpy(v, start + 84 + 50 * i + 12, 36);
      out.push_back(
          {checked(v[0], v[1], v[2]), checked(v[3], v[4], v[5]), checked(v[6], v[7], v[8])});
    }
    return out;
  }
  ensure(!std::memchr(start, 0, size), "invalid byte count in binary STL");
  auto out = TextReader{start, start + size, {}}.read();
  ensure(!out.empty(), "no faces in ASCII STL");
  return out;
}
} // namespace facet
