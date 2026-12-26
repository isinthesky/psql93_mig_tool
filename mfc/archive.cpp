#include <set>
#include "archive.h"
#include <openssl/evp.h>
#include <openssl/hmac.h>
#include <openssl/rand.h>
#include <fstream>
#ifdef _WIN32
#include <windows.h>
#endif

namespace dbmt {
static string hex(const unsigned char *bytes, size_t size) {
    string result;
    const char *digits = "0123456789abcdef";
    for (size_t i = 0; i < size; ++i) {
        result += digits[bytes[i] >> 4];
        result += digits[bytes[i] & 15];
    }
    return result;
}
static string sign(const string &key, const string &data) {
    unsigned char out[32];
    require(HMAC(EVP_sha256(), key.data(), int(key.size()),
                 reinterpret_cast<const unsigned char *>(data.data()), data.size(), out, nullptr) != nullptr,
            "HMAC 오류");
    return hex(out, 32);
}
string Archive::mac() const {
    Json body = doc;
    body.at("auth").erase("mac");
    const char domain[] = "psql93-migration-archive/manifest/hmac-sha256/v1";
    return sign(key, string(domain, sizeof(domain)) + body.dump());
}
void Archive::validatePath(const fs::path &path) const {
    require(!fs::is_symlink(path), "아카이브 링크를 사용할 수 없습니다.");
#ifdef _WIN32
    auto attrs = GetFileAttributesW(path.c_str());
    require(attrs == INVALID_FILE_ATTRIBUTES || !(attrs & FILE_ATTRIBUTE_REPARSE_POINT), "재분석 지점 거부");
#endif
}
Archive::Archive(const Json &plan, const string &phrase, bool create)
    : root(fs::u8path(plan.at("folder").get<string>())) {
    require(root.is_absolute() && !phrase.empty(), "절대 경로와 아카이브 암호가 필요합니다.");
    validatePath(root);
    validatePath(root / "partitions");
    auto file = root / "manifest.json";
    validatePath(file);
    bool existing = fs::exists(file);
    if (existing) {
        require(fs::file_size(file) < 64 * 1024 * 1024, "manifest 크기 오류");
        std::ifstream in(file, std::ios::binary);
        doc = Json::parse(in);
        require(doc.at("format") == "psql93-migration-archive" && doc.at("version") == 3 &&
                    doc.at("partitions").is_array(),
                "인증된 v3 아카이브만 허용됩니다.");
    } else {
        require(create, "manifest.json 없음");
        unsigned char random[16];
        require(RAND_bytes(random, 16) == 1, "난수 생성 실패");
        doc = {{"format", "psql93-migration-archive"},
               {"version", 3},
               {"revision", 0},
               {"created_at", timestamp()},
               {"source", {{"kind", "postgres"}, {"database", plan.at("source").at("database")}}},
               {"target", {{"kind", "file"}}},
               {"partitions", Json::array()},
               {"parent_tables", Json::object()},
               {"auth",
                {{"salt", hex(random, 16)},
                 {"iterations", 600000},
                 {"scheme", "hmac-sha256"},
                 {"kdf", "pbkdf2-sha256"}}}};
    }
    auto &auth = doc.at("auth");
    string encoded = auth.at("salt");
    auto rounds = auth.at("iterations").get<int64_t>();
    require(auth.at("scheme") == "hmac-sha256" && auth.at("kdf") == "pbkdf2-sha256" && rounds >= 1000 &&
                rounds <= 10000000 && encoded.size() >= 32 && encoded.size() <= 512 &&
                encoded.size() % 2 == 0 &&
                encoded.find_first_not_of("0123456789abcdefABCDEF") == string::npos,
            "인증 정보 오류");
    vector<unsigned char> salt;
    for (size_t i = 0; i < encoded.size(); i += 2)
        salt.push_back((unsigned char)std::stoi(encoded.substr(i, 2), nullptr, 16));
    key.resize(32);
    require(PKCS5_PBKDF2_HMAC(phrase.data(), int(phrase.size()), salt.data(), int(salt.size()), int(rounds),
                              EVP_sha256(), 32, reinterpret_cast<unsigned char *>(key.data())) == 1,
            "키 생성 실패");
    if (existing) {
        string expected = auth.at("mac");
        require(expected.size() == 64 && CRYPTO_memcmp(expected.data(), mac().data(), 64) == 0,
                "암호 또는 manifest 인증 실패");
        std::set<string> seen;
        for (auto &item : entries()) {
            Partition p(item.at("partition_name").get<string>());
            string path = item.at("file_path");
            std::replace(path.begin(), path.end(), '\\', '/');
            require(seen.insert(p.name).second && path == "partitions/" + p.name + ".csv" &&
                        item.at("parent_table") == p.kind.parent && item.at("columns") == p.kind.columns &&
                        item.at("table_type") == p.kind.code && item.at("from_timestamp") == p.first &&
                        item.at("to_timestamp") == p.last,
                    "파티션 정보 불일치");
        }
    } else
        auth["key_check"] = sign(key, "psql93-migration-archive/key-check/v1").substr(0, 32);
}
const Json &Archive::entry(const Partition &p) const {
    for (auto &item : entries())
        if (item.at("partition_name") == p.name)
            return item;
    throw std::runtime_error("아카이브 항목 없음");
}
Json Archive::schema(const Partition &p) const {
    return doc.at("parent_tables").at(p.kind.parent).at("columns");
}
class Digest {
    std::unique_ptr<EVP_MD_CTX, decltype(&EVP_MD_CTX_free)> ctx{EVP_MD_CTX_new(), EVP_MD_CTX_free};

  public:
    uint64_t bytes = 0;
    Digest() { require(ctx && EVP_DigestInit_ex(ctx.get(), EVP_sha256(), nullptr) == 1, "해시 초기화 실패"); }
    void update(const char *data, int n) {
        require(EVP_DigestUpdate(ctx.get(), data, n) == 1, "해시 갱신 실패");
        bytes += n;
    }
    string finish() {
        unsigned char data[32];
        require(EVP_DigestFinal_ex(ctx.get(), data, nullptr) == 1, "해시 오류");
        return hex(data, 32);
    }
};
void Archive::read(const Partition &p, const Writer &consume) const {
    auto &item = entry(p);
    auto file = root / "partitions" / (p.name + ".csv");
    validatePath(file);
    std::ifstream in(file, std::ios::binary);
    require(in.good(), "CSV 열기 실패");
    Digest digest;
    vector<char> buffer(65536);
    while (in.read(buffer.data(), buffer.size()) || in.gcount()) {
        digest.update(buffer.data(), int(in.gcount()));
        consume(buffer.data(), int(in.gcount()));
    }
    require(in.eof() && !in.bad() && item.at("bytes_written") == digest.bytes &&
                item.at("checksum_sha256") == digest.finish(),
            "CSV 체크섬 또는 크기 오류");
}
void Archive::write(const Partition &p, const Json &columns, uint64_t rows, const Producer &produce) {
    for (auto &item : entries())
        require(item.at("partition_name") != p.name, "이미 등록된 파티션");
    fs::create_directories(root / "partitions");
    auto relative = "partitions/" + p.name + ".csv";
    auto file = root / relative;
    require(!fs::exists(file), "기존 CSV 덮어쓰기 거부");
    auto manifest = root / "manifest.json";
    auto &parent = doc.at("parent_tables")[p.kind.parent];
    if (!parent.is_null())
        require(parent.at("columns") == columns, "부모 구조 불일치");
    parent = {{"table_type", p.kind.code},
              {"table_name", p.kind.parent},
              {"date_column", "issued_date"},
              {"date_is_timestamp", p.kind.code == "ED"},
              {"columns", columns}};
    auto staging = root / ".dbmt-staging";
    require(fs::create_directory(staging), "다른 내보내기 또는 중단된 임시 폴더 확인 필요");
    try {
        if (doc.at("auth").contains("mac")) {
            std::ifstream current(manifest, std::ios::binary);
            auto previous = Json::parse(current);
            require(previous.at("auth").at("mac") == doc.at("auth").at("mac"),
                    "다른 작업이 manifest를 변경했습니다.");
        } else
            require(!fs::exists(manifest), "다른 작업이 아카이브를 생성했습니다.");
        std::ofstream out;
        out.exceptions(std::ios::failbit | std::ios::badbit);
        out.open(staging / "data", std::ios::binary);
        Digest digest;
        produce([&](auto data, int n) {
            digest.update(data, n);
            out.write(data, n);
        });
        out.close();
        auto stamp = timestamp();
        doc["partitions"].push_back({{"partition_name", p.name},
                                     {"table_type", p.kind.code},
                                     {"parent_table", p.kind.parent},
                                     {"row_count", rows},
                                     {"file_path", relative},
                                     {"columns", p.kind.columns},
                                     {"from_timestamp", p.first},
                                     {"to_timestamp", p.last},
                                     {"bytes_written", digest.bytes},
                                     {"exported_at", stamp},
                                     {"verified_at", stamp},
                                     {"copy_method", "FILE_ARCHIVE_EXPORT"},
                                     {"checksum_sha256", digest.finish()},
                                     {"entry_version", 1}});
        doc["updated_at"] = stamp;
        doc["revision"] = doc.at("revision").get<uint64_t>() + 1;
        doc["auth"]["mac"] = mac();
        out.open(staging / "manifest", std::ios::binary);
        out << doc.dump(2);
        out.close();
#ifdef _WIN32
        require(MoveFileW((staging / "data").c_str(), file.c_str()) != 0, "CSV 게시 실패");
#else
        fs::create_hard_link(staging / "data", file);
#endif
        try {
            fs::rename(staging / "manifest", root / "manifest.json");
        } catch (...) {
            fs::remove(file);
            throw;
        }
    } catch (...) {
        fs::remove_all(staging);
        throw;
    }
    fs::remove_all(staging);
}
}
