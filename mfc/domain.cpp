#include "partitions.h"
#include <openssl/evp.h>

namespace dbmt {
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
