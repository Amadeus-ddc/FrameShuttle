// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once
#include "basics.hpp"
#include <zlib.h>
#include <bcrypt.h>
#include "integrate.hpp"
namespace facet {
inline void u32(vector<uint8_t> &v, uint32_t value) {
  for (int offset : {24, 16, 8, 0})
    v.push_back(uint8_t(value >> offset));
}
inline void chunk(vector<uint8_t> &to, const char *name, const vector<uint8_t> &contents) {
  ensure(contents.size() < 0x7ffffffbu, "PNG chunk too large");
  u32(to, uint32_t(contents.size()));
  size_t mark = to.size();
  to.insert(to.end(), name, name + 4);
  to.insert(to.end(), contents.begin(), contents.end());
  u32(to, uint32_t(crc32(0, to.data() + mark, uInt(contents.size() + 4))));
}
struct HashProvider {
  BCRYPT_ALG_HANDLE alg = nullptr;
  BCRYPT_HASH_HANDLE context = nullptr;
  ~HashProvider() {
    if (context)
      BCryptDestroyHash(context);
    if (alg)
      BCryptCloseAlgorithmProvider(alg, 0);
  }
};
inline std::string checksum(const void *bytes, size_t length) {
  ensure(length < 0xffffffffu, "SHA size limit");
  HashProvider h;
  ensure(BCryptOpenAlgorithmProvider(&h.alg, BCRYPT_SHA256_ALGORITHM, nullptr, 0) >= 0,
         "SHA256 provider unavailable");
  UCHAR digest[32]{};
  ensure(BCryptCreateHash(h.alg, &h.context, nullptr, 0, nullptr, 0, 0) >= 0,
         "SHA256 initialization failed");
  ensure(BCryptHashData(h.context, (PUCHAR)bytes, ULONG(length), 0) >= 0, "SHA256 update failed");
  ensure(BCryptFinishHash(h.context, digest, sizeof(digest), 0) >= 0, "SHA256 finalization failed");
  std::string result;
  constexpr char hex[] = "0123456789abcdef";
  for (unsigned b : digest) {
    result += hex[b >> 4];
    result += hex[b & 15];
  }
  return result;
}
struct Coding {
  z_stream z{};
  Coding(int level) {
    ensure(deflateInit2(&z, level, Z_DEFLATED, -15, 8, Z_DEFAULT_STRATEGY) == Z_OK,
           "failed to start PNG encoding");
  }
  ~Coding() { deflateEnd(&z); }
};
struct Encoded {
  vector<uint8_t> data;
  size_t input = 0;
  uLong adler = 1;
};
inline vector<uint8_t> deflate_pixels(const vector<uint8_t> &rgb, const Settings &a,
                                      area::Crew &team) {
  if (a.threads <= 1 || rgb.size() <= 524288) {
    uLong capacity = compressBound(uLong(rgb.size()));
    vector<uint8_t> compressed(capacity);
    ensure(compress2(compressed.data(), &capacity, rgb.data(), uLong(rgb.size()), a.level) == Z_OK,
           "PNG encoding failed");
    compressed.resize(capacity);
    return compressed;
  }
  const int count = min(a.threads, int((rgb.size() + 524287) / 524288));
  vector<Encoded> blocks(count);
  team.run(
      count, count, []() { return 0; },
      [&](int i, int &) {
        Coding worker(a.level);
        auto &z = worker.z;
        auto &block = blocks[i];
        size_t from = rgb.size() * i / count, to = rgb.size() * (i + 1) / count;
        block.input = to - from;
        block.data.resize(deflateBound(&z, uLong(block.input)) + 128);
        z.next_in = const_cast<Bytef *>(rgb.data() + from);
        z.avail_in = uInt(block.input);
        z.next_out = block.data.data();
        z.avail_out = uInt(block.data.size());
        bool final = i == count - 1;
        int status = deflate(&z, final ? Z_FINISH : Z_SYNC_FLUSH);
        ensure(status == (final ? Z_STREAM_END : Z_OK) && z.avail_in == 0 && z.avail_out > 0,
               "PNG segment failure");
        block.adler = adler32(1, rgb.data() + from, uInt(block.input));
        block.data.resize(z.total_out);
      });
  vector<uint8_t> composed = {0x78, 0x01};
  uLong hash = 1;
  size_t total = 6;
  for (const auto &block : blocks)
    total += block.data.size();
  composed.reserve(total);
  for (const auto &b : blocks) {
    hash = adler32_combine(hash, b.adler, z_off_t(b.input));
    composed.insert(composed.end(), b.data.begin(), b.data.end());
  }
  u32(composed, uint32_t(hash));
  return composed;
}
inline vector<uint8_t> png(const Settings &a, const vector<uint8_t> &rgb, area::Crew &team) {
  vector<uint8_t> result = {137, 80, 78, 71, 13, 10, 26, 10}, header;
  u32(header, uint32_t(a.w));
  u32(header, uint32_t(a.h));
  header.insert(header.end(), {8, uint8_t(a.transparent ? 6 : 2), 0, 0, 0});
  chunk(result, "IHDR", header);
  chunk(result, "sRGB", {0});
  auto compressed = deflate_pixels(rgb, a, team);
  chunk(result, "IDAT", compressed);
  chunk(result, "IEND", {});
  return result;
}
inline void publish(const fs::path &out, const vector<uint8_t> &data) {
  auto part = out;
  part += L"." + std::to_wstring(GetCurrentProcessId()) + L"-" + std::to_wstring(GetTickCount64()) +
          L".part";
  File f(CreateFileW(part.c_str(), GENERIC_READ | GENERIC_WRITE, 0, nullptr, CREATE_NEW,
                     FILE_ATTRIBUTE_NORMAL, nullptr));
  ensure(f.h != INVALID_HANDLE_VALUE, "could not create a new output file");
  DWORD count = 0;
  ensure(WriteFile(f.h, data.data(), DWORD(data.size()), &count, nullptr) && count == data.size(),
         "output write failed");
  LARGE_INTEGER initial{};
  ensure(SetFilePointerEx(f.h, initial, nullptr, FILE_BEGIN) != 0, "output seek failed");
  vector<uint8_t> chunk(131072);
  for (size_t p = 0; p < data.size();) {
    DWORD n = DWORD(min(data.size() - p, chunk.size()));
    ensure(ReadFile(f.h, chunk.data(), n, &count, nullptr) && count == n &&
               !std::memcmp(chunk.data(), data.data() + p, n),
           "output verification failed");
    p += n;
  }
  ensure(f.close(), "unable to close output");
  ensure(MoveFileExW(part.c_str(), out.c_str(), 0) != 0,
         "could not publish PNG without overwriting a file");
}
} // namespace facet
