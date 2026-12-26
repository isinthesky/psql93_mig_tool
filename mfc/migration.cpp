#include "archive.h"
#include <libpq-fe.h>
#include <set>

namespace dbmt {
using Result = std::unique_ptr<PGresult, decltype(&PQclear)>;
class Db {
    std::unique_ptr<PGconn, decltype(&PQfinish)> conn{nullptr, PQfinish};
    Result checked(PGresult *raw, ExecStatusType expected) {
        Result r(raw, PQclear);
        require(raw != nullptr, "DB 연결 종료");
        if (PQresultStatus(raw) != expected) {
            auto code = PQresultErrorField(raw, PG_DIAG_SQLSTATE);
            string state = code ? code : "";
            if (state.size() != 5 ||
                state.find_first_not_of("0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ") != string::npos)
                throw AppError("DB 연결 상태와 대상 커밋 여부를 확인하세요.");
            string cause = "PostgreSQL 오류";
            if (state == "23505")
                cause = "고유 키 중복";
            if (state == "23514")
                cause = "파티션 범위 또는 CHECK 제약 위반";
            if (state == "23502")
                cause = "필수 열에 NULL이 포함되어 있습니다.";
            if (state == "42501")
                cause = "DB 접근 권한 부족";
            if (state == "42P01")
                cause = "테이블 없음";
            if (state == "55P03")
                cause = "테이블 잠금 대기 시간 초과";
            throw AppError(cause + " (SQLSTATE " + state + ")");
        }
        return r;
    }

  public:
    Db(const Json &ep, const string &password, bool source) {
        string host = ep.at("host"), port = ep.at("port"), database = ep.at("database"), user = ep.at("user");
        require(!host.empty() && host.find_first_of(",/\\") == string::npos && !user.empty() &&
                    !database.empty() && !port.empty() && port.size() <= 5 &&
                    port.find_first_not_of("0123456789") == string::npos && std::stoi(port) > 0 &&
                    std::stoi(port) <= 65535,
                "접속 정보와 포트 확인 필요");
        const char *keys[] = {"host",
                              "port",
                              "dbname",
                              "user",
                              "password",
                              "sslmode",
                              "connect_timeout",
                              "options",
                              "client_encoding",
                              nullptr};
        const char *options = "-c search_path=pg_catalog -c DateStyle=ISO,YMD -c TimeZone=Asia/Seoul -c "
                              "lock_timeout=30000 -c extra_float_digits=3";
        const char *values[] = {
            host.c_str(), port.c_str(),     database.c_str(),
            user.c_str(), password.c_str(), ep.at("tls").get<bool>() ? "verify-full" : "disable",
            "10",         options,          "UTF8",
            nullptr};
        conn.reset(PQconnectdbParams(keys, values, 0));
        require(conn && PQstatus(conn.get()) == CONNECTION_OK,
                "DB 연결 실패. 주소, 인증 및 TLS 인증서를 확인하세요.");
        require(PQserverVersion(conn.get()) >= 90300, "PostgreSQL 9.3 이상 필요");
        if (source)
            exec("SET default_transaction_read_only=on");
        if (PQserverVersion(conn.get()) >= 90500)
            exec("SET row_security=off");
    }
    void exec(const string &sql) { checked(PQexec(conn.get(), sql.c_str()), PGRES_COMMAND_OK); }
    Result query(const string &sql) { return checked(PQexec(conn.get(), sql.c_str()), PGRES_TUPLES_OK); }
    string value(const string &sql) {
        auto r = query(sql);
        require(PQntuples(r.get()) == 1 && !PQgetisnull(r.get(), 0, 0), "단일 결과 필요");
        return PQgetvalue(r.get(), 0, 0);
    }
    bool exists(const string &table) {
        return value("SELECT EXISTS(SELECT 1 FROM pg_class WHERE relnamespace=(SELECT oid FROM pg_namespace "
                     "WHERE nspname='public') AND relname='" +
                     table + "' AND relkind='r')") == "t";
    }
    uint64_t count(const Partition &p) {
        return std::stoull(value("SELECT count(*) FROM ONLY public." + p.name));
    }
    void send(const Partition &p, const Writer &consume, uint64_t expected) {
        checked(PQexec(conn.get(), ("COPY (SELECT * FROM ONLY public." + p.name +
                                    ") TO STDOUT WITH (FORMAT csv,ENCODING 'UTF8')")
                                       .c_str()),
                PGRES_COPY_OUT);
        for (;;) {
            char *data = nullptr;
            int n = PQgetCopyData(conn.get(), &data, 0);
            if (n == -1)
                break;
            require(n > 0, "원본 COPY 실패");
            std::unique_ptr<char, decltype(&PQfreemem)> buffer(data, PQfreemem);
            consume(data, n);
        }
        finish(expected);
    }
    void receive(const Partition &p, const Producer &produce, uint64_t expected) {
        checked(PQexec(conn.get(),
                       ("COPY public." + p.name + " FROM STDIN WITH (FORMAT csv,ENCODING 'UTF8')").c_str()),
                PGRES_COPY_IN);
        produce([&](const char *data, int n) {
            require(PQputCopyData(conn.get(), data, n) == 1, "대상 COPY 오류");
        });
        require(PQputCopyEnd(conn.get(), nullptr) == 1, "COPY 종료 오류");
        finish(expected);
        require(count(p) == expected, "대상 행 수 불일치");
    }
    void finish(uint64_t rows) {
        auto r = checked(PQgetResult(conn.get()), PGRES_COMMAND_OK);
        string count = PQcmdTuples(r.get());
        require((count.empty() || count == to_string(rows)) && !PQgetResult(conn.get()), "COPY 행 수 불일치");
    }
};
string testConnection(const Json &ep, const string &password) {
    return "PostgreSQL " + Db(ep, password, true).value("SHOW server_version");
}

static Json columns(Db &db, const string &table) {
    auto r = db.query(
        "SELECT column_name,data_type,character_maximum_length,is_nullable FROM information_schema.columns "
        "WHERE table_schema='public' AND table_name='" +
        table + "' ORDER BY ordinal_position");
    Json cols = Json::array();
    for (int i = 0; i < PQntuples(r.get()); ++i) {
        auto val = [&](int col) { return string(PQgetvalue(r.get(), i, col)); };
        cols.push_back(
            {{"name", val(0)},
             {"data_type", val(1)},
             {"is_nullable", val(3)},
             {"character_maximum_length", val(2).empty() ? Json(nullptr) : Json(std::stoi(val(2)))},
             {"column_default", nullptr}});
    }
    return cols;
}
static string definitions(const Kind &k, const Json &cols) {
    static const std::set<string> types{"integer",   "bigint",           "smallint",
                                        "real",      "double precision", "numeric",
                                        "text",      "boolean",          "timestamp without time zone",
                                        "character", "character varying"};
    require(cols.size() == k.columns.size(), "컬럼 수 불일치");
    string ddl;
    for (size_t i = 0; i < cols.size(); ++i) {
        auto &c = cols.at(i);
        auto name = k.columns.at(i);
        string type = c.at("data_type");
        require(c.at("name") == name && types.count(type) &&
                    (name != "issued_date" ||
                     type == (k.code == "ED" ? "timestamp without time zone" : "bigint")),
                "지원하지 않는 열 구조");
        if (!c.at("character_maximum_length").is_null()) {
            int len = c.at("character_maximum_length");
            require((type == "character" || type == "character varying") && len > 0 && len <= 10485760,
                    "문자열 길이 오류");
            type += "(" + to_string(len) + ")";
        }
        if (i)
            ddl += ",";
        ddl += name + " " + type + (c.at("is_nullable") == "NO" ? " NOT NULL" : "");
    }
    return ddl;
}
static void metadata(Db &db, const Partition &p, bool create) {
    if (!db.exists("partition_table_info")) {
        if (!create)
            return;
        db.exec("CREATE TABLE public.partition_table_info(table_name varchar(100) NOT NULL,table_data "
                "varchar(10) NOT NULL,"
                "from_date bigint NOT NULL,to_date bigint NOT NULL,use_flag boolean NOT NULL,save_date "
                "timestamp NOT NULL,cluster_index boolean DEFAULT false)");
    }
    string first = to_string(p.first), last = to_string(p.last);
    auto r =
        db.query("SELECT table_data='" + p.kind.code + "' AND from_date=" + first + " AND to_date=" + last +
                 " AND use_flag FROM ONLY public.partition_table_info WHERE table_name='" + p.name + "'");
    if (PQntuples(r.get())) {
        require(PQntuples(r.get()) == 1 && string(PQgetvalue(r.get(), 0, 0)) == "t",
                "파티션 메타데이터 불일치");
    } else if (create)
        db.exec("INSERT INTO "
                "public.partition_table_info(table_name,table_data,from_date,to_date,use_flag,save_date,"
                "cluster_index) VALUES('" +
                p.name + "','" + p.kind.code + "'," + first + "," + last + ",true,localtimestamp," +
                (p.kind.code == "RT" ? "false" : "true") + ")");
}
static void prepare(Db &db, const Partition &p, const Json &cols) {
    auto &k = p.kind;
    string parent = "public." + k.parent, child = "public." + p.name;
    string fields = definitions(k, cols);
    bool exists = db.exists(p.name);
    if (!db.exists(k.parent)) {
        require(!exists, "기존 자식 테이블의 부모 누락");
        db.exec("CREATE TABLE " + parent + "(" + fields + ")");
        db.exec("CREATE INDEX ON " + parent + "(" + (k.code == "ED" ? "sensor_id" : "path_id") +
                ",issued_date)");
        db.exec("CREATE INDEX ON " + parent + "(" + (k.code == "ED" ? "station_id" : "path_id") + ")");
        if (k.daily()) {
            db.exec("CREATE FUNCTION " + parent +
                    "_partition_insert() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog,pg_temp "
                    "AS $$ "
                    "BEGIN EXECUTE format('INSERT INTO public.%I VALUES ($1.*)', '" +
                    k.parent +
                    "_'||to_char(to_timestamp(NEW.issued_date/1000) AT TIME ZONE 'Asia/Seoul','YYMMDD')) "
                    "USING NEW; RETURN NULL; END; $$");
            db.exec("CREATE TRIGGER insert_" + k.parent + "_trigger BEFORE INSERT ON " + parent +
                    " FOR EACH ROW EXECUTE PROCEDURE " + parent + "_partition_insert()");
        }
    } else {
        db.exec("LOCK TABLE ONLY " + parent + " IN ACCESS SHARE MODE");
        require(definitions(k, columns(db, k.parent)) == fields, "대상 부모 구조 불일치");
    }
    if (exists) {
        db.exec("LOCK TABLE ONLY " + child + " IN SHARE ROW EXCLUSIVE MODE");
        require(db.value("SELECT inhparent='" + parent + "'::regclass FROM pg_inherits WHERE inhrelid='" +
                         child + "'::regclass AND NOT EXISTS(SELECT 1 FROM pg_inherits WHERE inhparent='" +
                         child + "'::regclass) AND NOT EXISTS(SELECT 1 FROM pg_trigger WHERE tgrelid='" +
                         child + "'::regclass AND NOT tgisinternal AND tgenabled<>'D')") == "t",
                "대상 상속 구조 또는 트리거 오류");
        auto actual = columns(db, p.name);
        definitions(k, actual);
        for (size_t i = 0; i < cols.size(); ++i)
            require(actual[i]["data_type"] == cols[i].at("data_type") &&
                        actual[i]["character_maximum_length"] == cols[i].at("character_maximum_length"),
                    "대상 자료형 불일치");
        require(db.count(p) == 0, "대상에 이미 데이터가 있습니다.");
    } else {
        string pk = k.code == "ED" ? "sensor_id,issued_date" : "path_id,issued_date";
        if (k.code == "RT")
            pk += ",save_type";
        auto bound = [&](int64_t n) {
            return k.code == "ED" ? "(to_timestamp(" + to_string(n / 1000) + ") AT TIME ZONE 'Asia/Seoul')"
                                  : to_string(n);
        };
        string lo = bound(p.first), hi = bound(p.last + 1);
        db.exec("CREATE TABLE " + child + "(PRIMARY KEY(" + pk + "), CHECK(issued_date>=" + lo +
                " AND issued_date<" + hi + ")) INHERITS(" + parent + ")");
        if (!k.daily()) {
            string values;
            for (auto &col : k.columns)
                values += (values.empty() ? "" : ",") + string("NEW.") + col;
            db.exec("CREATE RULE rule_" + p.name + " AS ON INSERT TO " + parent +
                    " WHERE NEW.issued_date>=" + lo + " AND NEW.issued_date<" + hi +
                    " DO INSTEAD INSERT INTO " + child + " VALUES(" + values + ")");
        }
        if (k.code == "RT")
            db.exec("CREATE INDEX ON " + child + "(path_id,issued_date)");
        else
            db.exec("CLUSTER " + child + " USING " + p.name + "_pkey");
    }
    metadata(db, p, true);
}

static void validateDate(const string &date) {
    require(date.size() == 10 &&
                Partition("point_history_" + date.substr(2, 2) + date.substr(5, 2) + date.substr(8)).date ==
                    date,
            "날짜 형식은 YYYY-MM-DD입니다.");
}
Json scan(const Json &plan, const Credentials &secrets, Progress &progress) {
    string start = plan.at("start"), end = plan.at("end"), mode = plan.at("mode");
    progress.stage = "탐색 · 기간 확인";
    validateDate(start);
    validateDate(end);
    require(start <= end && !plan.at("kinds").empty(), "기간과 테이블 유형을 확인하세요.");
    Json result = Json::array();
    auto wanted = [&](const Partition &p) {
        auto &types = plan.at("kinds");
        return std::find(types.begin(), types.end(), p.kind.code) != types.end() &&
               p.date >= (p.kind.daily() ? start : start.substr(0, 8) + "01") && p.date <= end;
    };
    if (mode == "import") {
        progress.stage = "탐색 · 아카이브 인증";
        Archive archive(plan, secrets.phrase, false);
        for (auto &item : archive.entries()) {
            Partition p(item.at("partition_name").get<string>());
            if (wanted(p))
                result.push_back(
                    {{"name", p.name}, {"rows", item.at("row_count")}, {"salt", archive.identity()}});
        }
    } else {
        progress.stage = "탐색 · 원본 연결";
        Db source(plan.at("source"), secrets.source, true);
        progress.stage = "탐색 · 원본 목록 조회";
        auto r = source.query("SELECT tablename FROM pg_tables WHERE schemaname='public' AND tablename ~ "
                              "'^((point_history|point_sec_history)_[0-9]{6}|(trend_history|energy_display|"
                              "running_time_history)_[0-9]{4})$' ORDER BY tablename");
        for (int i = 0; i < PQntuples(r.get()); ++i) {
            progress.check();
            Partition p(PQgetvalue(r.get(), i, 0));
            if (!wanted(p))
                continue;
            progress.stage = "탐색 · 원본 행 수 확인";
            progress.report(p.name);
            result.push_back({{"name", p.name}, {"rows", source.count(p)}});
        }
    }
    return result;
}
void migrate(Json &run, const Credentials &secrets, Progress &progress,
             const std::function<void(const Json &)> &checkpoint) {
    const auto &plan = run.at("plan");
    string mode = plan.at("mode");
    require(mode == "copy" || mode == "export" || mode == "import", "이관 방식 오류");
    if (mode == "copy") {
        auto a = plan.at("source"), b = plan.at("target");
        require(a.at("host") != b.at("host") || a.at("port") != b.at("port") ||
                    a.at("database") != b.at("database"),
                "같은 DB에 복사할 수 없습니다.");
    }
    std::unique_ptr<Archive> archive;
    std::unique_ptr<Db> src, dst;
    progress.stage = "아카이브 열기";
    if (mode != "copy")
        archive = std::make_unique<Archive>(plan, secrets.phrase, mode == "export");
    progress.stage = "원본 DB 연결";
    if (mode != "import")
        src = std::make_unique<Db>(plan.at("source"), secrets.source, true);
    progress.stage = "대상 DB 연결";
    if (mode != "export")
        dst = std::make_unique<Db>(plan.at("target"), secrets.target, false);
    auto &items = run.at("items");
    progress.total = items.size();
    progress.done = 0;
    progress.totalRows = 0;
    for (auto &item : items)
        if (!item.value("done", false))
            progress.totalRows += item.at("rows").get<uint64_t>();
    for (auto &item : items) {
        progress.check();
        Partition p(item.at("name").get<string>());
        progress.stage = "파티션 확인";
        progress.report(p.name);
        uint64_t rows = item.at("rows");
        if (!src)
            require(item.at("salt") == archive->identity() && archive->entry(p).at("row_count") == rows,
                    "다른 아카이브입니다.");
        if (item.value("done", false)) {
            if (dst)
                require(dst->count(p) == rows, "완료한 대상 행 수 변경");
            else {
                require(archive->entry(p).at("row_count") == rows, "파일 행 수 변경");
                archive->read(p, [&](auto, int) { progress.check(); });
            }
            ++progress.done;
            continue;
        }
        Json cols;
        if (src) {
            progress.stage = "원본 구조·행 수 확인";
            src->exec("BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY");
            require(src->count(p) == rows, "탐색 후 원본 행 수 변경. 다시 탐색하세요.");
            require(src->value("SELECT NOT EXISTS(SELECT 1 FROM pg_inherits WHERE inhparent='public." +
                               p.name + "'::regclass)") == "t",
                    "원본 하위 테이블 발견");
            metadata(*src, p, false);
            cols = columns(*src, p.name);
        } else
            cols = archive->schema(p);
        definitions(p.kind, cols);
        auto produce = [&](const Writer &writer) {
            auto send = [&](const char *data, int n) {
                progress.check();
                writer(data, n);
                progress.bytes += n;
            };
            if (src)
                src->send(
                    p,
                    [&](auto data, int n) {
                        send(data, n);
                        ++progress.rows;
                    },
                    rows);
            else
                archive->read(p, send);
            progress.check();
        };
        if (dst) {
            progress.stage = "대상 테이블 준비";
            dst->exec("BEGIN");
            prepare(*dst, p, cols);
            progress.stage = "대상 COPY 및 검증";
            dst->receive(p, produce, rows);
            progress.check();
            progress.stage = "대상 커밋";
            dst->exec("COMMIT");
        } else {
            progress.stage = "아카이브 저장";
            archive->write(p, cols, rows, produce);
        }
        if (!src)
            progress.rows += rows;
        item["done"] = true;
        progress.stage = "완료 기록 저장 · 대상 반영 여부 확인 필요";
        checkpoint(run);
        if (src) {
            progress.stage = "원본 읽기 종료";
            src->exec("COMMIT");
        }
        ++progress.done;
    }
}
}
