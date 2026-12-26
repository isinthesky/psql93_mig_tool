#pragma once
#include <stdint.h>

enum DbmtEvent { DBMT_PARTITION, DBMT_CHECKPOINT, DBMT_RESULT, DBMT_FAILURE, DBMT_CANCELLED };

struct DbmtProgress {
    uint64_t bytes, rows, totalRows, done, total;
};

struct DbmtCallbacks {
    void *context;
    int (*update)(void *, const DbmtProgress *);
    int (*event)(void *, DbmtEvent, const char *, const char *);
};

using DbmtExecute = int (*)(const char *, const char *, const char *, const char *, const char *,
                            const DbmtCallbacks *);
