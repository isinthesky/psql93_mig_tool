#pragma once
#include "migration.h"

namespace dbmt::client {
void initialize();
string verifyLicense(const string &key);
string testConnection(const Json &endpoint, const string &password);
Json scan(const Json &plan, const Credentials &credentials, Progress &progress);
void migrate(Json &run, const Credentials &credentials, Progress &progress,
             const std::function<void(const Json &)> &checkpoint);
}
