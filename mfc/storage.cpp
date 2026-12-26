#include "migration.h"
#include <sqlite3.h>

namespace dbmt {
struct Store::Database {
    sqlite3 *handle = nullptr;
    ~Database() { sqlite3_close(handle); }
    void check(int result, int expected, const char *action) {
        if (result != expected)
            throw AppError(string(action) + " (SQLite " + to_string(result) + " · " + sqlite3_errstr(result) +
                           ")");
    }
    using Statement = std::unique_ptr<sqlite3_stmt, decltype(&sqlite3_finalize)>;
    Statement prepare(const char *sql, vector<string> args = {}) {
        sqlite3_stmt *raw = nullptr;
        check(sqlite3_prepare_v2(handle, sql, -1, &raw, nullptr), SQLITE_OK, "이력 조회 준비 실패");
        Statement stmt(raw, sqlite3_finalize);
        int index = 1;
        for (auto &arg : args)
            check(sqlite3_bind_text(raw, index++, arg.c_str(), -1, SQLITE_TRANSIENT), SQLITE_OK,
                  "저장 값 오류");
        return stmt;
    }
    void write(const char *sql, vector<string> args = {}) {
        auto stmt = prepare(sql, args);
        check(sqlite3_step(stmt.get()), SQLITE_DONE, "로컬 기록 실패. 디스크와 대상 커밋을 확인하세요.");
    }
};
Store::Store(const fs::path &path) : db(std::make_unique<Database>()) {
    db->check(sqlite3_open(path.u8string().c_str(), &db->handle), SQLITE_OK, "로컬 DB 열기 실패");
    db->write("CREATE TABLE IF NOT EXISTS records(category TEXT,id TEXT,body TEXT, UNIQUE(category,id))");
}
Store::~Store() = default;
void Store::save(const string &category, const string &id, const Json &data) {
    db->write("INSERT OR REPLACE INTO records VALUES(?,?,?)", {category, id, data.dump()});
}
void Store::erase(const string &category, const string &id) {
    db->write("DELETE FROM records WHERE category=? AND id=?", {category, id});
}
vector<Json> Store::list(const string &category) {
    auto stmt = db->prepare("SELECT body FROM records WHERE category=? ORDER BY rowid DESC", {category});
    vector<Json> result;
    int rc;
    while ((rc = sqlite3_step(stmt.get())) == SQLITE_ROW)
        result.push_back(Json::parse(reinterpret_cast<const char *>(sqlite3_column_text(stmt.get(), 0))));
    db->check(rc, SQLITE_DONE, "로컬 기록 조회 오류");
    return result;
}

}
