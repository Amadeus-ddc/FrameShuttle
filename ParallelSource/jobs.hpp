// SPDX-License-Identifier: GPL-3.0-or-later
// Only our own child process tree. A child cannot execute before registration.
#pragma once
#include "platform.hpp"
struct byName {
  bool operator()(const W &a, const W &b) const {
    return CompareStringOrdinal(a.c_str(), -1, b.c_str(), -1, TRUE) == CSTR_LESS_THAN;
  }
};
using Env = std::map<W, W, byName>;
static Env variables() {
  Env v;
  auto block = GetEnvironmentStringsW();
  need(block, "environment unavailable");
  for (auto p = block; *p; p += std::wcslen(p) + 1) {
    W s = p;
    auto i = s.find(L'=', 1);
    if (i != W::npos && s[0] != L'=')
      v[s.substr(0, i)] = s.substr(i + 1);
  }
  FreeEnvironmentStringsW(block);
  return v;
}
static std::vector<wchar_t> environment(const Env &v) {
  std::vector<wchar_t> buf;
  for (auto &[key, value] : v) {
    W s = key + L"=" + value;
    buf.insert(buf.end(), s.begin(), s.end());
    buf.push_back(L'\0');
  }
  buf.push_back(L'\0');
  return buf;
}
static Env factory(Env env, const Path &home, const Path &prefix) {
  for (auto key : {L"BLENDER_USER_RESOURCES", L"BLENDER_USER_SCRIPTS", L"BLENDER_SYSTEM_SCRIPTS",
                   L"BLENDER_SYSTEM_EXTENSIONS", L"CYCLES_KERNEL_PATH", L"CYCLES_CUDA_EXTRA_CFLAGS",
                   L"PYTHONPATH", L"PYTHONHOME", L"FIRSTRENDER_BUILDER"})
    env.erase(key);
  if (env.count(L"CUDA_VISIBLE_DEVICES"))
    need(env.at(L"CUDA_VISIBLE_DEVICES") == L"0", "only device zero is supported");
  env[L"FIRSTRENDER_CHILD"] = L"ANYBLEND1";
  env[L"BLENDER_USER_CONFIG"] = (home / L"config").wstring();
  env[L"BLENDER_USER_DATAFILES"] = env[L"BLENDER_USER_EXTENSIONS"] = (home / L"data").wstring();
  env[L"TEMP"] = env[L"TMP"] = (home / L"temp").wstring();
  env[L"OPENBLAS_NUM_THREADS"] = env[L"OMP_NUM_THREADS"] = env[L"MKL_NUM_THREADS"] = L"1";
  for (auto i = env.begin(); i != env.end();) {
    auto name = lower(i->first);
    if (name.rfind(L"python", 0) == 0 || name.rfind(L"__pyvenv", 0) == 0)
      i = env.erase(i);
    else
      ++i;
  }
  env[L"PYTHONDONTWRITEBYTECODE"] = env[L"PYTHONUTF8"] = env[L"PYTHONNOUSERSITE"] =
      env[L"PYTHONSAFEPATH"] = L"1";
  env[L"PYTHONIOENCODING"] = L"utf-8";
  if (!prefix.empty())
    env[L"PYTHONPYCACHEPREFIX"] = prefix.wstring();
  return env;
}
struct Tree {
  Handle job{CreateJobObjectW(nullptr, nullptr)};
  Tree() {
    JOBOBJECT_EXTENDED_LIMIT_INFORMATION cfg{};
    cfg.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
    need(job &&
             SetInformationJobObject(job.h, JobObjectExtendedLimitInformation, &cfg, sizeof(cfg)),
         "job creation failed");
  }
};
struct Child {
  Handle p;
  DWORD pid = 0;
  Child(Tree &tree, std::vector<W> args, const Path &cwd, const Env &env, const Path &log,
        bool low = false) {
    STARTUPINFOW si{};
    si.cb = sizeof(si);
    PROCESS_INFORMATION pi{};
    Handle file, in;
    DWORD flags = CREATE_SUSPENDED | CREATE_UNICODE_ENVIRONMENT;
    if (!log.empty()) {
      SECURITY_ATTRIBUTES attr{sizeof(SECURITY_ATTRIBUTES), nullptr, TRUE};
      file.h = CreateFileW(log.c_str(), GENERIC_WRITE, FILE_SHARE_READ | FILE_SHARE_WRITE, &attr,
                           CREATE_NEW, FILE_ATTRIBUTE_NORMAL, nullptr);
      in.h = CreateFileW(L"NUL", GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE, &attr,
                         OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, nullptr);
      need(file && in, "cannot create logs");
      flags |= CREATE_NO_WINDOW;
      si.dwFlags = STARTF_USESTDHANDLES;
      si.hStdInput = in.h;
      si.hStdOutput = si.hStdError = file.h;
    }
    if (low)
      flags |= BELOW_NORMAL_PRIORITY_CLASS;
    auto line = arguments(args);
    auto vars = environment(env);
    need(CreateProcessW(args.front().c_str(), line.data(), nullptr, nullptr, TRUE, flags,
                        vars.data(), cwd.c_str(), &si, &pi),
         "child creation failed");
    p.h = pi.hProcess;
    Handle thread(pi.hThread);
    pid = pi.dwProcessId;
    if (!AssignProcessToJobObject(tree.job.h, p.h) || ResumeThread(thread.h) == DWORD(-1)) {
      TerminateProcess(p.h, 7);
      WaitForSingleObject(p.h, 2000);
      throw std::runtime_error("cannot own child");
    }
  }
  DWORD code() {
    DWORD ret = 0;
    need(WaitForSingleObject(p.h, 0) == WAIT_OBJECT_0 && GetExitCodeProcess(p.h, &ret),
         "missing child exit code");
    return ret;
  }
  void end() {
    if (WaitForSingleObject(p.h, 0) == WAIT_TIMEOUT)
      TerminateProcess(p.h, 0);
    need(WaitForSingleObject(p.h, 4000) == WAIT_OBJECT_0, "sampler shutdown failed");
  }
};
static void signal_exit(const Path &home, DWORD code, U end) {
  const Path part = home / L"worker-exit.tmp", dest = home / L"worker-exit.txt";
  S text = std::to_string(code) + " " + std::to_string(end) + "\n";
  Handle out(CreateFileW(part.c_str(), GENERIC_WRITE, 0, nullptr, CREATE_NEW, FILE_ATTRIBUTE_NORMAL,
                         nullptr));
  DWORD n = 0;
  need(out && WriteFile(out.h, text.data(), DWORD(text.size()), &n, nullptr) && n == text.size(),
       "exit handshake failed");
  out.close();
  need(MoveFileW(part.c_str(), dest.c_str()), "exit handshake not published");
}
