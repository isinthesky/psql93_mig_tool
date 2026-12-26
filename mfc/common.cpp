#include "errors.h"

namespace dbmt {
static string localDate(const char *format) {
    auto now = std::time(nullptr);
    std::tm t{};
#ifdef _WIN32
    localtime_s(&t, &now);
#else
    localtime_r(&now, &t);
#endif
    std::ostringstream out;
    out << std::put_time(&t, format);
    return out.str();
}
string today() {
    return localDate("%Y-%m-%d");
}
string timestamp() {
    return localDate("%Y-%m-%dT%H:%M:%S");
}

string diagnostic(const std::exception &error) {
    if (dynamic_cast<const AppError *>(&error))
        return error.what();
    if (auto io = dynamic_cast<const std::system_error *>(&error))
        return "파일 또는 시스템 작업 실패 (코드 " + to_string(io->code().value()) +
               "). 경로·권한·디스크 공간을 확인하세요.";
    if (auto data = dynamic_cast<const Json::exception *>(&error))
        return "저장 데이터 형식 오류 (JSON " + to_string(data->id) +
               "). 프로필, 이력 또는 manifest를 확인하세요.";
    if (dynamic_cast<const std::bad_alloc *>(&error))
        return "메모리가 부족합니다.";
    return "처리 중 예기치 않은 오류가 발생했습니다.";
}
}
