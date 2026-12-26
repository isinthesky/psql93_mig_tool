#pragma once
#include "migration.h"

namespace dbmt {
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
}
