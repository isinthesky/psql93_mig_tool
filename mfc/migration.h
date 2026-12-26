#pragma once
#include <nlohmann/json.hpp>
#include <atomic>
#include <functional>
#include <filesystem>
#include <memory>
#include <string>
#include <vector>
#include <stdexcept>
#include <algorithm>
#include <chrono>
#include <ctime>
#include <sstream>
#include <iomanip>

namespace dbmt {
using std::string;
using std::to_string;
using std::vector;
using Json = nlohmann::json;
namespace fs = std::filesystem;
struct AppError : std::runtime_error {
    using std::runtime_error::runtime_error;
};
struct Cancelled : AppError {
    Cancelled() : AppError("중지했습니다. 완료한 파티션은 유지됩니다.") {}
};
inline void require(bool ok, const string &message) {
    if (!ok)
        throw AppError(message);
}

struct Credentials {
    string source, target, phrase;
};
struct Progress {
    std::atomic<bool> stop{false};
    std::atomic<uint64_t> bytes{0}, rows{0}, totalRows{0};
    std::atomic<size_t> done{0}, total{0};
    std::function<void(string)> report;
    string stage;
    void check() const {
        if (stop)
            throw Cancelled();
    }
};

struct Kind {
    string code, parent;
    vector<string> columns;
    bool daily() const { return code == "PH" || code == "PS"; }
};
inline const vector<string> historyColumns{"path_id", "issued_date", "changed_value", "connection_status"};
inline const vector<Kind> kinds{
    {"PH", "point_history", historyColumns},
    {"PS", "point_sec_history", historyColumns},
    {"TH", "trend_history", historyColumns},
    {"ED", "energy_display", {"sensor_id", "issued_date", "station_id", "value", "co2", "cost"}},
    {"RT",
     "running_time_history",
     {"path_id", "issued_date", "save_type", "checked_time", "running_time", "accu_time", "running_count",
      "eng_value", "eng_accu_value", "previous_weight_value"}}};
struct Partition {
    Kind kind;
    string name, date;
    int64_t first, last;
    explicit Partition(const string &table);
};
string today();
string timestamp();
string testConnection(const Json &endpoint, const string &password);
Json scan(const Json &plan, const Credentials &secrets, Progress &progress);
void migrate(Json &run, const Credentials &secrets, Progress &progress,
             const std::function<void(const Json &)> &checkpoint);

class Store {
    struct Database;
    std::unique_ptr<Database> db;

  public:
    explicit Store(const fs::path &path);
    ~Store();
    void save(const string &category, const string &id, const Json &data);
    void erase(const string &category, const string &id);
    vector<Json> list(const string &category);
};
Json signedPayload(const string &key, const string &issuer);
string verifyLicense(const string &key);
}
