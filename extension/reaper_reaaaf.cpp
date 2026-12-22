// ReaAAF - AAF import/export for REAPER
// Import: registers .aaf as a project format (File > Open project) and adds
//         "File > Import AAF..." (new project or into the current project).
// Export: "File > Export project as AAF..." with an options window. Items REAPER can play but AAF
//         cannot describe (MP3/FLAC/video audio, playrate, reverse, loops) are rendered to WAV by REAPER.
// The AAF work itself is done by the companion tool "reaaaf" (Python + pyaaf2) next to this DLL.
//
// License: MIT

#include <stdio.h>
#include <stdlib.h>
#include <ctype.h>
#include <math.h>
#include <string.h>
#include <string>
#include <vector>
#include <thread>
#include <atomic>
#include <algorithm>

#ifdef _WIN32
#include <windows.h>
#include <commdlg.h>
#else
#ifndef SWELL_PROVIDED_BY_APP
#define SWELL_PROVIDED_BY_APP
#endif
#include "WDL/swell/swell.h"
#include <sys/stat.h>
#include <sys/wait.h>
#include <unistd.h>
#include <spawn.h>
extern char **environ;
#endif

#define REAPERAPI_IMPLEMENT
#define REAPERAPI_MINIMAL
#define REAPERAPI_WANT_GetResourcePath
#define REAPERAPI_WANT_ShowConsoleMsg
#define REAPERAPI_WANT_ShowMessageBox
#define REAPERAPI_WANT_GetUserInputs
#define REAPERAPI_WANT_GetUserFileNameForRead
#define REAPERAPI_WANT_Main_openProject
#define REAPERAPI_WANT_Main_SaveProjectEx
#define REAPERAPI_WANT_EnumProjects
#define REAPERAPI_WANT_GetProjectPathEx
#define REAPERAPI_WANT_GetSetProjectInfo
#define REAPERAPI_WANT_GetAudioDeviceInfo
#define REAPERAPI_WANT_TimeMap_curFrameRate
#define REAPERAPI_WANT_GetProjectTimeOffset
#define REAPERAPI_WANT_GetExtState
#define REAPERAPI_WANT_SetExtState
#define REAPERAPI_WANT_GetProjectName
#define REAPERAPI_WANT_GetMainHwnd
#define REAPERAPI_WANT_CountTracks
#define REAPERAPI_WANT_GetTrack
#define REAPERAPI_WANT_InsertTrackAtIndex
#define REAPERAPI_WANT_SetTrackStateChunk
#define REAPERAPI_WANT_AddProjectMarker2
#define REAPERAPI_WANT_Undo_BeginBlock2
#define REAPERAPI_WANT_Undo_EndBlock2
#define REAPERAPI_WANT_UpdateArrange
#define REAPERAPI_WANT_TrackList_AdjustWindows
#define REAPERAPI_WANT_GetCursorPosition
#define REAPERAPI_WANT_CountMediaItems
#define REAPERAPI_WANT_GetMediaItem
#define REAPERAPI_WANT_GetActiveTake
#define REAPERAPI_WANT_GetMediaItem_Track
#define REAPERAPI_WANT_GetMediaItemTake_Source
#define REAPERAPI_WANT_GetMediaSourceType
#define REAPERAPI_WANT_GetMediaSourceFileName
#define REAPERAPI_WANT_GetMediaSourceNumChannels
#define REAPERAPI_WANT_GetMediaSourceLength
#define REAPERAPI_WANT_GetMediaSourceParent
#define REAPERAPI_WANT_GetMediaItemInfo_Value
#define REAPERAPI_WANT_GetMediaItemTakeInfo_Value
#define REAPERAPI_WANT_GetSetMediaItemInfo_String
#define REAPERAPI_WANT_GetMediaTrackInfo_Value
#define REAPERAPI_WANT_GetTrackGUID
#define REAPERAPI_WANT_guidToString
#define REAPERAPI_WANT_GetTrackEnvelopeByName
#define REAPERAPI_WANT_GetTakeEnvelopeByName
#define REAPERAPI_WANT_CountEnvelopePoints
#define REAPERAPI_WANT_GetEnvelopePoint
#define REAPERAPI_WANT_GetEnvelopeScalingMode
#define REAPERAPI_WANT_ScaleFromEnvelopeMode
#define REAPERAPI_WANT_Envelope_Evaluate
#define REAPERAPI_WANT_GetSetEnvelopeInfo_String
#define REAPERAPI_WANT_CreateTakeAudioAccessor
#define REAPERAPI_WANT_DestroyAudioAccessor
#define REAPERAPI_WANT_GetAudioAccessorStartTime
#define REAPERAPI_WANT_GetAudioAccessorEndTime
#define REAPERAPI_WANT_GetAudioAccessorSamples
#define REAPERAPI_WANT_TakeIsMIDI
#define REAPERAPI_WANT_IsTrackSelected
#define REAPERAPI_WANT_PreventUIRefresh
#define REAPERAPI_WANT_GetNumTakeMarkers
#define REAPERAPI_WANT_GetTakeMarker
#define REAPERAPI_WANT_GetParentTrack
#include "reaper_plugin.h"
#include "reaper_plugin_functions.h"

// REAPER stores pan-envelope points with the opposite sign of the pan knob (+1 = left).
// Must match PAN_ENV_SIGN in tool/reaaaf/import_aaf.py.
static const double PAN_ENV_SIGN = -1.0;
// REAPER mute envelope: value >= 0.5 means "not muted" (to be confirmed, see TESTING.md).
static const bool MUTE_ENV_ONE_IS_UNMUTED = true;

static const char *EXT = "ReaAAF";
static REAPER_PLUGIN_HINSTANCE g_hInst;
static int g_cmdExport = 0, g_cmdImport = 0;

// ================================================================== utils
#ifdef _WIN32
static std::wstring W(const std::string &s)
{
  int n = MultiByteToWideChar(CP_UTF8, 0, s.c_str(), -1, NULL, 0);
  std::wstring w(n > 0 ? n : 1, L'\0');
  MultiByteToWideChar(CP_UTF8, 0, s.c_str(), -1, &w[0], n);
  w.resize(wcslen(w.c_str()));
  return w;
}
static std::string U(const std::wstring &w)
{
  int n = WideCharToMultiByte(CP_UTF8, 0, w.c_str(), -1, NULL, 0, NULL, NULL);
  std::string s(n > 0 ? n : 1, '\0');
  WideCharToMultiByte(CP_UTF8, 0, w.c_str(), -1, &s[0], n, NULL, NULL);
  s.resize(strlen(s.c_str()));
  return s;
}
static const char SEP = '\\';
#else
static const char SEP = '/';
#endif

static FILE *fopenUtf8(const std::string &p, const char *mode)
{
#ifdef _WIN32
  return _wfopen(W(p).c_str(), W(mode).c_str());
#else
  return fopen(p.c_str(), mode);
#endif
}

static bool fileExists(const std::string &p)
{
  FILE *f = fopenUtf8(p, "rb");
  if (f) { fclose(f); return true; }
  return false;
}

static bool writeFile(const std::string &p, const std::string &data)
{
  FILE *f = fopenUtf8(p, "wb");
  if (!f) return false;
  bool ok = fwrite(data.data(), 1, data.size(), f) == data.size();
  fclose(f);
  return ok;
}

static std::string readFile(const std::string &p)
{
  std::string out;
  FILE *f = fopenUtf8(p, "rb");
  if (!f) return out;
  char buf[65536];
  size_t n;
  while ((n = fread(buf, 1, sizeof(buf), f)) > 0) out.append(buf, n);
  fclose(f);
  return out;
}

static void removeFile(const std::string &p)
{
#ifdef _WIN32
  DeleteFileW(W(p).c_str());
#else
  unlink(p.c_str());
#endif
}

static void makeDir(const std::string &p)
{
#ifdef _WIN32
  CreateDirectoryW(W(p).c_str(), NULL);
#else
  mkdir(p.c_str(), 0755);
#endif
}

static void removeDir(const std::string &p)
{
#ifdef _WIN32
  RemoveDirectoryW(W(p).c_str());
#else
  rmdir(p.c_str());
#endif
}

static std::string dirOf(const std::string &p)
{
  size_t i = p.find_last_of("\\/");
  return i == std::string::npos ? std::string() : p.substr(0, i);
}

static std::string baseOf(const std::string &p)
{
  size_t i = p.find_last_of("\\/");
  return i == std::string::npos ? p : p.substr(i + 1);
}

static std::string stemOf(const std::string &p)
{
  std::string b = baseOf(p);
  size_t d = b.find_last_of('.');
  return d == std::string::npos ? b : b.substr(0, d);
}

static std::string safeName(const std::string &s)
{
  std::string o;
  for (char c : s) o += (strchr("\\/:*?\"<>|", c) || (unsigned char)c < 32) ? '_' : c;
  if (o.empty()) o = "item";
  if (o.size() > 60) o.resize(60);
  return o;
}

static bool endsWithNoCase(const char *s, const char *suf)
{
  size_t a = strlen(s), b = strlen(suf);
  if (a < b) return false;
  for (size_t i = 0; i < b; i++)
    if (tolower((unsigned char)s[a - b + i]) != tolower((unsigned char)suf[i])) return false;
  return true;
}

static std::string tempPath(const char *name)
{
  static unsigned counter = 0;
  char tag[64];
#ifdef _WIN32
  wchar_t buf[MAX_PATH + 1];
  GetTempPathW(MAX_PATH, buf);
  std::string d = U(buf);
  snprintf(tag, sizeof(tag), "reaaaf_%lu_%u_", (unsigned long)GetCurrentProcessId(), ++counter);
#else
  const char *t = getenv("TMPDIR");
  std::string d = t && *t ? t : "/tmp";
  if (d.back() != '/') d += '/';
  snprintf(tag, sizeof(tag), "reaaaf_%d_%u_", (int)getpid(), ++counter);
#endif
  return d + tag + name;
}

static long long mnLL(long long a, long long b) { return a < b ? a : b; }
static double mxD(double a, double b) { return a > b ? a : b; }
static double mnD(double a, double b) { return a < b ? a : b; }
static int clampI(int v, int lo, int hi) { return v < lo ? lo : (v > hi ? hi : v); }

static std::string num(double v)
{
  char b[64];
  snprintf(b, sizeof(b), "%.10g", v);
  return b;
}

static std::string jsonStr(const std::string &s)
{
  std::string o = "\"";
  for (unsigned char c : s)
  {
    if (c == '"' || c == '\\') { o += '\\'; o += (char)c; }
    else if (c < 32) { char b[8]; snprintf(b, sizeof(b), "\\u%04x", c); o += b; }
    else o += (char)c;
  }
  return o + "\"";
}

static std::string getExt(const char *key, const char *def)
{
  const char *v = GetExtState(EXT, key);
  return (v && *v) ? v : def;
}
static int getExtInt(const char *key, int def) { return atoi(getExt(key, std::to_string(def).c_str()).c_str()); }
static void setExt(const char *key, const std::string &v) { SetExtState(EXT, key, v.c_str(), true); }

// ================================================================== converter process
static std::string pythonExe()
{
  const char *p = GetExtState(EXT, "python");
  if (p && *p) return p;
#ifdef _WIN32
  return "python";
#else
  return "python3";
#endif
}

static std::vector<std::string> toolCommand()
{
  std::vector<std::string> cmd;
  const char *over = GetExtState(EXT, "tool");
  std::string base = std::string(GetResourcePath()) + SEP + "UserPlugins" + SEP + "reaaaf" + SEP;
  std::vector<std::string> exes;
  if (over && *over) exes.push_back(over);
#ifdef _WIN32
  exes.push_back(base + "reaaaf.exe");
#else
  exes.push_back(base + "reaaaf");
#endif
  for (auto &e : exes)
  {
    if (!fileExists(e)) continue;
    if (endsWithNoCase(e.c_str(), ".py")) cmd.push_back(pythonExe());
    cmd.push_back(e);
    return cmd;
  }
  std::string py = base + "tool" + SEP + "reaaaf_main.py";
  if (fileExists(py))
  {
    cmd.push_back(pythonExe());
    cmd.push_back(py);
  }
  return cmd;
}

#ifdef _WIN32
static std::wstring quoteArg(const std::wstring &a)
{
  if (!a.empty() && a.find_first_of(L" \t\"") == std::wstring::npos) return a;
  std::wstring o = L"\"";
  size_t bs = 0;
  for (wchar_t c : a)
  {
    if (c == L'\\') { bs++; continue; }
    if (c == L'"') o.append(bs * 2 + 1, L'\\');
    else o.append(bs, L'\\');
    bs = 0;
    o += c;
  }
  o.append(bs * 2, L'\\');
  o += L'"';
  return o;
}
#endif

// returns the exit code, or -1 if the converter could not be started
static int runTool(const std::vector<std::string> &args)
{
  std::vector<std::string> cmd = toolCommand();
  if (cmd.empty()) return -1;
  cmd.insert(cmd.end(), args.begin(), args.end());
#ifdef _WIN32
  std::wstring line;
  for (size_t i = 0; i < cmd.size(); i++)
  {
    if (i) line += L' ';
    line += quoteArg(W(cmd[i]));
  }
  STARTUPINFOW si = { sizeof(si) };
  si.dwFlags = STARTF_USESHOWWINDOW;
  si.wShowWindow = SW_HIDE;
  PROCESS_INFORMATION pi = {};
  std::vector<wchar_t> buf(line.begin(), line.end());
  buf.push_back(0);
  if (!CreateProcessW(NULL, buf.data(), NULL, NULL, FALSE, CREATE_NO_WINDOW, NULL, NULL, &si, &pi))
  {
    if (cmd[0] != "python") return -1;
    std::wstring l2 = L"py -3" + line.substr(6);  // python.exe not in PATH: Windows "py" launcher
    std::vector<wchar_t> b2(l2.begin(), l2.end());
    b2.push_back(0);
    if (!CreateProcessW(NULL, b2.data(), NULL, NULL, FALSE, CREATE_NO_WINDOW, NULL, NULL, &si, &pi))
      return -1;
  }
  WaitForSingleObject(pi.hProcess, INFINITE);
  DWORD code = 1;
  GetExitCodeProcess(pi.hProcess, &code);
  CloseHandle(pi.hThread);
  CloseHandle(pi.hProcess);
  return (int)code;
#else
  std::vector<char *> argv;
  for (auto &s : cmd) argv.push_back((char *)s.c_str());
  argv.push_back(NULL);
  pid_t pid;
  if (posix_spawnp(&pid, argv[0], NULL, NULL, argv.data(), environ) != 0) return -1;
  int st = 0;
  if (waitpid(pid, &st, 0) < 0) return -1;
  return WIFEXITED(st) ? WEXITSTATUS(st) : 1;
#endif
}

static const char *NO_TOOL_MSG =
  "ReaAAF could not find its converter.\n\n"
  "Expected the folder 'reaaaf' (with reaaaf.exe) inside REAPER's UserPlugins folder.\n"
  "Use Options > Show REAPER resource path, open UserPlugins and copy the whole 'reaaaf' folder there.";

static void showLog(const std::string &title, const std::string &log, bool onlyIfWarnings)
{
  if (log.empty()) return;
  bool warn = log.find("WARN") != std::string::npos || log.find("SKIP") != std::string::npos ||
              log.find("ERROR") != std::string::npos;
  if (onlyIfWarnings && !warn) return;
  std::string m = "---- " + title + " ----\n" + log + "\n";
  ShowConsoleMsg(m.c_str());
}

// ================================================================== options window
struct Field
{
  enum Kind { COMBO, CHECK, EDIT } kind;
  std::string label;
  std::vector<std::string> options;  // COMBO
  int ival;                          // COMBO index / CHECK state
  std::string sval;                  // EDIT
};

#ifdef _WIN32
// in-memory dialog template
struct DlgTpl
{
  std::vector<WORD> d;
  void align() { if (d.size() & 1) d.push_back(0); }
  void dw(DWORD v) { d.push_back(LOWORD(v)); d.push_back(HIWORD(v)); }
  void str(const std::wstring &s) { for (wchar_t c : s) d.push_back((WORD)c); d.push_back(0); }
  void header(const std::wstring &title, int n, short cx, short cy)
  {
    dw(DS_SETFONT | DS_MODALFRAME | DS_CENTER | WS_POPUP | WS_CAPTION | WS_SYSMENU);
    dw(0);
    d.push_back((WORD)n);
    d.push_back(0); d.push_back(0); d.push_back((WORD)cx); d.push_back((WORD)cy);
    d.push_back(0);  // menu
    d.push_back(0);  // class
    str(title);
    d.push_back(9);
    str(L"Segoe UI");
  }
  void item(WORD cls, DWORD style, short x, short y, short cx, short cy, WORD id, const std::wstring &text)
  {
    align();
    dw(style | WS_CHILD | WS_VISIBLE);
    dw(0);
    d.push_back((WORD)x); d.push_back((WORD)y); d.push_back((WORD)cx); d.push_back((WORD)cy);
    d.push_back(id);
    d.push_back(0xFFFF); d.push_back(cls);
    str(text);
    d.push_back(0);
  }
};

struct DlgState { std::vector<Field> *fields; };

static INT_PTR CALLBACK optionsProc(HWND h, UINT msg, WPARAM wp, LPARAM lp)
{
  DlgState *st = (DlgState *)GetWindowLongPtrW(h, GWLP_USERDATA);
  switch (msg)
  {
    case WM_INITDIALOG:
    {
      SetWindowLongPtrW(h, GWLP_USERDATA, lp);
      st = (DlgState *)lp;
      for (size_t i = 0; i < st->fields->size(); i++)
      {
        Field &f = (*st->fields)[i];
        HWND c = GetDlgItem(h, 1000 + (int)i);
        if (f.kind == Field::COMBO)
        {
          for (auto &o : f.options) SendMessageW(c, CB_ADDSTRING, 0, (LPARAM)W(o).c_str());
          SendMessageW(c, CB_SETCURSEL, f.ival, 0);
        }
        else if (f.kind == Field::CHECK)
          SendMessageW(c, BM_SETCHECK, f.ival ? BST_CHECKED : BST_UNCHECKED, 0);
        else
          SetWindowTextW(c, W(f.sval).c_str());
      }
      return TRUE;
    }
    case WM_COMMAND:
      if (LOWORD(wp) == IDOK)
      {
        for (size_t i = 0; i < st->fields->size(); i++)
        {
          Field &f = (*st->fields)[i];
          HWND c = GetDlgItem(h, 1000 + (int)i);
          if (f.kind == Field::COMBO) f.ival = (int)SendMessageW(c, CB_GETCURSEL, 0, 0);
          else if (f.kind == Field::CHECK) f.ival = SendMessageW(c, BM_GETCHECK, 0, 0) == BST_CHECKED;
          else
          {
            wchar_t b[256];
            GetWindowTextW(c, b, 256);
            f.sval = U(b);
          }
        }
        EndDialog(h, 1);
        return TRUE;
      }
      if (LOWORD(wp) == IDCANCEL) { EndDialog(h, 0); return TRUE; }
      break;
    case WM_CLOSE:
      EndDialog(h, 0);
      return TRUE;
  }
  return FALSE;
}

static bool optionsDialog(const char *title, std::vector<Field> &fields)
{
  const short W0 = 250, rowh = 15;
  short y = 8;
  DlgTpl t;
  int nitems = 2;
  for (auto &f : fields) nitems += (f.kind == Field::CHECK) ? 1 : 2;
  short height = (short)(8 + rowh * (short)fields.size() + 30);
  t.header(W(title), nitems, W0, height);
  for (size_t i = 0; i < fields.size(); i++)
  {
    Field &f = fields[i];
    WORD id = (WORD)(1000 + i);
    if (f.kind == Field::CHECK)
      t.item(0x0080, BS_AUTOCHECKBOX | WS_TABSTOP, 8, y, W0 - 16, 12, id, W(f.label));
    else
    {
      t.item(0x0082, SS_LEFT, 8, (short)(y + 2), 100, 10, (WORD)(2000 + i), W(f.label));
      if (f.kind == Field::COMBO)
        t.item(0x0085, CBS_DROPDOWNLIST | WS_VSCROLL | WS_TABSTOP, 112, y, W0 - 120, 100, id, L"");
      else
        t.item(0x0081, ES_AUTOHSCROLL | WS_BORDER | WS_TABSTOP, 112, y, 60, 12, id, L"");
    }
    y = (short)(y + rowh);
  }
  y = (short)(y + 6);
  t.item(0x0080, BS_DEFPUSHBUTTON | WS_TABSTOP, W0 - 116, y, 50, 14, IDOK, L"OK");
  t.item(0x0080, BS_PUSHBUTTON | WS_TABSTOP, W0 - 60, y, 50, 14, IDCANCEL, L"Cancel");
  DlgState st = { &fields };
  INT_PTR r = DialogBoxIndirectParamW(g_hInst, (LPCDLGTEMPLATEW)t.d.data(), GetMainHwnd(), optionsProc, (LPARAM)&st);
  return r == 1;
}
#else
// macOS / Linux: simple text fields
static bool optionsDialog(const char *title, std::vector<Field> &fields)
{
  std::string caps, vals;
  for (size_t i = 0; i < fields.size(); i++)
  {
    Field &f = fields[i];
    std::string cap = f.label;
    std::string v;
    if (f.kind == Field::COMBO)
    {
      cap += " (";
      for (size_t k = 0; k < f.options.size(); k++) cap += (k ? "/" : "") + std::to_string(k + 1);
      cap += ")";
      v = std::to_string(f.ival + 1);
    }
    else if (f.kind == Field::CHECK) { cap += " (y/n)"; v = f.ival ? "y" : "n"; }
    else v = f.sval;
    for (auto &c : cap) if (c == ',') c = ';';
    caps += (i ? "," : "") + cap;
    vals += (i ? "," : "") + v;
  }
  caps += ",extrawidth=150";
  char buf[4096];
  snprintf(buf, sizeof(buf), "%s", vals.c_str());
  if (!GetUserInputs(title, (int)fields.size(), caps.c_str(), buf, sizeof(buf))) return false;
  std::string s(buf);
  size_t pos = 0;
  for (size_t i = 0; i < fields.size(); i++)
  {
    size_t e = s.find(',', pos);
    std::string v = s.substr(pos, e == std::string::npos ? std::string::npos : e - pos);
    pos = e == std::string::npos ? s.size() : e + 1;
    Field &f = fields[i];
    if (f.kind == Field::COMBO)
    {
      int k = atoi(v.c_str()) - 1;
      if (k >= 0 && k < (int)f.options.size()) f.ival = k;
    }
    else if (f.kind == Field::CHECK) f.ival = (!v.empty() && (v[0] == 'y' || v[0] == 'Y' || v[0] == '1'));
    else f.sval = v;
  }
  return true;
}
#endif

// ================================================================== WAV writer (24-bit PCM)
struct WavOut
{
  FILE *f = NULL;
  int nch = 0, sr = 0;
  long long frames = 0;
  bool open(const std::string &path, int ch, int rate)
  {
    f = fopenUtf8(path, "wb");
    if (!f) return false;
    nch = ch;
    sr = rate;
    unsigned char h[44] = {};
    fwrite(h, 1, 44, f);
    return true;
  }
  void write(const ReaSample *buf, int n)
  {
    std::vector<unsigned char> o((size_t)n * nch * 3);
    size_t k = 0;
    for (int i = 0; i < n * nch; i++)
    {
      double v = buf[i];
      if (v > 1.0) v = 1.0;
      if (v < -1.0) v = -1.0;
      int x = (int)lround(v * 8388607.0);
      o[k++] = (unsigned char)(x & 0xFF);
      o[k++] = (unsigned char)((x >> 8) & 0xFF);
      o[k++] = (unsigned char)((x >> 16) & 0xFF);
    }
    fwrite(o.data(), 1, o.size(), f);
    frames += n;
  }
  static void put32(unsigned char *p, unsigned v) { p[0] = v & 255; p[1] = (v >> 8) & 255; p[2] = (v >> 16) & 255; p[3] = v >> 24; }
  static void put16(unsigned char *p, unsigned v) { p[0] = v & 255; p[1] = (v >> 8) & 255; }
  void close()
  {
    if (!f) return;
    unsigned data = (unsigned)(frames * nch * 3);
    if (data & 1) { fputc(0, f); }
    unsigned char h[44];
    memcpy(h, "RIFF", 4); put32(h + 4, 36 + data + (data & 1)); memcpy(h + 8, "WAVEfmt ", 8);
    put32(h + 16, 16); put16(h + 20, 1); put16(h + 22, nch); put32(h + 24, sr);
    put32(h + 28, sr * nch * 3); put16(h + 32, nch * 3); put16(h + 34, 24);
    memcpy(h + 36, "data", 4); put32(h + 40, data);
    fseek(f, 0, SEEK_SET);
    fwrite(h, 1, 44, f);
    fclose(f);
    f = NULL;
  }
};

// source time range [a, b) of src -> 24-bit WAV
static bool renderSource(PCM_source *src, double a, double b, const std::string &path, double sign)
{
  int nch = src->GetNumChannels();
  double sr = src->GetSampleRate();
  if (nch < 1 || sr < 1.0 || b <= a) return false;
  int rate = (int)lround(sr);
  WavOut w;
  if (!w.open(path, nch, rate)) return false;
  const int BLK = 16384;
  std::vector<ReaSample> buf((size_t)BLK * nch);
  long long total = (long long)llround((b - a) * rate), done = 0;
  while (done < total)
  {
    int n = (int)mnLL(BLK, total - done);
    PCM_source_transfer_t t;
    memset(&t, 0, sizeof(t));
    t.time_s = a + (double)done / rate;
    t.samplerate = rate;
    t.nch = nch;
    t.length = n;
    t.samples = buf.data();
    memset(buf.data(), 0, buf.size() * sizeof(ReaSample));
    src->GetSamples(&t);
    if (sign < 0) for (auto &x : buf) x = -x;
    w.write(buf.data(), n);  // samples not rendered stay at 0
    done += n;
  }
  w.close();
  return true;
}

static bool renderAccessor(MediaItem_Take *take, int nch, int rate, const std::string &path, double *t0Out, double sign)
{
  AudioAccessor *acc = CreateTakeAudioAccessor(take);
  if (!acc) return false;
  double t0 = GetAudioAccessorStartTime(acc), t1 = GetAudioAccessorEndTime(acc);
  *t0Out = t0;
  WavOut w;
  if (t1 <= t0 || !w.open(path, nch, rate)) { DestroyAudioAccessor(acc); return false; }
  const int BLK = 16384;
  std::vector<double> buf((size_t)BLK * nch);
  std::vector<ReaSample> out((size_t)BLK * nch);
  long long total = (long long)llround((t1 - t0) * rate), done = 0;
  while (done < total)
  {
    int n = (int)mnLL(BLK, total - done);
    memset(buf.data(), 0, buf.size() * sizeof(double));
    GetAudioAccessorSamples(acc, rate, nch, t0 + (double)done / rate, n, buf.data());
    for (size_t i = 0; i < (size_t)n * nch; i++) out[i] = (ReaSample)(sign * buf[i]);
    w.write(out.data(), n);
    done += n;
  }
  w.close();
  DestroyAudioAccessor(acc);
  return true;
}

// ================================================================== automation
static bool envActive(TrackEnvelope *env)
{
  char b[64] = "";
  if (GetSetEnvelopeInfo_String(env, "ACTIVE", b, false) && b[0] == '0') return false;
  return true;
}

// points [(t, value)] of an envelope; conv() maps the raw envelope value
template <class F>
static std::vector<std::pair<double, double>> envPoints(TrackEnvelope *env, F conv)
{
  std::vector<std::pair<double, double>> pts;
  if (!env || !envActive(env)) return pts;
  int n = CountEnvelopePoints(env);
  int mode = GetEnvelopeScalingMode(env);
  for (int i = 0; i < n; i++)
  {
    double t = 0, v = 0, tens = 0;
    int shape = 0;
    bool sel = false;
    if (!GetEnvelopePoint(env, i, &t, &v, &shape, &tens, &sel)) continue;
    pts.push_back({ t, conv(ScaleFromEnvelopeMode(mode, v)) });
    if (i + 1 < n)
    {
      double t2 = 0, v2 = 0;
      int s2 = 0;
      GetEnvelopePoint(env, i + 1, &t2, &v2, &s2, &tens, &sel);
      if (shape == 1)  // square: hold until the next point
        pts.push_back({ t2 - mnD(0.001, (t2 - t) / 2), conv(ScaleFromEnvelopeMode(mode, v)) });
      else if (shape != 0 && t2 > t)  // curved: sample it
        for (int k = 1; k < 16; k++)
        {
          double tt = t + (t2 - t) * k / 16.0, vv = 0;
          Envelope_Evaluate(env, tt, 48000, 1, &vv, NULL, NULL, NULL);
          pts.push_back({ tt, conv(ScaleFromEnvelopeMode(mode, vv)) });
        }
    }
  }
  return pts;
}

static std::string ptsJson(const std::vector<std::pair<double, double>> &p)
{
  std::string o = "[";
  for (size_t i = 0; i < p.size(); i++) o += (i ? "," : "") + std::string("[") + num(p[i].first) + "," + num(p[i].second) + "]";
  return o + "]";
}

typedef std::vector<std::pair<double, double>> Curve;

static double curveAt(const Curve &c, double t)
{
  if (c.empty()) return 1.0;
  if (t <= c[0].first) return c[0].second;
  for (size_t i = 1; i < c.size(); i++)
    if (t <= c[i].first)
    {
      double t0 = c[i - 1].first, t1 = c[i].first, v0 = c[i - 1].second, v1 = c[i].second;
      return t1 <= t0 ? v1 : v0 + (v1 - v0) * (t - t0) / (t1 - t0);
    }
  return c.back().second;
}

static Curve curveProduct(const Curve &a, const Curve &b)
{
  if (a.empty()) return b;
  if (b.empty()) return a;
  std::vector<double> ts;
  for (auto &p : a) ts.push_back(p.first);
  for (auto &p : b) ts.push_back(p.first);
  std::sort(ts.begin(), ts.end());
  ts.erase(std::unique(ts.begin(), ts.end()), ts.end());
  Curve o;
  for (double t : ts) o.push_back({ t, curveAt(a, t) * curveAt(b, t) });
  return o;
}

// volume of a track as heard: fader x volume envelope x mute envelope, times its parent folders
static Curve trackGainCurve(MediaTrack *tr, bool *muted, int depth = 0)
{
  double fv = GetMediaTrackInfo_Value(tr, "D_VOL");
  Curve vol = envPoints(GetTrackEnvelopeByName(tr, "Volume"), [fv](double v) { return v * fv; });
  if (vol.empty()) vol.push_back({ 0.0, fv });
  Curve mute = envPoints(GetTrackEnvelopeByName(tr, "Mute"), [](double v) {
    bool unmuted = MUTE_ENV_ONE_IS_UNMUTED ? v >= 0.5 : v < 0.5;
    return unmuted ? 1.0 : 0.0;
  });
  if (!mute.empty()) vol = curveProduct(vol, mute);
  if (GetMediaTrackInfo_Value(tr, "B_MUTE") > 0.5) *muted = true;
  MediaTrack *parent = depth < 32 ? GetParentTrack(tr) : NULL;
  if (parent) vol = curveProduct(vol, trackGainCurve(parent, muted, depth + 1));
  return vol;
}

// ================================================================== project import hook
static std::string g_addVideo;  // video chosen in the Import AAF window, used by the next import only

static std::vector<std::string> importArgs(const char *fn, const std::string &out, const std::string &log)
{
  std::vector<std::string> args = { "import", fn, out, "--log", log };
  if (!getExtInt("import_merge_stereo", 1)) args.push_back("--no-merge-stereo");
  if (getExtInt("import_no_video", 0)) args.push_back("--no-video");
  if (!g_addVideo.empty())
  {
    args.push_back("--add-video");
    args.push_back(g_addVideo);
    if (getExtInt("import_video_mute", 1)) args.push_back("--add-video-mute");
    g_addVideo.clear();
  }
  return args;
}

// runs the converter; returns RPP text (empty on failure, after reporting the error)
static std::string convertAAF(const char *fn, std::vector<std::string> extra)
{
  if (toolCommand().empty())
  {
    ShowMessageBox(NO_TOOL_MSG, "ReaAAF", 0);
    return "";
  }
  std::string out = tempPath("import.rpp"), log = tempPath("import.log");
  std::vector<std::string> args = importArgs(fn, out, log);
  args.insert(args.end(), extra.begin(), extra.end());
  int rc = runTool(args);
  std::string logtxt = readFile(log);
  removeFile(log);
  std::string rpp = rc == 0 ? readFile(out) : "";
  removeFile(out);
  if (rc != 0 || rpp.empty())
  {
    showLog("ReaAAF import", logtxt, false);
    ShowMessageBox(rc == -1 ? NO_TOOL_MSG : "AAF import failed. See the ReaScript console for details.", "ReaAAF", 0);
    return "";
  }
  showLog("ReaAAF import: " + std::string(fn), logtxt, true);
  return rpp;
}

static void forEachLine(const std::string &text, std::vector<std::string> &lines)
{
  size_t pos = 0;
  while (pos < text.size())
  {
    size_t e = text.find('\n', pos);
    if (e == std::string::npos) e = text.size();
    std::string line = text.substr(pos, e - pos);
    if (!line.empty() && line.back() == '\r') line.pop_back();
    size_t s = line.find_first_not_of(" \t");
    if (s != std::string::npos) lines.push_back(line.substr(s));
    pos = e + 1;
  }
}

static bool WantProjectFile(const char *fn) { return fn && endsWithNoCase(fn, ".aaf"); }

static const char *EnumFileExtensions(int i, char **descptr)
{
  if (i == 0)
  {
    if (descptr) *descptr = (char *)"AAF files (Advanced Authoring Format)";
    return "AAF";
  }
  if (descptr) *descptr = NULL;
  return NULL;
}

// ---- project frame rate = frame rate of the AAF
// base = whole fps, flag = 0 non-drop, 1 drop-frame (29.97), 2 NTSC rate non-drop (23.976, 29.97)
struct FrameRate { int base = 0, flag = 0; };
static FrameRate g_pendingRate;  // set when an AAF is opened as a project, applied by the next timer tick
static void *(*p_projVarAddr)(ReaProject *, int) = NULL;
static int (*p_projVarOffs)(const char *, int *) = NULL;
static void (*p_updateTimeline)() = NULL;
static void (*p_markDirty)(ReaProject *) = NULL;

static FrameRate rateOf(const std::string &rpp)
{
  FrameRate r;
  size_t p = rpp.find("TIMEMODE ");
  int a, b, c;
  if (p == std::string::npos || sscanf(rpp.c_str() + p, "TIMEMODE %d %d %d %d %d", &a, &b, &c, &r.base, &r.flag) != 5) r.base = 0;
  return r;
}

static bool rateMatches(ReaProject *proj, const FrameRate &r)
{
  bool df = false;
  double want = r.flag ? r.base * 1000.0 / 1001.0 : r.base;
  return fabs(TimeMap_curFrameRate(proj, &df) - want) < 0.004 && df == (r.flag == 1);
}

static void applyFrameRate(ReaProject *proj, const FrameRate &r)
{
  if (r.base <= 0 || !proj || rateMatches(proj, r)) return;
  bool df = false;
  double before = TimeMap_curFrameRate(proj, &df);
  double want = r.flag ? r.base * 1000.0 / 1001.0 : r.base;
  if (p_projVarAddr && p_projVarOffs)
  {
    int sb = 0, sf = 0;
    int ob = p_projVarOffs("projfrbase", &sb), of = p_projVarOffs("projfrdrop", &sf);
    int *vb = ob && sb == (int)sizeof(int) ? (int *)p_projVarAddr(proj, ob) : NULL;
    int *vf = of && sf == (int)sizeof(int) ? (int *)p_projVarAddr(proj, of) : NULL;
    if (vb && vf)
    {
      int ovb = *vb, ovf = *vf;
      *vb = r.base;
      *vf = r.flag;
      if (rateMatches(proj, r))
      {
        if (p_updateTimeline) p_updateTimeline();
        if (p_markDirty) p_markDirty(proj);
        char m[200];
        snprintf(m, sizeof(m), "ReaAAF: project frame rate changed from %.3f to %.3f fps, as in the AAF.\n", before, want);
        ShowConsoleMsg(m);
        return;
      }
      *vb = ovb;  // REAPER did not take it: leave the project as it was
      *vf = ovf;
    }
  }
  char m[300];
  snprintf(m, sizeof(m), "The AAF is at %.3f fps but this project is at %.3f fps, and ReaAAF could not change it.\n\n"
           "Set the frame rate in Project Settings > Video.", want, before);
  ShowMessageBox(m, "ReaAAF", 0);
}

static int LoadProject(const char *fn, ProjectStateContext *ctx)
{
  std::string rpp = convertAAF(fn, {});
  if (rpp.empty()) return -1;
  std::vector<std::string> lines;
  forEachLine(rpp, lines);
  for (auto &l : lines) ctx->AddLine("%s", l.c_str());
  g_pendingRate = rateOf(rpp);
  return 0;
}

static project_import_register_t g_import = { WantProjectFile, EnumFileExtensions, LoadProject };

// insert the tracks / markers of an RPP text into the current project
static void mergeIntoProject(ReaProject *proj, const std::string &rpp)
{
  std::vector<std::string> lines;
  forEachLine(rpp, lines);
  std::vector<std::string> chunks;
  struct Mk { double pos; std::string name; };
  std::vector<Mk> markers;
  int depth = 0;
  std::string cur;
  for (auto &l : lines)
  {
    if (l[0] == '<')
    {
      depth++;
      if (depth == 2 && !strncmp(l.c_str(), "<TRACK", 6)) cur.clear();
      if (depth >= 2) cur += l + "\n";
    }
    else if (l == ">")
    {
      if (depth >= 2) cur += l + "\n";
      if (depth == 2 && !cur.empty() && !strncmp(cur.c_str(), "<TRACK", 6)) { chunks.push_back(cur); cur.clear(); }
      depth--;
    }
    else if (depth >= 2) cur += l + "\n";
    else if (depth == 1 && !strncmp(l.c_str(), "MARKER ", 7))
    {
      // MARKER idx pos "name" flags
      const char *p = l.c_str() + 7;
      while (*p && *p != ' ') p++;
      double pos = atof(p);
      while (*p == ' ') p++;
      while (*p && *p != ' ') p++;
      while (*p == ' ') p++;
      std::string name;
      if (*p == '"' || *p == '\'' || *p == '`')
      {
        char q = *p++;
        while (*p && *p != q) name += *p++;
      }
      markers.push_back({ pos, name });
    }
  }
  Undo_BeginBlock2(proj);
  PreventUIRefresh(1);
  for (auto &c : chunks)
  {
    int idx = CountTracks(proj);
    InsertTrackAtIndex(idx, false);
    MediaTrack *tr = GetTrack(proj, idx);
    if (tr) SetTrackStateChunk(tr, c.c_str(), false);
  }
  for (auto &m : markers) AddProjectMarker2(proj, false, m.pos, 0, m.name.c_str(), -1, 0);
  PreventUIRefresh(-1);
  TrackList_AdjustWindows(false);
  UpdateArrange();
  Undo_EndBlock2(proj, "Import AAF", -1);
  char msg[128];
  snprintf(msg, sizeof(msg), "ReaAAF: imported %d tracks and %d markers.\n", (int)chunks.size(), (int)markers.size());
  ShowConsoleMsg(msg);
}

static void doImportDialog()
{
  char fn[4096] = "";
  if (!GetUserFileNameForRead(fn, "Import AAF", "aaf")) return;
  if (!WantProjectFile(fn))
  {
    ShowMessageBox("Please choose an .aaf file.", "ReaAAF", 0);
    return;
  }
  std::vector<Field> f = {
    { Field::COMBO, "Destination", { "New project", "Current project (add tracks)" }, getExtInt("import_dest", 0), "" },
    { Field::COMBO, "Position (current project)", { "By timecode", "At edit cursor" }, getExtInt("import_pos", 0), "" },
    { Field::CHECK, "Join L/R mono pairs into stereo tracks", {}, getExtInt("import_merge_stereo", 1), "" },
    { Field::CHECK, "Ignore the video tracks of the AAF", {}, getExtInt("import_no_video", 0), "" },
    { Field::CHECK, "Import a video file (chosen after OK), aligned with the start of the AAF", {}, getExtInt("import_add_video", 0), "" },
    { Field::CHECK, "Ignore the audio of that video file", {}, getExtInt("import_video_mute", 1), "" },
  };
  if (!optionsDialog("ReaAAF - Import AAF", f)) return;
  setExt("import_dest", std::to_string(f[0].ival));
  setExt("import_pos", std::to_string(f[1].ival));
  setExt("import_merge_stereo", std::to_string(f[2].ival));
  setExt("import_no_video", std::to_string(f[3].ival));
  setExt("import_add_video", std::to_string(f[4].ival));
  setExt("import_video_mute", std::to_string(f[5].ival));
  g_addVideo.clear();
  if (f[4].ival)
  {
    char vfn[4096] = "";
    if (GetUserFileNameForRead(vfn, "Video file to import with the AAF", "mp4") && vfn[0]) g_addVideo = vfn;
  }
  if (f[0].ival == 0)
  {
    Main_openProject(fn);  // goes through the projectimport hook
    return;
  }
  ReaProject *proj = EnumProjects(-1, NULL, 0);
  std::vector<std::string> extra;
  if (f[1].ival == 0) { extra.push_back("--target-offset"); extra.push_back(num(GetProjectTimeOffset(proj, false))); }
  else { extra.push_back("--place-at"); extra.push_back(num(GetCursorPosition())); }
  std::string rpp = convertAAF(fn, extra);
  if (rpp.empty()) return;
  mergeIntoProject(proj, rpp);
  applyFrameRate(proj, rateOf(rpp));
}

// ================================================================== export
struct RenderTask
{
  PCM_source *src;  // private duplicate of the item source, safe to read from the worker thread
  double a, b, sign;
  std::string dst;
};

struct ExportJob
{
  std::vector<RenderTask> tasks;
  std::atomic<int> tasksDone{ 0 };
  int tasksReported = -1;
  std::vector<std::string> failedRenders;
  std::vector<std::string> args;
  std::string tmpRpp, log, sidecar, out, renderDir;
  std::vector<std::string> renderedFiles;
  bool keepRenders = true;  // link mode: the AAF points at them
  int rendered = 0;
  std::atomic<int> state{ 0 };  // 1 running, 2 done
  int rc = 0;
};
static ExportJob *g_job = NULL;

static bool saveDialog(char *fn, int fnsz, const std::string &initDir, const std::string &initName)
{
#ifdef REAAAF_TEST
  snprintf(fn, fnsz, "%s", getenv("REAAAF_TEST_OUT"));
  return true;
#endif
#ifdef _WIN32
  wchar_t buf[4096];
  std::wstring wn = W(initName + ".aaf");
  wcsncpy(buf, wn.c_str(), 4095);
  buf[4095] = 0;
  std::wstring wd = W(initDir);
  OPENFILENAMEW ofn = { sizeof(ofn) };
  ofn.hwndOwner = GetMainHwnd();
  ofn.lpstrFilter = L"AAF files (*.aaf)\0*.aaf\0All files\0*.*\0";
  ofn.lpstrFile = buf;
  ofn.nMaxFile = 4096;
  ofn.lpstrInitialDir = wd.empty() ? NULL : wd.c_str();
  ofn.lpstrDefExt = L"aaf";
  ofn.lpstrTitle = L"Export project as AAF";
  ofn.Flags = OFN_OVERWRITEPROMPT | OFN_PATHMUSTEXIST | OFN_NOCHANGEDIR;
  if (!GetSaveFileNameW(&ofn)) return false;
  snprintf(fn, fnsz, "%s", U(buf).c_str());
  return true;
#else
  if (!BrowseForSaveFile("Export project as AAF", initDir.c_str(), (initName + ".aaf").c_str(),
                         "AAF files (*.aaf)\0*.aaf\0\0", fn, fnsz))
    return false;
  if (!endsWithNoCase(fn, ".aaf") && strlen(fn) + 4 < (size_t)fnsz) strcat(fn, ".aaf");
  return true;
#endif
}

static std::string guidStr(const GUID *g)
{
  char b[64] = "";
  if (g) guidToString(g, b);
  return b;
}

// collects renders + automation for the converter; returns JSON
static std::string buildSidecar(ReaProject *proj, const std::string &renderDir, bool render, bool automation,
                                bool includeMuted, bool selOnly, double handles, int projRate, bool markersOn,
                                bool videoAudio, std::vector<std::string> &renderedFiles, std::vector<RenderTask> &tasks)
{
  std::string items, tracks, takevol, sel, tmarkers, skips, fades;
  int rendered = 0, failed = 0;

  int nt = CountTracks(proj);
  for (int i = 0; i < nt; i++)
  {
    MediaTrack *tr = GetTrack(proj, i);
    std::string g = guidStr(GetTrackGUID(tr));
    if (IsTrackSelected(tr)) sel += (sel.empty() ? "" : ",") + jsonStr(g);
    if (!automation) continue;
    double fp = GetMediaTrackInfo_Value(tr, "D_PAN");
    bool muted = false;
    Curve vol = trackGainCurve(tr, &muted);
    auto pan = envPoints(GetTrackEnvelopeByName(tr, "Pan"), [](double v) { return PAN_ENV_SIGN * v; });
    bool solo = GetMediaTrackInfo_Value(tr, "I_SOLO") > 0.5;
    tracks += (tracks.empty() ? "" : ",") + jsonStr(g) + ":{\"vol\":" + ptsJson(vol) +
              ",\"pan\":" + (pan.empty() ? num(fp) : ptsJson(pan)) + ",\"mute\":" + (muted ? "true" : "false") +
              ",\"solo\":" + (solo ? "true" : "false") + "}";
  }

  int n = CountMediaItems(proj);
  for (int i = 0; i < n; i++)
  {
    MediaItem *it = GetMediaItem(proj, i);
    MediaTrack *tr = GetMediaItem_Track(it);
    if (selOnly && !IsTrackSelected(tr)) continue;
    if (!includeMuted && GetMediaItemInfo_Value(it, "B_MUTE") > 0.5) continue;
    MediaItem_Take *take = GetActiveTake(it);
    if (!take || TakeIsMIDI(take)) continue;
    char gb[64] = "";
    GetSetMediaItemInfo_String(it, "GUID", gb, false);
    std::string ig = gb;
    // REAPER 7 fixed item lanes: only the lane that plays is exported
    if (GetMediaTrackInfo_Value(tr, "I_FREEMODE") > 1.5 && GetMediaItemInfo_Value(it, "C_LANEPLAYS") < 0.5)
    {
      skips += (skips.empty() ? "" : ",") + jsonStr(ig);
      continue;
    }
    fades += (fades.empty() ? "" : ",") + jsonStr(ig) + ":[" + num(GetMediaItemInfo_Value(it, "C_FADEINSHAPE")) + "," +
             num(GetMediaItemInfo_Value(it, "D_FADEINDIR")) + "," + num(GetMediaItemInfo_Value(it, "C_FADEOUTSHAPE")) + "," +
             num(GetMediaItemInfo_Value(it, "D_FADEOUTDIR")) + "]";

    if (automation)
    {
      auto tv = envPoints(GetTakeEnvelopeByName(take, "Volume"), [](double v) { return v; });
      if (!tv.empty()) takevol += (takevol.empty() ? "" : ",") + jsonStr(ig) + ":" + ptsJson(tv);
    }
    {
      // take markers -> timeline markers
      double ipos = GetMediaItemInfo_Value(it, "D_POSITION"), ilen = GetMediaItemInfo_Value(it, "D_LENGTH");
      double ioffs = GetMediaItemTakeInfo_Value(take, "D_STARTOFFS"), irate = GetMediaItemTakeInfo_Value(take, "D_PLAYRATE");
      if (irate <= 0) irate = 1;
      int nm = GetNumTakeMarkers(take);
      for (int k = 0; k < nm; k++)
      {
        char mname[512] = "";
        int color = 0;
        double srcpos = GetTakeMarker(take, k, mname, sizeof(mname), &color);
        double t = ipos + (srcpos - ioffs) / irate;
        if (t < ipos - 1e-9 || t > ipos + ilen + 1e-9) continue;
        tmarkers += (tmarkers.empty() ? "" : ",") + std::string("[") + num(t) + "," + jsonStr(mname) + "," + std::to_string(color) + "]";
      }
    }
    if (!render) continue;

    PCM_source *src = GetMediaItemTake_Source(take);
    if (!src) continue;
    char type[64] = "", file[4096] = "";
    GetMediaSourceType(src, type, sizeof(type));
    PCM_source *root = src;
    while (GetMediaSourceParent(root)) root = GetMediaSourceParent(root);
    GetMediaSourceFileName(root, file, sizeof(file));
    double rate = GetMediaItemTakeInfo_Value(take, "D_PLAYRATE");
    double offs = GetMediaItemTakeInfo_Value(take, "D_STARTOFFS");
    double len = GetMediaItemInfo_Value(it, "D_LENGTH");
    double pos = GetMediaItemInfo_Value(it, "D_POSITION");
    bool isQN = false;
    double srclen = GetMediaSourceLength(src, &isQN);
    bool loops = GetMediaItemInfo_Value(it, "B_LOOPSRC") > 0.5 && offs + len > srclen + 1e-6;
    bool wavFile = !strcmp(type, "WAVE") && (endsWithNoCase(file, ".wav") || endsWithNoCase(file, ".bwf") ||
                                             endsWithNoCase(file, ".wave") || endsWithNoCase(file, ".rf64"));
    bool varispeed = fabs(rate - 1.0) > 1e-9;
    double sign = GetMediaItemTakeInfo_Value(take, "D_VOL") < 0 ? -1.0 : 1.0;  // polarity inversion
    if (wavFile && !varispeed && !loops && sign > 0) continue;  // the converter reads it directly
    if (!strcmp(type, "EMPTY") || !strcmp(type, "MIDI") || !strcmp(type, "CLICK")) continue;
    bool isVideo = !strcmp(type, "VIDEO") || endsWithNoCase(file, ".mp4") || endsWithNoCase(file, ".mov") ||
                   endsWithNoCase(file, ".mxf") || endsWithNoCase(file, ".avi") || endsWithNoCase(file, ".mkv") ||
                   endsWithNoCase(file, ".m4v") || endsWithNoCase(file, ".mts") || endsWithNoCase(file, ".png") ||
                   endsWithNoCase(file, ".jpg") || endsWithNoCase(file, ".jpeg") || endsWithNoCase(file, ".tif") ||
                   endsWithNoCase(file, ".tiff") || endsWithNoCase(file, ".bmp") || endsWithNoCase(file, ".gif");
    bool isImage = endsWithNoCase(file, ".png") || endsWithNoCase(file, ".jpg") || endsWithNoCase(file, ".jpeg") ||
                   endsWithNoCase(file, ".tif") || endsWithNoCase(file, ".tiff") || endsWithNoCase(file, ".bmp") ||
                   endsWithNoCase(file, ".gif");
    if (isImage) continue;  // stills have no sound
    if (isVideo && !videoAudio) continue;  // reference picture: its guide audio is not exported

    if (rendered == 0)
    {
      makeDir(dirOf(renderDir));
      makeDir(renderDir);
    }
    std::string base = safeName(stemOf(file[0] ? file : "item"));
    char tag[32];
    snprintf(tag, sizeof(tag), "_r%03d.wav", ++rendered);
    std::string dst = renderDir + SEP + base + tag;
    double fileOffset = 0;
    bool ok;
    if (varispeed || loops)
    {
      int nch = clampI(GetMediaSourceNumChannels(src), 1, 64);
      double t0 = 0;
      ok = renderAccessor(take, nch, projRate, dst, &t0, sign);
      // take accessors may use item-relative or project time
      double itemStart = (fabs(t0 - pos) < 1e-6 && pos > 0) ? pos : 0.0;
      fileOffset = mxD(0.0, itemStart - t0);
    }
    else
    {
      // rendered later, in the background, from a private copy of the source
      double a = mxD(0.0, offs - handles), b = mnD(srclen, offs + len + handles);
      PCM_source *dup = src->Duplicate();
      ok = dup != NULL && b > a;
      if (ok) tasks.push_back({ dup, a, b, sign, dst });
      else if (dup) delete dup;
      fileOffset = offs - a;
    }
    if (!ok)
    {
      failed++;
      removeFile(dst);
      continue;
    }
    renderedFiles.push_back(dst);
    items += (items.empty() ? "" : ",") + jsonStr(ig) + ":{\"file\":" + jsonStr(dst) + ",\"offset\":" + num(fileOffset) +
             (sign < 0 ? ",\"polarity_baked\":true" : "") + "}";
  }
  if (failed)
  {
    char m[160];
    snprintf(m, sizeof(m), "ReaAAF: %d item(s) could not be rendered (no audio?) and will be skipped.\n", failed);
    ShowConsoleMsg(m);
  }
  return "{\"items\":{" + items + "},\"tracks\":{" + tracks + "},\"takevol\":{" + takevol +
         "},\"selected_tracks\":[" + sel + "],\"markers\":[" + (markersOn ? tmarkers : std::string()) + "],\"skip_items\":[" + skips +
         "],\"fades\":{" + fades + "}}";
}

static void doExport()
{
  if (g_job)
  {
    ShowMessageBox("An AAF export is already running.", "ReaAAF", 0);
    return;
  }
  if (toolCommand().empty())
  {
    ShowMessageBox(NO_TOOL_MSG, "ReaAAF", 0);
    return;
  }
  char projfn[4096] = "";
  ReaProject *proj = EnumProjects(-1, projfn, sizeof(projfn));
  if (!proj) return;

  static const char *MEDIA[] = { "link", "mono", "embed" };
  std::vector<Field> f = {
    { Field::COMBO, "Media", { "Link original WAV files", "Copy as mono WAV files (Pro Tools)", "Embed audio in the AAF" }, getExtInt("x_media", 0), "" },
    { Field::COMBO, "Edit rate", { "Samples (sample accurate)", "Video frames (Avid style)" }, getExtInt("x_editrate", 0), "" },
    { Field::COMBO, "Stereo / multichannel", { "Split into mono tracks (Pro Tools, Avid)", "Multichannel clips (Resolve, Premiere)" }, getExtInt("x_stereo", 0), "" },
    { Field::COMBO, "Mix automation written", { "On tracks (AAF standard, Resolve)", "On clips: clip gain / pan (Pro Tools)" }, getExtInt("x_autoon", 0), "" },
    { Field::EDIT, "Handles (seconds)", {}, 0, getExt("x_handles", "2") },
    { Field::CHECK, "Render items AAF cannot describe (MP3, video, playrate, reverse, polarity...)", {}, getExtInt("x_render", 1), "" },
    { Field::CHECK, "Export volume / pan automation and clip gain envelopes", {}, getExtInt("x_auto", 1), "" },
    { Field::CHECK, "Export markers, regions and take markers", {}, getExtInt("x_markers", 1), "" },
    { Field::CHECK, "Include muted items (as disabled clips)", {}, getExtInt("x_muted", 1), "" },
    { Field::CHECK, "Only selected tracks", {}, getExtInt("x_selonly", 0), "" },
    { Field::CHECK, "Include video tracks (linked to the video files)", {}, getExtInt("x_video", 1), "" },
    { Field::CHECK, "Also export the audio of video items", {}, getExtInt("x_vaudio", 0), "" },
  };
  if (!optionsDialog("ReaAAF - Export AAF", f)) return;
  if (f[0].ival < 0 || f[0].ival > 2) f[0].ival = 0;
  double handles = atof(f[4].sval.c_str());
  if (handles < 0) handles = 0;
  setExt("x_media", std::to_string(f[0].ival));
  setExt("x_editrate", std::to_string(f[1].ival));
  setExt("x_stereo", std::to_string(f[2].ival));
  setExt("x_autoon", std::to_string(f[3].ival));
  setExt("x_handles", num(handles));
  setExt("x_render", std::to_string(f[5].ival));
  setExt("x_auto", std::to_string(f[6].ival));
  setExt("x_markers", std::to_string(f[7].ival));
  setExt("x_muted", std::to_string(f[8].ival));
  setExt("x_selonly", std::to_string(f[9].ival));
  setExt("x_video", std::to_string(f[10].ival));
  setExt("x_vaudio", std::to_string(f[11].ival));

  char name[512] = "";
  GetProjectName(proj, name, sizeof(name));
  std::string pname = stemOf(name);
  if (pname.empty()) pname = "Untitled";
  std::string initDir = projfn[0] ? dirOf(projfn) : getExt("lastdir", "");
  char out[4096] = "";
  if (!saveDialog(out, sizeof(out), initDir, pname)) return;
  setExt("lastdir", dirOf(out));

  // sample rate: the project's if it forces one, otherwise the converter uses the media's
  double srate = 0;
  bool forcedRate = GetSetProjectInfo(proj, "PROJECT_SRATE_USE", 0, false) > 0.5;
  if (forcedRate) srate = GetSetProjectInfo(proj, "PROJECT_SRATE", 0, false);
  double renderRate = srate;  // for playrate renders
  if (renderRate <= 0)
  {
    char b[64] = "";
    if (GetAudioDeviceInfo("SRATE", b, sizeof(b))) renderRate = atof(b);
  }
  if (renderRate <= 0) renderRate = 48000;

  // snapshot of the project (the real project file is not touched)
  std::string tmp = tempPath("export.rpp");
  Main_SaveProjectEx(proj, tmp.c_str(), 0);
  if (!fileExists(tmp))
  {
    ShowMessageBox("Could not write a temporary copy of the project.", "ReaAAF", 0);
    return;
  }

  // Link: renders stay next to the AAF (it points at them). Mono / embed: the converter copies them,
  // so they are rendered to a temporary folder that is removed afterwards.
  bool linkMode = f[0].ival == 0;
  std::string mediaDir = dirOf(out) + SEP + stemOf(out) + " Media";
  std::vector<std::string> renderedFiles;
  std::vector<RenderTask> tasks;
  std::string renderDir = linkMode ? mediaDir + SEP + "Rendered" : tempPath("renders");
  std::string side = buildSidecar(proj, renderDir, f[5].ival != 0, f[6].ival != 0, f[8].ival != 0,
                                  f[9].ival != 0, handles, (int)lround(renderRate), f[7].ival != 0, f[11].ival != 0,
                                  renderedFiles, tasks);
  int rendered = (int)renderedFiles.size();
  std::string sidePath = tempPath("export.json");
  writeFile(sidePath, side);

  bool drop = false;
  double fps = TimeMap_curFrameRate(proj, &drop);
  if (fps <= 0) fps = 25;
  char mediaPath[4096] = "";
  GetProjectPathEx(proj, mediaPath, sizeof(mediaPath));

  g_job = new ExportJob();
  g_job->tmpRpp = tmp;
  g_job->log = tempPath("export.log");
  g_job->sidecar = sidePath;
  g_job->out = out;
  g_job->rendered = rendered;
  g_job->renderedFiles = renderedFiles;
  g_job->renderDir = renderDir;
  g_job->keepRenders = f[0].ival == 0;
  g_job->tasks = tasks;
  auto &a = g_job->args;
  a = { "export", tmp, out, "--media", MEDIA[f[0].ival], "--name", pname, "--log", g_job->log, "--sidecar", sidePath,
        "--fps", num(fps), "--tc-offset", num(GetProjectTimeOffset(proj, false)), "--handles", num(handles) };
  if (forcedRate && srate > 0) { a.push_back("--srate"); a.push_back(num(srate)); }
  if (drop) a.push_back("--drop");
  if (f[1].ival == 1) a.push_back("--frame-edit-rate");
  a.push_back("--stereo"); a.push_back(f[2].ival ? "multi" : "split");
  a.push_back("--automation-on"); a.push_back(f[3].ival ? "clip" : "track");
  if (!f[6].ival) a.push_back("--no-automation");
  if (!f[7].ival) a.push_back("--no-markers");
  if (f[8].ival) a.push_back("--include-muted");
  if (f[9].ival) a.push_back("--selected-only");
  if (!f[10].ival) a.push_back("--no-video");
  if (projfn[0]) { a.push_back("--base-dir"); a.push_back(dirOf(projfn)); }
  if (mediaPath[0]) { a.push_back("--base-dir"); a.push_back(mediaPath); }

  g_job->state = 1;
  ExportJob *job = g_job;
  std::thread([job]() {
    for (auto &t : job->tasks)
    {
      if (!renderSource(t.src, t.a, t.b, t.dst, t.sign))
      {
        removeFile(t.dst);
        job->failedRenders.push_back(t.dst);
      }
      delete t.src;
      t.src = NULL;
      job->tasksDone++;
    }
    job->rc = runTool(job->args);
    job->state = 2;
  }).detach();
  if (tasks.empty()) ShowConsoleMsg("ReaAAF: writing AAF...\n");
  else
  {
    char m[128];
    snprintf(m, sizeof(m), "ReaAAF: rendering %d item(s) in the background, then writing the AAF...\n", (int)tasks.size());
    ShowConsoleMsg(m);
  }
}

static void onTimer()
{
  if (g_pendingRate.base)
  {
    FrameRate r = g_pendingRate;
    g_pendingRate = FrameRate();
    applyFrameRate(EnumProjects(-1, NULL, 0), r);
  }
  if (!g_job) return;
  if (g_job->state == 1 && !g_job->tasks.empty())
  {
    int d = g_job->tasksDone;
    if (d != g_job->tasksReported && d > 0)
    {
      g_job->tasksReported = d;
      char m[128];
      if (d < (int)g_job->tasks.size()) snprintf(m, sizeof(m), "ReaAAF: rendered %d / %d\n", d, (int)g_job->tasks.size());
      else snprintf(m, sizeof(m), "ReaAAF: rendering done, writing AAF...\n");
      ShowConsoleMsg(m);
    }
  }
  if (g_job->state != 2) return;
  ExportJob *job = g_job;
  g_job = NULL;
  std::string log = readFile(job->log);
  removeFile(job->log);
  removeFile(job->tmpRpp);
  removeFile(job->sidecar);
  showLog("ReaAAF export", log, false);
  if (job->rc != 0 || !job->keepRenders)
  {
    // mono/embed: the converter made its own copies; on failure nothing references them
    for (auto &r : job->renderedFiles) removeFile(r);
    removeDir(job->renderDir);
    if (job->keepRenders) removeDir(dirOf(job->renderDir));  // "<name> Media", only succeeds if empty
  }
  if (job->rc == 0)
  {
    int skipped = 0;
    for (size_t p = 0; (p = log.find("SKIP", p)) != std::string::npos; p += 4) skipped++;
    std::string m = "AAF written:\n" + job->out;
    if (job->rendered) m += "\n\n" + std::to_string(job->rendered) + " item(s) were rendered to WAV by REAPER.";
    if (log.find("WARN frame rate") != std::string::npos)
      m += "\n\nThe video files and the project have different frame rates, so timecode will not match the picture. "
           "Check Project Settings > Video, then export again.";
    if (skipped) m += "\n\n" + std::to_string(skipped) + " item(s) were skipped. Details in the ReaScript console.";
    ShowMessageBox(m.c_str(), "ReaAAF", 0);
  }
  else
    ShowMessageBox(job->rc == -1 ? NO_TOOL_MSG : "AAF export failed. See the ReaScript console for details.", "ReaAAF", 0);
  delete job;
}

// ================================================================== actions & menu
static bool hookCommand(int cmd, int flag)
{
  if (cmd && cmd == g_cmdExport) { doExport(); return true; }
  if (cmd && cmd == g_cmdImport) { doImportDialog(); return true; }
  return false;
}

static gaccel_register_t g_accExport = { { 0, 0, 0 }, "ReaAAF: Export project as AAF..." };
static gaccel_register_t g_accImport = { { 0, 0, 0 }, "ReaAAF: Import AAF..." };

static bool menuHasCmd(HMENU menu, int cmd)
{
  int n = GetMenuItemCount(menu);
  for (int i = 0; i < n; i++)
    if (GetMenuItemID(menu, i) == cmd) return true;
  return false;
}

static void insertOurItems(HMENU menu, int insertAt)
{
#ifdef _WIN32
  MENUITEMINFOA mi = {};
#define InsertMenuItemX InsertMenuItemA
#else
  MENUITEMINFO mi = {};
#define InsertMenuItemX InsertMenuItem
#endif
  mi.cbSize = sizeof(mi);
  mi.fMask = MIIM_TYPE | MIIM_ID;
  mi.fType = MFT_STRING;
  mi.wID = g_cmdImport;
  mi.dwTypeData = (char *)"Import AAF...";
  InsertMenuItemX(menu, insertAt, TRUE, &mi);
  mi.wID = g_cmdExport;
  mi.dwTypeData = (char *)"Export project as AAF...";
  InsertMenuItemX(menu, insertAt + 1, TRUE, &mi);
}

// Called when a menu is built (flag 0) and each time it is shown (flag 1). Other extensions
// (ReaTools, custom menu sets) can rebuild the File menu, so we check again every time it opens
// and put our two items back if they are missing. They are also always in the Extensions menu.
static void menuHook(const char *menuidstr, HMENU menu, int flag)
{
  if (!menuidstr || !menu) return;
  if (!strcmp(menuidstr, "Main extensions"))
  {
    if (!menuHasCmd(menu, g_cmdImport)) insertOurItems(menu, GetMenuItemCount(menu));
    return;
  }
  if (strcmp(menuidstr, "Main file")) return;
  if (menuHasCmd(menu, g_cmdImport)) return;
  int n = GetMenuItemCount(menu), insertAt = -1;
  for (int i = 0; i < n; i++)
    if (GetMenuItemID(menu, i) == 40015) { insertAt = i + 1; break; }  // after "Render..."
  if (insertAt < 0) insertAt = n > 2 ? n - 2 : n;
  insertOurItems(menu, insertAt);
}

extern "C" REAPER_PLUGIN_DLL_EXPORT int REAPER_PLUGIN_ENTRYPOINT(REAPER_PLUGIN_HINSTANCE hInstance,
                                                                  reaper_plugin_info_t *rec)
{
  g_hInst = hInstance;
  if (!rec) return 0;
  if (rec->caller_version != REAPER_PLUGIN_VERSION || !rec->GetFunc) return 0;
  if (REAPERAPI_LoadAPI(rec->GetFunc) != 0) return 0;  // REAPER too old

  p_projVarAddr = (void *(*)(ReaProject *, int))rec->GetFunc("projectconfig_var_addr");
  p_projVarOffs = (int (*)(const char *, int *))rec->GetFunc("projectconfig_var_getoffs");
  p_updateTimeline = (void (*)())rec->GetFunc("UpdateTimeline");
  p_markDirty = (void (*)(ReaProject *))rec->GetFunc("MarkProjectDirty");
  g_cmdExport = rec->Register("command_id", (void *)"REAAAF_EXPORT");
  g_cmdImport = rec->Register("command_id", (void *)"REAAAF_IMPORT");
  if (!g_cmdExport || !g_cmdImport) return 0;
  g_accExport.accel.cmd = (WORD)g_cmdExport;
  g_accImport.accel.cmd = (WORD)g_cmdImport;
  rec->Register("gaccel", &g_accExport);
  rec->Register("gaccel", &g_accImport);
  rec->Register("hookcommand", (void *)hookCommand);
  rec->Register("hookcustommenu", (void *)menuHook);
  if (auto addExt = (bool (*)())rec->GetFunc("AddExtensionsMainMenu")) addExt();
  rec->Register("projectimport", &g_import);
  rec->Register("timer", (void *)onTimer);
  return 1;
}
