#include "core_api.h"
#include "errors.h"
#include <string_view>

using namespace dbmt;

extern "C" __declspec(dllexport) int dbmt_execute_v1(const char *command, const char *payload,
                                                     const char *source, const char *target,
                                                     const char *phrase,
                                                     const DbmtCallbacks *callbacks) noexcept {
    if (!command || !payload || !source || !target || !phrase || !callbacks || !callbacks->event ||
        !callbacks->update)
        return -1;
    Progress progress;
    auto emit = [&](DbmtEvent type, const string &value) {
        return callbacks->event(callbacks->context, type, progress.stage.c_str(), value.c_str());
    };
    try {
        auto update = [&] {
            DbmtProgress value{progress.bytes.load(), progress.rows.load(), progress.totalRows.load(),
                               progress.done.load(), progress.total.load()};
            return callbacks->update(callbacks->context, &value) != 0;
        };
        progress.cancelled = update;
        progress.report = [&](const string &name) {
            require(emit(DBMT_PARTITION, name) == 0, "진행 상태 전달 실패");
        };
        std::string_view op(command);
        Credentials secrets{source, target, phrase};
        Json result;
        if (op == "license") {
            auto request = Json::parse(payload);
            auto expiry = verifyLicense(request.at("key"), request.at("now"));
            if (expiry)
                result = *expiry;
        } else if (op == "connection")
            result = testConnection(Json::parse(payload), source);
        else if (op == "scan")
            result = scan(Json::parse(payload), secrets, progress);
        else if (op == "migrate") {
            Json run = Json::parse(payload);
            migrate(run, secrets, progress, [&](const Json &job) {
                require(emit(DBMT_CHECKPOINT, job.dump()) == 0, "이력 저장 실패");
            });
        } else
            throw AppError("지원하지 않는 작업입니다.");
        update();
        return emit(DBMT_RESULT, result.dump());
    } catch (const Cancelled &e) {
        return callbacks->event(callbacks->context, DBMT_CANCELLED, progress.stage.c_str(), e.what());
    } catch (const std::exception &e) {
        try {
            return emit(DBMT_FAILURE, diagnostic(e));
        } catch (...) {
            return -1;
        }
    } catch (...) {
        return -1;
    }
}
