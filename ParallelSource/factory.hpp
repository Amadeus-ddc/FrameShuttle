// SPDX-License-Identifier: GPL-3.0-or-later
// Supports only the local 5.3 factory-module manifest produced by PrepareRuntime.
// Any mismatch disables use of the bytecode directory. Rechecked independently in Python.
#pragma once
#include "platform.hpp"
struct SHA {
  BCRYPT_ALG_HANDLE h = nullptr;
  SHA() {
    need(!BCryptOpenAlgorithmProvider(&h, BCRYPT_SHA256_ALGORITHM, nullptr, 0),
         "SHA256 unavailable");
  }
  ~SHA() {
    if (h)
      BCryptCloseAlgorithmProvider(h, 0);
  }
  W operator()(const S &data) const {
    std::array<uint8_t, 32> d{};
    need(!BCryptHash(h, nullptr, 0, reinterpret_cast<PUCHAR>(const_cast<char *>(data.data())),
                     ULONG(data.size()), d.data(), ULONG(d.size())),
         "SHA256 failed");
    return hex(d.data(), d.size());
  }
};
static S bytes(const Path &p, U limit, U expected = UINT64_MAX, U stamp = 0) {
  Handle f(CreateFileW(p.c_str(), GENERIC_READ, FILE_SHARE_READ, nullptr, OPEN_EXISTING,
                       FILE_ATTRIBUTE_NORMAL | FILE_FLAG_OPEN_REPARSE_POINT, nullptr));
  BY_HANDLE_FILE_INFORMATION info{};
  need(f && GetFileInformationByHandle(f.h, &info) &&
           !(info.dwFileAttributes & (FILE_ATTRIBUTE_DIRECTORY | FILE_ATTRIBUTE_REPARSE_POINT)),
       "unexpected file");
  U n = (U(info.nFileSizeHigh) << 32) | info.nFileSizeLow;
  need(n <= limit && (expected == UINT64_MAX || expected == n) &&
           (!stamp || stamp == nanos(info.ftLastWriteTime)),
       "changed file");
  S out(size_t(n), '\0');
  DWORD done{};
  need(ReadFile(f.h, out.data(), DWORD(n), &done, nullptr) && done == n, "read failed");
  return out;
}
// This reader recognizes the exact schema and order. Unrecognized JSON forms are not used.
struct Reader {
  const S &raw;
  size_t i = 0;
  char peek() {
    while (i < raw.size() && std::strchr(" \t\r\n", raw[i]) && raw[i])
      i++;
    return i < raw.size() ? raw[i] : 0;
  }
  void token(char c) {
    need(peek() == c, "unexpected manifest token");
    i++;
  }
  W str() {
    token('"');
    S s;
    while (i < raw.size()) {
      char ch = raw[i++];
      if (ch == '"')
        return decode(s);
      if (ch == '\\') {
        need(i < raw.size() && (raw[i] == '"' || raw[i] == '/' || raw[i] == '\\'),
             "unknown escape");
        ch = raw[i++];
      }
      need((unsigned char)ch >= 32, "invalid string");
      s += ch;
    }
    throw std::runtime_error("unterminated manifest");
  }
  void key(const wchar_t *k) {
    need(str() == k, "unknown key");
    token(':');
  }
  void next(const wchar_t *k) {
    token(',');
    key(k);
  }
  U count() {
    peek();
    size_t pos = i;
    while (i < raw.size() && raw[i] >= '0' && raw[i] <= '9')
      ++i;
    need(i > pos && i - pos <= 19 && (i == pos + 1 || raw[pos] != '0'), "expected integer");
    return std::stoull(raw.substr(pos, i - pos));
  }
  void end() {
    token('}');
    peek();
    need(i == raw.size(), "manifest suffix");
  }
};
static bool digits(const W &s, size_t n) {
  return s.size() == n && s.find_first_not_of(L"0123456789abcdef") == W::npos;
}
struct CheckFile {
  Path file;
  W digest;
  U bytes, stamp;
};
static void inventory(const Path &folder, W names, std::set<W> &expected, int depth = 0) {
  need(depth < 35, "directory depth");
  for (auto &d : fs::directory_iterator(folder)) {
    const Path &sub = d.path();
    auto name = names + sub.filename().wstring();
    DWORD a = GetFileAttributesW(sub.c_str());
    need(a != INVALID_FILE_ATTRIBUTES && !(a & FILE_ATTRIBUTE_REPARSE_POINT), "redirection");
    if (a & FILE_ATTRIBUTE_DIRECTORY)
      inventory(sub, name + L"\\", expected, depth + 1);
    else
      need(expected.erase(name) == 1, "unregistered factory file");
  }
}
static Path cache(const Path &root, const Path &blender) {
  auto folder = simple(root / L"state", true);
  auto body = bytes(folder / L"bytecode.json", 32768);
  Reader a{body};
  a.token('{');
  a.key(L"key");
  auto k = a.str();
  a.next(L"manifest");
  auto sig = a.str();
  need(digits(k, 32) && digits(sig, 64), "bad key");
  a.next(L"application");
  need(a.str() == blender.wstring(), "different application");
  a.next(L"stamp");
  U stamp = a.count();
  WIN32_FILE_ATTRIBUTE_DATA attr{};
  need(GetFileAttributesExW(blender.c_str(), GetFileExInfoStandard, &attr) &&
           nanos(attr.ftLastWriteTime) == stamp,
       "changed application");
  a.next(L"count");
  U n = a.count();
  need(n > 0 && n <= 4096, "unexpected module count");
  a.next(L"elapsed_s");
  a.peek();
  size_t b = a.i;
  while (a.i < body.size() && std::strchr("0123456789eE.+-", body[a.i]) && body[a.i])
    ++a.i;
  S s = body.substr(b, a.i - b);
  size_t tail = 0;
  double value = std::stod(s, &tail);
  need(tail == s.size() && std::isfinite(value) && value >= 0, "invalid duration");
  a.end();
  Path base = folder / L"startup";
  auto prefix = simple(base / k, true);
  auto all = bytes(prefix / L"installed.json", 16 << 20);
  SHA hasher;
  need(hasher(all) == sig, "broken manifest");
  auto runtime = blender.parent_path() / L"5.3";
  Reader j{all};
  j.token('{');
  j.key(L"python");
  j.str();
  j.next(L"interpreter");
  need(j.str() == (runtime / L"python" / L"bin" / L"python.exe").wstring(), "interpreter");
  j.next(L"cache_tag");
  need(j.str() == L"cpython-313", "unrecognized cache");
  j.next(L"files");
  j.token('{');
  std::vector<CheckFile> jobs;
  std::set<W> names{L"installed.json"};
  std::set<Path> parents;
  for (U i = 0; i < n; i++) {
    if (i)
      j.token(',');
    W key = j.str();
    j.token(':');
    j.token('[');
    W src = j.str();
    j.token(',');
    auto pycHash = j.str();
    j.token(',');
    U tm = j.count();
    j.token(',');
    U size = j.count();
    j.token(',');
    auto sourceHash = j.str();
    j.token(']');
    need(digits(pycHash, 64) && digits(sourceHash, 64) && tm > 0 && size <= (64 << 20),
         "bad module record");
    auto p = full(src);
    need(p.wstring() == src && p.extension() == L".py", "redirected source path");
    auto rel = p.lexically_relative(runtime);
    need(!rel.empty() && (*rel.begin() == L"python" || *rel.begin() == L"scripts"),
         "not a factory module");
    need(key == src.substr(3, src.size() - 6) + L".cpython-313.pyc" && names.insert(key).second,
         "module mapping");
    for (Path dir = p.parent_path(); dir.has_relative_path(); dir = dir.parent_path())
      if (!parents.insert(dir).second)
        break;
    jobs.push_back({p, sourceHash, size, tm});
    jobs.push_back({prefix / key, pycHash, UINT64_MAX, 0});
  }
  j.token('}');
  j.end();
  for (auto &dir : parents)
    need(regular(dir, true), "redirected source parent");
  inventory(prefix, L"", names);
  need(names.empty(), "absent factory file");
  std::atomic<size_t> cursor{0};
  std::atomic<bool> ok{true};
  auto worker = [&]() {
    try {
      while (ok.load()) {
        size_t i = cursor++;
        if (i >= jobs.size())
          break;
        const auto &f = jobs[i];
        if (hasher(bytes(f.file, 64 << 20, f.bytes, f.stamp)) != f.digest)
          ok = false;
      }
    } catch (...) {
      ok = false;
    }
  };
  std::vector<std::thread> pool;
  pool.reserve(3);
  try {
    for (int i = 0; i < 3; i++)
      pool.emplace_back(worker);
  } catch (...) {
    ok = false;
  }
  worker();
  for (auto &t : pool)
    t.join();
  need(ok, "changed factory module");
  return prefix;
}
