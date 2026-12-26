#include <afxwin.h>
#include <afxole.h>
#include <afxcmn.h>
#include <afxdlgs.h>
#include <wincrypt.h>
#include <shlobj.h>
#include <future>
#include <mutex>
#include "errors.h"
#include "core_client.h"
#include "license_clock.h"
#include "server_time.h"
#include "resource.h"

using namespace dbmt;
static constexpr const char *kindCodes[] = {"PH", "PS", "TH", "ED", "RT"};
static CString wide(const string &s) {
    return CString(CA2W(s.c_str(), CP_UTF8));
}
static string utf8(const CString &s) {
    return string(CW2A(s, CP_UTF8));
}

static string protect(const string &data, bool encrypt) {
    DATA_BLOB src{DWORD(data.size()), reinterpret_cast<BYTE *>(const_cast<char *>(data.data()))}, dst{};
    BOOL ok =
        encrypt
            ? CryptProtectData(&src, nullptr, nullptr, nullptr, nullptr, CRYPTPROTECT_UI_FORBIDDEN, &dst)
            : CryptUnprotectData(&src, nullptr, nullptr, nullptr, nullptr, CRYPTPROTECT_UI_FORBIDDEN, &dst);
    require(ok != FALSE, "이 Windows 계정에서 보호 데이터를 열 수 없습니다.");
    string result(reinterpret_cast<char *>(dst.pbData), dst.cbData);
    LocalFree(dst.pbData);
    return result;
}
static Json sealed(const Json &record) {
    auto bytes = protect(record.dump(), true);
    return vector<unsigned char>(bytes.begin(), bytes.end());
}
static Json unseal(const Json &data) {
    auto bytes = data.get<vector<unsigned char>>();
    return Json::parse(protect(string(bytes.begin(), bytes.end()), false));
}

static string route(const Json &plan) {
    auto side = [&](string key) {
        if (!plan.contains(key))
            return plan.at("folder").get<string>();
        auto &e = plan.at(key);
        return e.at("user").get<string>() + "@" + e.at("host").get<string>() + ":" +
               e.at("port").get<string>() + "/" + e.at("database").get<string>() +
               (e.at("tls") == true ? " (TLS)" : " (평문)");
    };
    return side("source") + " → " + side("target");
}

class ErrorDialog final : public CDialog {
    const vector<ErrorEntry> &entries;
    CListCtrl list;

    void showEntry(int index) {
        const bool selected = index >= 0 && size_t(index) < entries.size();
        GetDlgItem(COPY_ERROR)->EnableWindow(selected);
        SetDlgItemText(ERROR_DETAIL, selected ? wide(entries[entries.size() - 1 - index].text())
                                              : CString(L"표시할 오류가 없습니다."));
    }
    BOOL OnInitDialog() override {
        CDialog::OnInitDialog();
        list.SubclassDlgItem(ERRORS_LIST, this);
        list.SetExtendedStyle(LVS_EX_FULLROWSELECT | LVS_EX_DOUBLEBUFFER | LVS_EX_LABELTIP);
        CRect rect;
        list.GetClientRect(rect);
        int width = rect.Width() - GetSystemMetrics(SM_CXVSCROLL) - 4;
        list.InsertColumn(0, L"발생 시각", LVCFMT_LEFT, width * 23 / 100);
        list.InsertColumn(1, L"작업 단계", LVCFMT_LEFT, width * 26 / 100);
        list.InsertColumn(2, L"파티션", LVCFMT_LEFT, width * 25 / 100);
        list.InsertColumn(3, L"내용", LVCFMT_LEFT, width * 26 / 100);
        for (auto it = entries.rbegin(); it != entries.rend(); ++it) {
            int i = list.InsertItem(list.GetItemCount(), wide(it->time));
            list.SetItemText(i, 1, wide(it->operation));
            list.SetItemText(i, 2, wide(it->partition));
            list.SetItemText(i, 3, wide(it->message));
        }
        if (!entries.empty())
            list.SetItemState(0, LVIS_SELECTED | LVIS_FOCUSED, LVIS_SELECTED | LVIS_FOCUSED);
        showEntry(0);
        return TRUE;
    }
    afx_msg void selectEntry(NMHDR *, LRESULT *result) {
        showEntry(list.GetNextItem(-1, LVNI_SELECTED));
        *result = 0;
    }
    afx_msg void copyEntry() {
        auto edit = GetDlgItem(ERROR_DETAIL);
        edit->SendMessage(EM_SETSEL, 0, -1);
        edit->SendMessage(WM_COPY);
        edit->SendMessage(EM_SETSEL, 0, 0);
    }
    DECLARE_MESSAGE_MAP()
  public:
    ErrorDialog(const ErrorLog &log, CWnd *owner) : CDialog(D_ERRORS, owner), entries(log.recent()) {}
};
BEGIN_MESSAGE_MAP(ErrorDialog, CDialog)
ON_NOTIFY(LVN_ITEMCHANGED, ERRORS_LIST, selectEntry)
ON_BN_CLICKED(COPY_ERROR, copyEntry)
END_MESSAGE_MAP()

static string operationName(int id) {
    switch (id) {
    case SAVE_PROFILE:
        return "프로필 저장";
    case DELETE_PROFILE:
        return "프로필 삭제";
    case REGISTER_BTN:
        return "라이선스 등록";
    case PROFILE:
        return "프로필 불러오기";
    case HISTORY_BOX:
        return "이력 불러오기";
    case START_BTN:
        return "이관 시작";
    case RESUME_BTN:
        return "이관 재개";
    case TEST_SRC:
        return "원본 연결 테스트";
    case TEST_DST:
        return "대상 연결 테스트";
    case SCAN_BTN:
        return "파티션 탐색";
    default:
        return "화면 처리";
    }
}

class MainDialog final : public CDialog {
    Store &store;
    ServerClock serverClock;
    bool skewReported = false;
    ErrorLog &errors;
    void failure(const string &stage, const std::exception &e, const string &partition = {}) {
        auto &entry = errors.record(stage, e, partition);
        set(STATUS_TXT, (entry.persisted ? "오류 로그 확인 · " : "로그 파일 저장 실패 · ") + entry.message);
    }
    CListCtrl tables;
    CProgressCtrl meter;
    vector<Json> profiles, history;
    Json scanned, items;
    std::future<string> worker;
    Progress progress;
    std::mutex guard;
    string detail;
    ULONGLONG started = 0;
    bool scanning = false;
    CComboBox &combo(int id) { return *static_cast<CComboBox *>(GetDlgItem(id)); }
    string get(int id) {
        CString s;
        GetDlgItemText(id, s);
        return utf8(s);
    }
    void set(int id, const string &s) { SetDlgItemText(id, wide(s)); }
    bool checked(int id) { return IsDlgButtonChecked(id) == BST_CHECKED; }
    void enable(int id, bool on) { GetDlgItem(id)->EnableWindow(on); }
    void controls() {
        bool idle = !worker.valid();
        int mode = combo(MODE_BOX).GetCurSel();
        for (int id = PROFILE; id <= REGISTER_BTN; ++id)
            if (GetDlgItem(id))
                enable(id, idle);
        enable(STOP_BTN, !idle);
        enable(ERROR_LOG_BTN, idle);
        if (!idle)
            return;
        for (int i = 0; i <= 6; ++i) {
            enable(SRC + i, mode != 2);
            enable(DST + i, mode != 1);
        }
        for (int i = FOLDER_BOX; i <= BROWSE; ++i)
            enable(i, mode != 0);
        enable(START_BTN, tables.GetItemCount() > 0);
        enable(RESUME_BTN, combo(HISTORY_BOX).GetCurSel() != CB_ERR);
    }
    Json endpoint(int id) {
        return {{"host", get(id)},
                {"port", get(id + 1)},
                {"database", get(id + 2)},
                {"user", get(id + 3)},
                {"tls", checked(id + 5)}};
    }
    Credentials credentials() {
        CString raw;
        GetDlgItemText(PHRASE, raw);
        CString normalized;
        if (!raw.IsEmpty()) {
            int len = NormalizeString(NormalizationC, raw, raw.GetLength(), nullptr, 0);
            require(len > 0, "파일 암호 문자 오류");
            int n = NormalizeString(NormalizationC, raw, raw.GetLength(), normalized.GetBuffer(len), len);
            normalized.ReleaseBuffer(n > 0 ? n : 0);
            require(n > 0, "파일 암호 정규화 실패");
        }
        return {get(SRC + 4), get(DST + 4), utf8(normalized)};
    }
    Json plan() {
        int mode = combo(MODE_BOX).GetCurSel();
        Json p = {{"mode", mode == 0   ? "copy"
                           : mode == 1 ? "export"
                                       : "import"},
                  {"name", get(NAME_BOX)},
                  {"start", get(FROM_DATE)},
                  {"end", get(TO_DATE)},
                  {"kinds", Json::array()}};
        for (int i = 0; i < 5; ++i)
            if (checked(KIND_PH + i))
                p["kinds"].push_back(kindCodes[i]);
        if (mode != 2)
            p["source"] = endpoint(SRC);
        if (mode != 1)
            p["target"] = endpoint(DST);
        if (mode != 0)
            p["folder"] = get(FOLDER_BOX);
        return p;
    }
    void load(const Json &p) {
        combo(MODE_BOX).SetCurSel(p.at("mode") == "copy" ? 0 : p.at("mode") == "export" ? 1 : 2);
        set(NAME_BOX, p.at("name"));
        set(FROM_DATE, p.at("start"));
        set(TO_DATE, p.at("end"));
        set(FOLDER_BOX, p.value("folder", ""));
        for (int id : {SRC, DST}) {
            auto e = p.value(id == SRC ? "source" : "target", Json::object());
            set(id, e.value("host", ""));
            set(id + 1, e.value("port", "5432"));
            set(id + 2, e.value("database", ""));
            set(id + 3, e.value("user", ""));
            set(id + 4, "");
            CheckDlgButton(id + 5, e.value("tls", true));
        }
        set(PHRASE, "");
        for (int i = 0; i < 5; ++i) {
            auto &types = p.at("kinds");
            CheckDlgButton(KIND_PH + i, std::find(types.begin(), types.end(), kindCodes[i]) != types.end());
        }
        tables.DeleteAllItems();
        controls();
    }
    void refresh() {
        auto &list = combo(PROFILE);
        list.ResetContent();
        profiles = store.list("profile");
        for (auto &p : profiles)
            list.AddString(wide(p.at("name")));
        auto &jobs = combo(HISTORY_BOX);
        jobs.ResetContent();
        history.clear();
        for (auto &record : store.list("job")) {
            auto run = unseal(record);
            history.push_back(run);
            auto label = run.at("time").get<string>() + "  " + run.at("status").get<string>() + "  " +
                         route(run.at("plan"));
            jobs.AddString(wide(label));
        }
        jobs.SetCurSel(-1);
        jobs.SendMessage(CB_SETCUEBANNER, 0,
                         reinterpret_cast<LPARAM>(L"이력 선택 후 접속 암호를 다시 입력하세요"));
        list.SendMessage(CB_SETCUEBANNER, 0, reinterpret_cast<LPARAM>(L"저장한 프로필"));
        controls();
    }
    void license(bool registering = false, bool startup = false) {
        auto records = store.list("license");
        if (startup && records.empty()) {
            set(LIC_STATUS, "제한 모드 · DBMT1 등록 필요");
            return;
        }
        require(registering || !records.empty(), "제한 모드 · DBMT1 등록 필요");
        set(LIC_STATUS, "라이선스 확인 필요");
        auto previous = records.empty() ? Json{{"last", 0}} : unseal(records.front());
        string key = registering ? get(LIC_KEY) : previous.at("key").get<string>();
        auto clocks = store.list("license-clock");
        auto saved = clocks.empty() ? previous : unseal(clocks.front());
        LicenseClock clock{saved.at("last").get<int64_t>(), saved.value("server", false)};
        auto server = serverClock.now();
        auto local = std::time(nullptr);
        bool skew = server && (local < *server - 300 || local > *server + 300);
        if (skew && !skewReported)
            errors.record("라이선스 시각 확인", AppError("PC와 서버의 시각 차이가 5분을 초과합니다. 서버 시각을 적용합니다."));
        skewReported = skew;
        auto next = clock.advance(local, server);
        auto expiry = client::verifyLicense(key, next.last);
        store.save("license-clock", "active", sealed({{"last", next.last}, {"server", next.fromServer}}));
        require(expiry.has_value(), "만료된 라이선스");
        store.save("license", "active", sealed({{"key", key}, {"last", next.last}}));
        set(LIC_STATUS, string(serverClock.source()) + " · " + *expiry + " 까지");
        set(LIC_KEY, "");
    }
    void begin(string stage, std::function<string()> work, bool isScan = false) {
        progress.stop = false;
        progress.bytes = 0;
        progress.rows = 0;
        progress.totalRows = 0;
        progress.done = 0;
        progress.total = 0;
        progress.stage = std::move(stage);
        scanning = isScan;
        started = GetTickCount64();
        detail.clear();
        set(STATUS_TXT, "연결 중…");
        meter.SetPos(0);
        worker = std::async(std::launch::async, std::move(work));
        controls();
    }
    void launch(Json run) {
        auto &selected = run.at("items");
        require(!selected.empty(), "파티션을 선택하세요.");
        string summary = route(run.at("plan")) + "\n" + to_string(selected.size()) + "개 파티션  ·  " +
                         selected.front().at("name").get<string>() + " ~ " +
                         selected.back().at("name").get<string>() +
                         "\n\n빈 대상에만 기록합니다. 계속하시겠습니까?";
        if (MessageBox(wide(summary), L"이관 확인", MB_YESNO | MB_DEFBUTTON2 | MB_ICONQUESTION) != IDYES)
            return;
        license();
        auto secret = credentials();
        tables.DeleteAllItems();
        begin("작업 이력 저장", [this, run = std::move(run), secret]() mutable -> string {
            auto save = [&](const Json &job) { store.save("job", job.at("id"), sealed(job)); };
            run["status"] = "진행 중";
            run.erase("message");
            save(run);
            try {
                client::migrate(run, secret, progress, save);
                progress.stage = "완료 이력 저장";
                run["status"] = "완료";
                save(run);
                return "완료 · " + to_string(run.at("items").size()) + "개 파티션 검증";
            } catch (const std::exception &e) {
                run["status"] = dynamic_cast<const Cancelled *>(&e) ? "중지" : "실패";
                run["message"] = diagnostic(e);
                try {
                    save(run);
                } catch (const std::exception &saveError) {
                    throw AppError(diagnostic(e) + " · 이력 저장도 실패했습니다. " + diagnostic(saveError));
                }
                throw;
            }
        });
    }
    void action(int id) {
        if (id == STOP_BTN) {
            progress.stop = true;
            set(STATUS_TXT, "중지 요청 중…");
            return;
        }
        if (worker.valid())
            return;
        switch (id) {
        case ERROR_LOG_BTN:
            ErrorDialog(errors, this).DoModal();
            break;
        case REGISTER_BTN:
            license(true);
            break;
        case SAVE_PROFILE: {
            license();
            string name = get(NAME_BOX);
            require(!name.empty(), "프로필 이름을 입력하세요.");
            store.save("profile", name, plan());
            refresh();
            break;
        }
        case DELETE_PROFILE:
            if (MessageBox(L"이 이름의 프로필을 삭제할까요?", L"프로필 삭제", MB_YESNO | MB_DEFBUTTON2) ==
                IDYES) {
                store.erase("profile", get(NAME_BOX));
                refresh();
            }
            break;
        case BROWSE: {
            CFolderPickerDialog picker;
            if (picker.DoModal() == IDOK)
                SetDlgItemText(FOLDER_BOX, picker.GetPathName());
            break;
        }
        case TEST_SRC:
        case TEST_DST: {
            int base = id == TEST_SRC ? SRC : DST;
            begin(operationName(id), [ep = endpoint(base), password = get(base + 4)] {
                return client::testConnection(ep, password) + " 연결 성공";
            });
            break;
        }
        case SCAN_BTN:
            tables.DeleteAllItems();
            scanned = plan();
            begin(
                operationName(id),
                [this, secret = credentials()] {
                    items = client::scan(scanned, secret, progress);
                    return to_string(items.size()) + "개 파티션 발견";
                },
                true);
            break;
        case SELECT_ALL:
        case SELECT_NONE:
            for (int i = 0; i < tables.GetItemCount(); ++i)
                tables.SetCheck(i, id == SELECT_ALL);
            break;
        case START_BTN: {
            require(scanned == plan(), "설정이 바뀌었습니다. 다시 탐색하세요.");
            Json selected = Json::array();
            for (int i = 0; i < tables.GetItemCount(); ++i)
                if (tables.GetCheck(i))
                    selected.push_back(items.at(i));
            GUID guid{};
            require(SUCCEEDED(CoCreateGuid(&guid)), "작업 번호 생성 오류");
            wchar_t key[40]{};
            StringFromGUID2(guid, key, 40);
            launch({{"id", utf8(key)}, {"time", timestamp()}, {"plan", scanned}, {"items", selected}});
            break;
        }
        case RESUME_BTN: {
            auto &run = history.at(combo(HISTORY_BOX).GetCurSel());
            require(run.at("status") != "완료", "이미 완료된 작업입니다.");
            require(plan() == run.at("plan"), "이력의 접속 정보가 변경됐습니다. 이력을 다시 선택하세요.");
            launch(run);
            break;
        }
        }
    }
    BOOL OnCommand(WPARAM w, LPARAM l) override {
        int id = LOWORD(w), event = HIWORD(w);
        try {
            if (event == CBN_SELCHANGE && !worker.valid()) {
                if (id == PROFILE) {
                    combo(HISTORY_BOX).SetCurSel(-1);
                    load(profiles.at(combo(id).GetCurSel()));
                }
                if (id == MODE_BOX)
                    controls();
                if (id == HISTORY_BOX) {
                    auto &run = history.at(combo(id).GetCurSel());
                    load(run.at("plan"));
                    set(STATUS_TXT, run.value("message", "이력 선택 · 비밀번호를 다시 입력하세요."));
                }
            } else if (event == BN_CLICKED && id >= PROFILE && id <= ERROR_LOG_BTN)
                action(id);
            else
                return CDialog::OnCommand(w, l);
        } catch (const std::exception &e) {
            failure(operationName(id), e);
            MessageBox(wide(diagnostic(e)), L"확인 필요", MB_ICONWARNING);
        }
        return TRUE;
    }
    void OnOK() override {}
    void OnCancel() override {
        if (worker.valid()) {
            set(STATUS_TXT, "중지 후 작업이 끝나면 종료하세요.");
            return;
        }
        CDialog::OnCancel();
    }
    afx_msg void OnTimer(UINT_PTR) {
        if (!worker.valid())
            return;
        double seconds = (GetTickCount64() - started) / 1000.0;
        if (worker.wait_for(std::chrono::seconds(0)) != std::future_status::ready) {
            std::lock_guard<std::mutex> lock(guard);
            CString status;
            auto rows = progress.rows.load(), totalRows = progress.totalRows.load();
            auto total = progress.total.load(), done = progress.done.load();
            status.Format(L"%s%s   %zu/%zu   %llu행   %.1f MB   %.2f MB/s   %.0f초",
                          progress.stop ? L"중지 중  " : L"", wide(detail).GetString(), done, total, rows,
                          progress.bytes.load() / 1048576.,
                          progress.bytes.load() / 1048576. / (seconds + .001), seconds);
            if (rows && rows < totalRows)
                status.AppendFormat(L"   약 %.0f초 남음", seconds * (totalRows - rows) / rows);
            SetDlgItemText(STATUS_TXT, status);
            if (total)
                meter.SetPos(int(done * 100 / total));
            return;
        }
        try {
            auto result = worker.get();
            if (scanning)
                for (auto &item : items) {
                    int i = tables.InsertItem(tables.GetItemCount(), wide(item.at("name")));
                    tables.SetItemText(i, 1, wide(item.at("rows").dump()));
                    tables.SetCheck(i);
                }
            meter.SetPos(100);
            set(STATUS_TXT, result);
        } catch (const Cancelled &e) {
            set(STATUS_TXT, e.what());
        } catch (const std::exception &e) {
            failure(progress.stage, e, detail);
        }
        try {
            refresh();
        } catch (const std::exception &e) {
            failure("프로필·이력 조회", e);
            controls();
        }
    }
    BOOL OnInitDialog() override {
        CDialog::OnInitDialog();
        SetIcon(AfxGetApp()->LoadIcon(D_ICON), TRUE);
        tables.SubclassDlgItem(TABLES, this);
        meter.SubclassDlgItem(METER, this);
        meter.SetRange32(0, 100);
        tables.SetExtendedStyle(LVS_EX_CHECKBOXES | LVS_EX_FULLROWSELECT | LVS_EX_DOUBLEBUFFER);
        CRect rect;
        tables.GetClientRect(rect);
        tables.InsertColumn(0, L"파티션 이름", LVCFMT_LEFT, rect.Width() * 2 / 3);
        tables.InsertColumn(1, L"행 수", LVCFMT_RIGHT, rect.Width() / 3 - 24);
        auto hint = [&](int id, const wchar_t *s) {
            GetDlgItem(id)->SendMessage(EM_SETCUEBANNER, TRUE, reinterpret_cast<LPARAM>(s));
        };
        hint(SRC, L"원본 서버 주소");
        hint(DST, L"대상 서버 주소");
        hint(LIC_KEY, L"DBMT1 키를 붙여 넣으세요");
        hint(FOLDER_BOX, L"아카이브 폴더 절대 경로");
        auto &modes = combo(MODE_BOX);
        for (auto s : {L"DB → DB", L"DB → 파일", L"파일 → DB"})
            modes.AddString(s);
        load({{"name", "기본"}, {"mode", "copy"}, {"start", today()}, {"end", today()}, {"kinds", {"PH"}}});
        progress.report = [this](string text) {
            std::lock_guard<std::mutex> lock(guard);
            detail = std::move(text);
        };
        try {
            license(false, true);
        } catch (const std::exception &e) {
            set(LIC_STATUS, diagnostic(e));
            failure("라이선스 조회", e);
        }
        try {
            refresh();
        } catch (const std::exception &e) {
            failure("프로필·이력 조회", e);
        }
        SetTimer(1, 250, nullptr);
        if (CString(AfxGetApp()->m_lpCmdLine).Trim() == L"/smoke") {
            bool ready = tables.GetSafeHwnd() && modes.GetCount() == 3 && checked(SRC + 5) &&
                         checked(DST + 5) && checked(KIND_PH) && !GetDlgItem(START_BTN)->IsWindowEnabled() &&
                         get(FROM_DATE) == today();
            if (ready)
                PostMessage(WM_CLOSE);
            else
                EndDialog(IDABORT);
        }
        return TRUE;
    }
    DECLARE_MESSAGE_MAP()
  public:
    MainDialog(Store &s, ErrorLog &log) : CDialog(D_MAIN), store(s), errors(log) {}
};
BEGIN_MESSAGE_MAP(MainDialog, CDialog)
ON_WM_TIMER()
END_MESSAGE_MAP()

class MigrationApp : public CWinApp {
    int result = 1;
    BOOL InitInstance() override {
        INITCOMMONCONTROLSEX init{sizeof(init), ICC_WIN95_CLASSES};
        InitCommonControlsEx(&init);
        CWinApp::InitInstance();
        if (!AfxOleInit())
            return FALSE;
        auto mutex = CreateMutexW(nullptr, FALSE, L"Local\\LGeTech.DBMT.MFC");
        if (!mutex || GetLastError() == ERROR_ALREADY_EXISTS)
            return FALSE;
        try {
            client::initialize();
            wchar_t dir[MAX_PATH]{};
            require(SUCCEEDED(SHGetFolderPathW(nullptr, CSIDL_LOCAL_APPDATA, nullptr, 0, dir)),
                    "AppData 오류");
            auto path = fs::path(dir) / "DBMigrationTool-MFC";
            if (CString(m_lpCmdLine).Trim() == L"/smoke")
                path /= "smoke";
            if (CString(m_lpCmdLine).Trim() == L"/ui-test")
                path /= "ui-test";
            fs::create_directories(path);
            ErrorLog log(path);
            std::unique_ptr<Store> store;
            try {
                store = std::make_unique<Store>(path / "migration.sqlite");
            } catch (const std::exception &e) {
                log.record("로컬 DB 열기", e);
                ErrorDialog(log, nullptr).DoModal();
                throw;
            }
            MainDialog dialog(*store, log);
            m_pMainWnd = &dialog;
            result = dialog.DoModal() == IDCANCEL ? 0 : 1;
            m_pMainWnd = nullptr;
        } catch (const std::exception &e) {
            if (CString(m_lpCmdLine).Trim() != L"/smoke")
                AfxMessageBox(wide(diagnostic(e)));
        }
        CloseHandle(mutex);
        return FALSE;
    }
    int ExitInstance() override {
        CWinApp::ExitInstance();
        return result;
    }
} app;
