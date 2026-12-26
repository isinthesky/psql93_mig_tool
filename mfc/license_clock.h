#pragma once
#include "migration.h"
#include <optional>

namespace dbmt {
struct LicenseClock {
    int64_t last;
    bool fromServer;

    LicenseClock advance(int64_t local, std::optional<int64_t> server) const {
        if (server)
            return {*server, true};
        if (fromServer && local <= last && local >= last - 300)
            return *this;
        require(local >= last, "시스템 시각 역행 · PC 시각을 확인하거나 서버에 연결하세요.");
        return {local, false};
    }
};

inline bool validLicenseDay(const string &day) {
    if (day.size() != 10 || day[4] != '-' || day[7] != '-' ||
        day.find_first_not_of("0123456789-") != string::npos || std::count(day.begin(), day.end(), '-') != 2)
        return false;
    int year = std::stoi(day.substr(0, 4)), month = std::stoi(day.substr(5, 2)), d = std::stoi(day.substr(8));
    constexpr int days[] = {0,31,28,31,30,31,30,31,31,30,31,30,31};
    bool leap = year % 4 == 0 && (year % 100 != 0 || year % 400 == 0);
    return year > 0 && month > 0 && month <= 12 && d > 0 && d <= days[month] + (month == 2 && leap);
}

inline std::optional<string> licenseExpiry(const Json &payload, int64_t seconds) {
    require(seconds > 0 && seconds < 253402268400LL, "시스템 시각 확인 필요");
    std::time_t kst = seconds + 9 * 3600;
    std::tm date{};
#ifdef _WIN32
    require(gmtime_s(&date, &kst) == 0, "시스템 시각 확인 필요");
#else
    require(gmtime_r(&kst, &date) != nullptr, "시스템 시각 확인 필요");
#endif
    char day[11]{};
    require(std::strftime(day, sizeof(day), "%Y-%m-%d", &date) == 10, "시스템 시각 확인 필요");
    string issued = payload.at("iss"), expiry = payload.at("exp");
    require(validLicenseDay(issued) && validLicenseDay(expiry) && issued <= expiry, "라이선스 기간 오류");
    require(issued <= day, "라이선스 발급일 이전 · 시스템 시각 확인 필요");
    if (day > expiry)
        return std::nullopt;
    return expiry;
}
}
