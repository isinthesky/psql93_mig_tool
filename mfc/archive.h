#pragma once
#include "partitions.h"

namespace dbmt {
using Writer = std::function<void(const char *, int)>;
using Producer = std::function<void(const Writer &)>;
class Archive {
    fs::path root;
    Json doc;
    string key;
    string mac() const;
    void validatePath(const fs::path &) const;

  public:
    Archive(const Json &plan, const string &phrase, bool create);
    const Json &entries() const { return doc.at("partitions"); }
    string identity() const { return doc.at("auth").at("salt"); }
    const Json &entry(const Partition &p) const;
    Json schema(const Partition &p) const;
    void read(const Partition &p, const Writer &consume) const;
    void write(const Partition &p, const Json &columns, uint64_t rows, const Producer &produce);
};
}
