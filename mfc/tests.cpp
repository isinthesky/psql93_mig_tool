#include "archive.h"
#include "errors.h"
#include "license_clock.h"
#ifdef _WIN32
#include "core_client.h"
namespace engine = dbmt::client;
#else
namespace engine = dbmt;
#endif
#include <sqlite3.h>
#include <fstream>
#include <iostream>
using namespace dbmt;

static void rejected(const std::function<void()> &f) {
    try {
        f();
    } catch (const std::exception &) {
        return;
    }
    throw std::runtime_error("expected rejection");
}
int main(int argc, char **argv) try {
    require(argc == 2, "temporary directory required");
#ifdef _WIN32
    client::initialize();
#endif
    fs::path tmp = argv[1];
    fs::create_directories(tmp / "partitions");
    Store store(tmp / "store.sqlite");
    {
        ErrorLog log(tmp);
        require(log.recent().empty(), "empty log");
        sqlite3 *locked = nullptr;
        require(sqlite3_open((tmp / "store.sqlite").u8string().c_str(), &locked) == SQLITE_OK, "test db");
        require(sqlite3_exec(locked, "BEGIN EXCLUSIVE", nullptr, nullptr, nullptr) == SQLITE_OK, "lock");
        try {
            store.save("profile", "private", {{"name", "private"}});
        } catch (const AppError &e) {
            log.record("프로필 저장", e);
        }
        sqlite3_close(locked);
        require(log.recent().size() == 1 && log.recent()[0].message.find("SQLite 5") != string::npos,
                "busy log");
        log.record("입력 처리", std::runtime_error("private"));
        std::ofstream(tmp / "errors.jsonl", std::ios::app) << "bad line\n";
    }
    {
        ErrorLog reopened(tmp);
        require(reopened.recent().size() == 3 && reopened.recent()[0].operation == "프로필 저장",
                "persistent log");
        std::ifstream in(tmp / "errors.jsonl");
        string data((std::istreambuf_iterator<char>(in)), {});
        require(data.find("private") == string::npos, "secret in log");
        ErrorLog unwritable(tmp / "store.sqlite");
        require(!unwritable.record("이력 저장", AppError("테스트")).persisted, "memory fallback");
    }
    store.save("profiles", "한글", {{"name", "한글"}});
    require(store.list("profiles").at(0).at("name") == "한글", "profile read");
    store.erase("profiles", "한글");
    require(store.list("profiles").empty(), "profile delete");
    rejected([] { Partition bad("point_history_240230"); });
    rejected([] { Partition bad("point_history_240101;"); });
    require(Partition("energy_display_2402").last == Partition("point_history_240229").last, "leap month");
    constexpr int64_t midnight = 1798210800;
    Json period{{"iss", "2026-12-26"}, {"exp", "2026-12-26"}};
    LicenseClock initial{0, false};
    auto offline = initial.advance(midnight, {});
    require(offline.last == midnight && !offline.fromServer, "first offline activation");
    require(offline.advance(midnight, {}).last == midnight, "same second");
    rejected([&] { offline.advance(midnight - 1, {}); });
    rejected([&] { licenseExpiry(period, midnight - 1); });
    require(licenseExpiry(period, midnight) == "2026-12-26", "issuance KST");
    require(licenseExpiry(period, midnight + 86399) == "2026-12-26", "expiry day KST");
    require(!licenseExpiry(period, midnight + 86400), "expired KST");
    auto corrected = offline.advance(midnight + 86400, {}).advance(midnight + 86400, midnight);
    require(licenseExpiry(period, corrected.last) == "2026-12-26", "server corrects future clock");
    auto expired = offline.advance(midnight, midnight + 86400);
    require(!licenseExpiry(period, expired.last), "server expiry");
    rejected([&] { expired.advance(midnight, {}); });
    auto slowPC = expired.advance(expired.last - 149, {});
    require(!licenseExpiry(period, slowPC.last), "skew cannot restore expired key");
    rejected([&] { expired.advance(expired.last - 301, {}); });
    require(validLicenseDay("2024-02-29") && !validLicenseDay("2026-02-29") &&
                !validLicenseDay("2026-13-01") && !validLicenseDay("2026-1x-01"), "calendar validation");
    std::cout << "license clock ok" << std::endl;
    std::ifstream vectors("../db_migration_tool/tests/licensing/fixtures/dbmt1_vectors.json");
    auto fixture = Json::parse(vectors);
    string issuer = fixture.at("public_key_b32");
    for (auto &v : fixture.at("valid")) {
        require(signedPayload(v.at("key"), issuer) == v.at("expected"), "DBMT1 payload");
        rejected([&] { engine::verifyLicense(v.at("key"), std::time(nullptr)); });
    }
    for (auto &v : fixture.at("accepted_variants"))
        signedPayload(v.at("key"), issuer);
    for (auto &v : fixture.at("rejected"))
        rejected([&] { signedPayload(v.at("key"), issuer); });
    fs::copy_file("fixtures/python-v3.json", tmp / "manifest.json");
    std::ofstream(tmp / "partitions/point_history_240101.csv", std::ios::binary)
        << "1,1704034800000,\"HELLO,\nNEXT\",0\n";
    Json plan = {{"folder", tmp.u8string()}};
    rejected([&] { Archive a(plan, "bad", false); });
    Archive a(plan, "테스트용 아카이브", false);
    a.read(Partition("point_history_240101"), [](auto, int) {});
    std::ofstream(tmp / "partitions/point_history_240101.csv") << "tampered";
    rejected([&] { a.read(Partition("point_history_240101"), [](auto, int) {}); });
    std::cout << "unit ok\n";
    if (!std::getenv("DBMT_TEST_SOURCE_PORT"))
        return 0;
    auto endpoint = [](const char *port, string database) -> Json {
        return {{"host", "127.0.0.1"},
                {"port", std::getenv(port)},
                {"database", database},
                {"user", "dbmt"},
                {"tls", false}};
    };
    auto src = endpoint("DBMT_TEST_SOURCE_PORT", "dbmt_source");
    auto dst = endpoint("DBMT_TEST_TARGET_PORT", "dbmt_target");
    Credentials secret{std::getenv("DBMT_TEST_PASSWORD"), std::getenv("DBMT_TEST_PASSWORD"),
                       "테스트용 아카이브"};
    std::cout << engine::testConnection(src, secret.source) << " -> "
              << engine::testConnection(dst, secret.target) << "\n";
    Progress progress;
    progress.report = [](string msg) { std::cout << msg << std::endl; };
    plan = {{"source", src},
            {"target", dst},
            {"mode", "copy"},
            {"kinds", {"PH", "PS", "TH", "ED", "RT"}},
            {"start", "2024-01-01"},
            {"end", "2024-01-02"},
            {"folder", (tmp / "export").u8string()}};
    auto items = engine::scan(plan, secret, progress);
    require(items.size() == 5, "expected five partitions");
    auto save = [&](const Json &run) { store.save("tests", "run", run); };
    Json copy = {{"plan", plan}, {"items", items}};
    rejected([&] {
        engine::migrate(copy, secret, progress, [&](auto &run) {
            save(run);
            progress.stop = true;
        });
    });
    progress.stop = false;
    auto resume = store.list("tests").at(0);
    engine::migrate(resume, secret, progress, save);
    Json duplicate = {{"plan", plan}, {"items", items}};
    ErrorLog failures(tmp);
    string partition;
    progress.report = [&](string name) { partition = name; };
    try {
        engine::migrate(duplicate, secret, progress, save);
    } catch (const AppError &e) {
        failures.record(progress.stage, e, partition);
    }
    auto &failure = failures.recent().back();
    require(failure.operation == "대상 테이블 준비" && failure.partition == items.front().at("name") &&
                failure.message.find("이미 데이터") != string::npos,
            "duplicate diagnostics");
    plan["mode"] = "export";
    Json exporting = {{"plan", plan}, {"items", items}};
    engine::migrate(exporting, secret, progress, save);
    plan["mode"] = "import";
    plan["target"]["database"] = "dbmt_restore";
    Json importing = {{"plan", plan}, {"items", engine::scan(plan, secret, progress)}};
    auto csv = tmp / "export/partitions" / (importing.at("items").at(0).at("name").get<string>() + ".csv");
    auto original = fs::file_size(csv);
    std::ofstream(csv, std::ios::binary | std::ios::app) << "changed";
    rejected([&] { engine::migrate(importing, secret, progress, save); });
    require(!importing.at("items").at(0).contains("done"), "invalid checkpoint");
    fs::resize_file(csv, original);
    engine::migrate(importing, secret, progress, save);
    std::cout << "integration ok\n";
} catch (const std::exception &e) {
    std::cerr << e.what() << "\n";
    return 1;
}
