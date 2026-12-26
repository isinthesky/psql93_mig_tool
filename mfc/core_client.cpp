#include "core_client.h"
#include "core_api.h"
#include "build/core_digest.h"
#include <windows.h>
#include <bcrypt.h>
#include <array>

namespace dbmt::client {
static DbmtExecute execute = nullptr;

static void verifyFile(HANDLE file) {
    BCRYPT_ALG_HANDLE algorithm = nullptr;
    require(BCryptOpenAlgorithmProvider(&algorithm, BCRYPT_SHA256_ALGORITHM, nullptr, 0) == 0,
            "SHA-256 공급자 초기화 실패");
    auto closeProvider = [](void *alg) { BCryptCloseAlgorithmProvider(alg, 0); };
    std::unique_ptr<void, decltype(closeProvider)> provider(algorithm, closeProvider);
    BCRYPT_HASH_HANDLE hash = nullptr;
    require(BCryptCreateHash(algorithm, &hash, nullptr, 0, nullptr, 0, 0) == 0, "DLL 해시 초기화 실패");
    std::unique_ptr<void, decltype(&BCryptDestroyHash)> release(hash, BCryptDestroyHash);
    std::array<unsigned char, 65536> chunk;
    DWORD size;
    do {
        require(ReadFile(file, chunk.data(), DWORD(chunk.size()), &size, nullptr) != FALSE, "DLL 읽기 실패");
        if (size)
            require(BCryptHashData(hash, chunk.data(), size, 0) == 0, "DLL 해시 계산 실패");
    } while (size);
    unsigned char digest[32];
    require(BCryptFinishHash(hash, digest, sizeof(digest), 0) == 0 &&
                std::equal(std::begin(digest), std::end(digest), expectedDigest),
            "DBMTCore.dll이 설치본과 일치하지 않습니다. 프로그램을 다시 설치하세요.");
}
void initialize() {
    if (execute)
        return;
    wchar_t exe[MAX_PATH]{};
    auto n = GetModuleFileNameW(nullptr, exe, MAX_PATH);
    require(n && n < MAX_PATH, "실행 경로 확인 실패");
    auto path = fs::path(exe).parent_path() / "DBMTCore.dll";
    HANDLE file = CreateFileW(path.c_str(), GENERIC_READ, FILE_SHARE_READ, nullptr, OPEN_EXISTING,
                              FILE_ATTRIBUTE_NORMAL, nullptr);
    require(file != INVALID_HANDLE_VALUE, "DBMTCore.dll을 열 수 없습니다. 프로그램을 다시 설치하세요.");
    std::unique_ptr<void, decltype(&CloseHandle)> close(file, CloseHandle);
    verifyFile(file);
    auto module = LoadLibraryExW(path.c_str(), nullptr, LOAD_LIBRARY_SEARCH_SYSTEM32);
    require(module != nullptr, "DBMTCore.dll 로드 실패 · Windows 오류 " + to_string(GetLastError()));
    execute = reinterpret_cast<DbmtExecute>(GetProcAddress(module, "dbmt_execute_v1"));
    require(execute != nullptr, "호환되지 않는 DBMTCore.dll 버전입니다.");
}
struct Session {
    Progress *progress;
    Json *run;
    const std::function<void(const Json &)> *save;
    Json result;
    std::exception_ptr failure;
    bool completed = false;

    static int update(void *context, const DbmtProgress *value) noexcept {
        auto p = static_cast<Session *>(context)->progress;
        if (!p)
            return 0;
        p->bytes = value->bytes;
        p->rows = value->rows;
        p->totalRows = value->totalRows;
        p->done = value->done;
        p->total = value->total;
        return p->stop.load();
    }
    static int event(void *context, DbmtEvent type, const char *stage, const char *text) noexcept {
        auto &s = *static_cast<Session *>(context);
        if (s.failure)
            return -1;
        try {
            if (s.progress && *stage)
                s.progress->stage = stage;
            switch (type) {
            case DBMT_PARTITION:
                if (s.progress && s.progress->report)
                    s.progress->report(text);
                break;
            case DBMT_CHECKPOINT:
                require(s.run && s.save, "작업 이력 처리기 누락");
                *s.run = Json::parse(text);
                (*s.save)(*s.run);
                break;
            case DBMT_RESULT:
                s.result = Json::parse(text);
                s.completed = true;
                break;
            case DBMT_FAILURE:
                throw AppError(text);
            case DBMT_CANCELLED:
                throw Cancelled();
            default:
                throw AppError("알 수 없는 DLL 응답");
            }
            return 0;
        } catch (...) {
            s.failure = std::current_exception();
            return -1;
        }
    }
    Json call(const char *op, const string &payload, const Credentials &secret) {
        require(execute != nullptr, "이관 DLL 초기화 필요");
        DbmtCallbacks callbacks{this, update, event};
        int status = execute(op, payload.c_str(), secret.source.c_str(), secret.target.c_str(),
                             secret.phrase.c_str(), &callbacks);
        if (failure)
            std::rethrow_exception(failure);
        require(status == 0 && completed, "이관 DLL 응답 오류");
        return std::move(result);
    }
};
std::optional<string> verifyLicense(const string &key, int64_t now) {
    auto response = Session{}.call("license", Json{{"key", key}, {"now", now}}.dump(), {});
    if (response.is_null())
        return std::nullopt;
    return response.get<string>();
}
string testConnection(const Json &endpoint, const string &password) {
    return Session{}.call("connection", endpoint.dump(), {password, {}, {}}).get<string>();
}
Json scan(const Json &plan, const Credentials &secret, Progress &progress) {
    return Session{&progress}.call("scan", plan.dump(), secret);
}
void migrate(Json &run, const Credentials &secret, Progress &progress,
             const std::function<void(const Json &)> &save) {
    Session{&progress, &run, &save}.call("migrate", run.dump(), secret);
}
}
