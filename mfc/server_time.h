#pragma once
#include <windows.h>
#include <winhttp.h>
#include <cstdint>
#include <memory>
#include <optional>

namespace dbmt {
inline std::optional<int64_t> fetchServerTime() {
    using Handle = std::unique_ptr<void, decltype(&WinHttpCloseHandle)>;
    Handle session(WinHttpOpen(L"DBMigrationTool-MFC", WINHTTP_ACCESS_TYPE_NO_PROXY,
                               WINHTTP_NO_PROXY_NAME, WINHTTP_NO_PROXY_BYPASS, 0), WinHttpCloseHandle);
    DWORD tls = WINHTTP_FLAG_SECURE_PROTOCOL_TLS1_2;
    if (!session || !WinHttpSetTimeouts(session.get(), 800, 800, 1000, 1200) ||
        !WinHttpSetOption(session.get(), WINHTTP_OPTION_SECURE_PROTOCOLS, &tls, sizeof(tls)))
        return {};
    Handle host(WinHttpConnect(session.get(), L"license.lgetech.co.kr", INTERNET_DEFAULT_HTTPS_PORT, 0),
                WinHttpCloseHandle);
    if (!host)
        return {};
    Handle request(WinHttpOpenRequest(host.get(), L"GET", L"/lgetech-license/healthz", nullptr,
                                      WINHTTP_NO_REFERER, WINHTTP_DEFAULT_ACCEPT_TYPES,
                                      WINHTTP_FLAG_SECURE | WINHTTP_FLAG_REFRESH), WinHttpCloseHandle);
    DWORD disabled = WINHTTP_DISABLE_REDIRECTS | WINHTTP_DISABLE_COOKIES | WINHTTP_DISABLE_AUTHENTICATION;
    if (!request || !WinHttpSetOption(request.get(), WINHTTP_OPTION_DISABLE_FEATURE, &disabled, sizeof(disabled)) ||
        !WinHttpSetOption(request.get(), WINHTTP_OPTION_CLIENT_CERT_CONTEXT, WINHTTP_NO_CLIENT_CERT_CONTEXT, 0) ||
        !WinHttpSendRequest(request.get(), WINHTTP_NO_ADDITIONAL_HEADERS, 0, nullptr, 0, 0, 0) ||
        !WinHttpReceiveResponse(request.get(), nullptr))
        return {};
    DWORD status = 0, size = sizeof(status);
    if (!WinHttpQueryHeaders(request.get(), WINHTTP_QUERY_STATUS_CODE | WINHTTP_QUERY_FLAG_NUMBER,
                             nullptr, &status, &size, nullptr) || status != 200)
        return {};
    SYSTEMTIME date{};
    FILETIME file{};
    size = sizeof(date);
    if (!WinHttpQueryHeaders(request.get(), WINHTTP_QUERY_DATE | WINHTTP_QUERY_FLAG_SYSTEMTIME,
                             nullptr, &date, &size, nullptr) || date.wYear < 2020 ||
        !SystemTimeToFileTime(&date, &file))
        return {};
    ULARGE_INTEGER ticks{};
    ticks.LowPart = file.dwLowDateTime;
    ticks.HighPart = file.dwHighDateTime;
    return int64_t(ticks.QuadPart / 10000000) - 11644473600LL;
}

class ServerClock {
    std::optional<int64_t> anchor;
    ULONGLONG sampled = 0, retry = 0;
    bool reachable = false;

public:
    const char *source() const {
        if (!anchor)
            return "오프라인";
        return reachable ? "서버 기준" : "서버 추정";
    }

    std::optional<int64_t> now() {
        auto tick = GetTickCount64();
        if (tick >= retry) {
            auto result = fetchServerTime();
            tick = GetTickCount64();
            reachable = result.has_value();
            retry = tick + (result ? 300000 : 60000);
            if (result) {
                anchor = result;
                sampled = tick;
            }
        }
        if (!anchor)
            return {};
        return *anchor + (tick - sampled) / 1000;
    }
};
}
