#pragma once
#include "migration.h"

namespace dbmt {
struct ErrorEntry {
    string time, operation, partition, message;
    bool persisted = true;
    string text() const;
};
string diagnostic(const std::exception &error);

class ErrorLog {
    fs::path file;
    vector<ErrorEntry> entries;
    void load(const fs::path &path);
    void remember(ErrorEntry entry);

  public:
    explicit ErrorLog(const fs::path &directory);
    const vector<ErrorEntry> &recent() const { return entries; }
    const ErrorEntry &record(string operation, const std::exception &error, string partition = {});
};
}
