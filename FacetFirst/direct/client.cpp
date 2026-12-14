// SPDX-License-Identifier: GPL-3.0-or-later
// A new client process for every first-call measurement. It performs no warm-up.
#include "FacetFirst.h"
#define WIN32_LEAN_AND_MEAN
#define NOMINMAX
#include <windows.h>
#include <bcrypt.h>
#include <cstdio>
#include <cstring>
#include <cstdint>
#include <cwchar>
#include <string>
#include <vector>
#include <stdexcept>
#include <algorithm>
namespace {
struct Pin {
  HANDLE file = nullptr;
  BCRYPT_ALG_HANDLE provider = nullptr;
  BCRYPT_HASH_HANDLE sha = nullptr;
  ~Pin() {
    if (sha)
      BCryptDestroyHash(sha);
    if (provider)
      BCryptCloseAlgorithmProvider(provider, 0);
    if (file && file != INVALID_HANDLE_VALUE)
      CloseHandle(file);
  }
  Pin() = default;
  Pin(const Pin &) = delete;
  Pin &operator=(const Pin &) = delete;
  bool match(const wchar_t *path) {
    file = CreateFileW(path, GENERIC_READ, FILE_SHARE_READ, nullptr, OPEN_EXISTING,
                       FILE_ATTRIBUTE_NORMAL | FILE_FLAG_OPEN_REPARSE_POINT, nullptr);
    if (file == INVALID_HANDLE_VALUE)
      return false;
    BY_HANDLE_FILE_INFORMATION desc{};
    if (!GetFileInformationByHandle(file, &desc) ||
        (desc.dwFileAttributes & FILE_ATTRIBUTE_REPARSE_POINT) || desc.nFileSizeHigh ||
        desc.nFileSizeLow > 4194304u)
      return false;
    if (BCryptOpenAlgorithmProvider(&provider, BCRYPT_SHA256_ALGORITHM, nullptr, 0) < 0 ||
        BCryptCreateHash(provider, &sha, nullptr, 0, nullptr, 0, 0) < 0)
      return false;
    std::vector<unsigned char> b(65536);
    unsigned char digest[32]{};
    for (;;) {
      DWORD n = 0;
      if (!ReadFile(file, b.data(), DWORD(b.size()), &n, nullptr))
        return false;
      if (!n)
        break;
      if (BCryptHashData(sha, b.data(), n, 0) < 0)
        return false;
    }
    if (BCryptFinishHash(sha, digest, 32, 0) < 0)
      return false;
    const char symbols[] = "0123456789abcdef";
    char actual[65]{};
    for (int i = 0; i < 32; ++i) {
      actual[i * 2] = symbols[digest[i] >> 4];
      actual[i * 2 + 1] = symbols[digest[i] & 15];
    }
    return std::strcmp(actual, FACET_CODE) == 0;
  }
};
struct Handle {
  HMODULE library;
  ~Handle() {
    if (library)
      FreeLibrary(library);
  }
};
long long now() {
  LARGE_INTEGER t;
  if (!QueryPerformanceCounter(&t))
    throw std::runtime_error("clock not available");
  return t.QuadPart;
}
} // namespace
int wmain(int argc, wchar_t **argv) {
  try {
    long long begin = now();
    SetPriorityClass(GetCurrentProcess(), BELOW_NORMAL_PRIORITY_CLASS);
    LARGE_INTEGER hz;
    if (!QueryPerformanceFrequency(&hz))
      return 4;
    if (argc < 4) {
      std::fputs(
          "StartOnce source.stl --out new.png [--area | --aa N] [other FacetPrint options]\n",
          stderr);
      return 1;
    }
    std::vector<wchar_t> file(32768);
    DWORD n = GetModuleFileNameW(nullptr, file.data(), DWORD(file.size()));
    if (!n || n >= file.size())
      return 5;
    std::wstring path(file.data(), n);
    auto pos = path.rfind(L'\\');
    if (pos == std::wstring::npos)
      return 5;
    path.resize(pos + 1);
    path += L"FacetFirst.dll";
    Pin pin;
    if (!pin.match(path.c_str()))
      throw std::runtime_error("could not verify FacetFirst.dll");
    long long hashed = now();
    Handle api{LoadLibraryExW(path.c_str(), nullptr,
                              LOAD_LIBRARY_SEARCH_SYSTEM32 | LOAD_LIBRARY_SEARCH_DLL_LOAD_DIR)};
    if (!api.library)
      throw std::runtime_error("failed to load FacetFirst.dll");
    FacetFirstProc1 fn = nullptr;
    auto raw = GetProcAddress(api.library, "FacetFirst1");
    static_assert(sizeof(raw) == sizeof(fn));
    std::memcpy(&fn, &raw, sizeof(fn));
    if (!fn)
      throw std::runtime_error("FacetFirst1 unavailable");
    FacetReceipt1 data{};
    auto ms = [&](long long dt) { return double(dt) * 1000. / double(hz.QuadPart); };
    long long initialized = now();
    int status = fn(argc, argv, &data, sizeof(data));
    long long closed = now();
    if (status) {
      std::fprintf(stderr, "FACET_ERROR %s\n", data.error);
      return status;
    }
    std::printf(
        "FIRST_CALL "
        "{\"sha256\":\"%s\",\"triangles\":%llu,\"grid\":%u,\"width\":%u,\"height\":%u,\"bytes\":%"
        "llu,"
        "\"verify_ms\":%.7f,\"binding_ms\":%.7f,\"system_ms\":%.7f,\"call_ms\":%.7f,\"read_ms\":%."
        "7f,"
        "\"project_ms\":%.7f,\"visibility_ms\":%.7f,\"compress_ms\":%.7f,\"publish_ms\":%.7f}\n",
        data.sha256, (unsigned long long)data.triangles, data.grid, data.width, data.height,
        (unsigned long long)data.png_bytes, ms(hashed - begin), ms(initialized - hashed),
        ms(closed - begin), ms(closed - initialized), data.load, data.project, data.visibility,
        data.compress, data.publish);
    return 0;
  } catch (const std::exception &e) {
    std::fprintf(stderr, "CLIENT_ERROR %s\n", e.what());
    return 4;
  } catch (...) {
    return 5;
  }
}
