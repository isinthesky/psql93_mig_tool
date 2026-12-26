#include "errors.h"
#include <fstream>

namespace dbmt {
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
string ErrorEntry::text() const {
    string result = time + "  |  " + operation;
    if (!partition.empty())
        result += "\r\n파티션  " + partition;
    if (!persisted)
        result += "\r\n로그 파일 저장 실패 · 현재 실행 중에만 표시됩니다.";
    return result + "\r\n\r\n" + message;
}
void ErrorLog::remember(ErrorEntry entry) {
    if (entries.size() == 500)
        entries.erase(entries.begin());
    entries.push_back(std::move(entry));
}
void ErrorLog::load(const fs::path &path) {
    std::error_code ec;
    auto size = fs::file_size(path, ec);
    if (ec && ec == std::errc::no_such_file_or_directory)
        return;
    std::ifstream input(path, std::ios::binary);
    if (ec || !input || size > 2 * 1024 * 1024) {
        remember({timestamp(), "로그 읽기", "", "파일 크기 또는 읽기 권한을 확인하세요.", false});
        return;
    }
    string line;
    unsigned bad = 0;
    while (std::getline(input, line)) {
        if (line.empty())
            continue;
        auto row = Json::parse(line, nullptr, false);
        if (!row.is_array() || row.size() != 4 ||
            !std::all_of(row.begin(), row.end(), [](auto &v) { return v.is_string(); })) {
            ++bad;
            continue;
        }
        remember({row[0], row[1], row[2], row[3]});
    }
    if (bad)
        remember({timestamp(), "로그 읽기", "", to_string(bad) + "개 손상된 항목을 건너뛰었습니다.", false});
}
ErrorLog::ErrorLog(const fs::path &directory) : file(directory / "errors.jsonl") {
    load(directory / "errors.previous.jsonl");
    load(file);
}
const ErrorEntry &ErrorLog::record(string operation, const std::exception &error, string partition) {
    ErrorEntry entry{timestamp(), std::move(operation), std::move(partition), diagnostic(error)};
    try {
        if (fs::exists(file) && fs::file_size(file) >= 1024 * 1024)
            fs::rename(file, file.parent_path() / "errors.previous.jsonl");
        std::ofstream out;
        out.exceptions(std::ios::failbit | std::ios::badbit);
        out.open(file, std::ios::app | std::ios::binary);
        out << Json::array({entry.time, entry.operation, entry.partition, entry.message}).dump() << '\n';
        out.close();
    } catch (const std::exception &) {
        entry.persisted = false;
    }
    remember(std::move(entry));
    return entries.back();
}
}
