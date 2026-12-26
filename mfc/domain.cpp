#include "migration.h"
#include <sqlite3.h>
#include <openssl/evp.h>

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

static int64_t midnight(std::tm &t) {
#ifdef _WIN32
    auto seconds = _mkgmtime64(&t);
#else
    auto seconds = timegm(&t);
#endif
    return (seconds - 9 * 3600LL) * 1000;
}

Partition::Partition(const string &table) : name(table) {
    auto pos = name.rfind('_');
    auto it =
        std::find_if(kinds.begin(), kinds.end(), [&](auto &k) { return k.parent == name.substr(0, pos); });
    require(it != kinds.end(), "지원하지 않는 파티션");
    kind = *it;
    auto suffix = name.substr(pos + 1);
    require(suffix.size() == (kind.daily() ? 6 : 4) && suffix.find_first_not_of("0123456789") == string::npos,
            "파티션 이름 오류");
    if (!kind.daily())
        suffix += "01";
    std::tm t{};
    t.tm_year = 100 + std::stoi(suffix.substr(0, 2));
    t.tm_mon = std::stoi(suffix.substr(2, 2)) - 1;
    t.tm_mday = std::stoi(suffix.substr(4));
    first = midnight(t);
    std::ostringstream formatted;
    formatted << std::put_time(&t, "%y%m%d");
    require(formatted.str() == suffix, "파티션 날짜 오류");
    date = "20" + suffix.substr(0, 2) + "-" + suffix.substr(2, 2) + "-" + suffix.substr(4);
    if (kind.daily())
        ++t.tm_mday;
    else
        ++t.tm_mon;
    last = midnight(t) - 1;
}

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

static vector<unsigned char> base32(const string &text) {
    const string alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567";
    unsigned bits = 0, buffer = 0;
    vector<unsigned char> bytes;
    for (char ch : text) {
        auto n = alphabet.find(ch);
        require(n != string::npos, "DBMT1 문자 오류");
        buffer = (buffer << 5) | unsigned(n);
        bits += 5;
        if (bits >= 8) {
            bits -= 8;
            bytes.push_back(static_cast<unsigned char>(buffer >> bits));
        }
    }
    require(bits < 5 && (buffer & ((1u << bits) - 1)) == 0, "DBMT1 길이 오류");
    return bytes;
}

Json signedPayload(const string &key, const string &issuer) {
    require(key.size() <= 16384, "DBMT1 길이 오류");
    string text;
    for (unsigned char c : key)
        if (std::isalnum(c))
            text += char(std::toupper(c));
    require(text.size() > 108 && text.substr(0, 5) == "DBMT1", "DBMT1 키를 등록하세요.");
    auto raw = base32(text.substr(5, text.size() - 108));
    auto sig = base32(text.substr(text.size() - 103));
    auto pub = base32(issuer);
    std::unique_ptr<EVP_PKEY, decltype(&EVP_PKEY_free)> pk(
        EVP_PKEY_new_raw_public_key(EVP_PKEY_ED25519, nullptr, pub.data(), pub.size()), EVP_PKEY_free);
    std::unique_ptr<EVP_MD_CTX, decltype(&EVP_MD_CTX_free)> ctx(EVP_MD_CTX_new(), EVP_MD_CTX_free);
    require(pk && ctx && EVP_DigestVerifyInit(ctx.get(), nullptr, nullptr, nullptr, pk.get()) == 1 &&
                EVP_DigestVerify(ctx.get(), sig.data(), sig.size(), raw.data(), raw.size()) == 1,
            "DBMT1 서명 오류");
    auto payload = Json::parse(raw);
    require(payload.at("v") == 1 && payload.at("cust").is_string() && payload.at("lic").is_string() &&
                payload.at("iss").is_string() && payload.at("exp").is_string(),
            "DBMT1 형식 오류");
    return payload;
}
string verifyLicense(const string &key) {
    auto payload = signedPayload(key, "NIVHG532XSXX7YERKROEOP3SKSP5VNODHIJ7URFKQ43Y747KR5DQ");
    string expiry = payload.at("exp");
    require(expiry.size() == 10 && today() <= expiry, "만료되었거나 지원하지 않는 라이선스");
    return expiry;
}
}
