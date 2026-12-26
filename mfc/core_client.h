#pragma once
#include "migration.h"

namespace dbmt::client {
void initialize();
std::optional<string> verifyLicense(const string &key, int64_t now);
string testConnection(const Json &endpoint, const string &password);
Json scan(const Json &plan, const Credentials &credentials, Progress &progress);
void migrate(Json &run, const Credentials &credentials, Progress &progress,
             const std::function<void(const Json &)> &checkpoint);
}
