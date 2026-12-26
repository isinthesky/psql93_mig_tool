"""
파티션 테이블 탐색 및 분석
"""

import logging
from collections.abc import Callable
from datetime import date, datetime
from typing import Any

import psycopg

from src.database.connection_params import connect_psycopg
from src.database.postgres_utils import connection_unusable, is_db_error, isolated_statement

from .archive_manifest import ScanCancelled
from .table_types import DEFAULT_TABLE_TYPE, TableType, infer_partition_range

logger = logging.getLogger(__name__)

# 커넥션 수립 대기 상한(초).
CONNECT_TIMEOUT_SECONDS = 10


class PartitionDiscovery:
    """소스 DB에서 날짜 범위에 해당하는 파티션을 찾는다.

    소스 전용이다. 대상 쪽 조회는 `scan_workers.TargetCompletedScanWorker`가
    맡는다(취소·세대 관리가 붙어 있어야 하기 때문).
    """

    def __init__(self, connection_config: dict[str, Any]):
        self.source_config = connection_config
        self.connection_config = connection_config  # 하위 호환성을 위해 유지

    def discover_partitions(
        self,
        start_date: date,
        end_date: date,
        table_types: list[TableType] | None = None,
        *,
        should_stop: Callable[[], bool] | None = None,
        on_progress: Callable[[int, int], None] | None = None,
        on_connection: Callable[[Any], None] | None = None,
    ) -> list[dict[str, Any]]:
        """
        날짜 범위에 해당하는 파티션 탐색

        Args:
            start_date: 시작 날짜
            end_date: 종료 날짜
            table_types: 탐색할 테이블 타입 리스트 (기본값: [DEFAULT_TABLE_TYPE])
            should_stop: 중간에 멈춰야 하는지 묻는 콜백. 파티션이 수백 개면
                루프가 길어지므로 이 훅이 없으면 창을 닫아도 워커가 안 멈춘다.
            on_progress: (done, total) 진행 상황 콜백. total은 아직 모르는
                시점이 있어 0으로 올 수 있다.
            on_connection: 커넥션이 열리면 넘겨준다. 플래그는 쿼리 사이에서만
                읽히므로, 첫 조회가 오래 걸리면 호출자가 이 커넥션에
                `cancel()`을 걸 수 있어야 실제로 중단된다.

        Returns:
            파티션 정보 리스트

        Raises:
            ScanCancelled: should_stop이 True를 돌려준 경우
        """

        def _check_cancelled() -> None:
            if should_stop is not None and should_stop():
                raise ScanCancelled("파티션 탐색이 취소되었습니다")

        partitions = []

        if table_types is None:
            table_types = [DEFAULT_TABLE_TYPE]

        if not table_types:
            raise ValueError("최소 1개의 테이블 타입을 지정해야 합니다.")

        table_type_codes = [tt.value for tt in table_types]
        selected_by_code = {tt.value: tt for tt in table_types}
        selected_names = {tt.table_name: tt for tt in table_types}
        seen_names: set[str] = set()

        conn = None
        try:
            conn = self._create_connection()
            if on_connection is not None:
                on_connection(conn)

            with conn.cursor() as cur:
                # 1) partition_table_info 기반 조회 (기본)
                placeholders = ", ".join(["%s"] * len(table_type_codes))
                query = f"""
                    SELECT
                        table_name,
                        table_data,
                        from_date,
                        to_date,
                        use_flag
                    FROM public.partition_table_info
                    WHERE table_data IN ({placeholders})
                    AND use_flag = true
                    AND from_date <= %s
                    AND to_date >= %s
                    ORDER BY table_data, from_date
                """

                params = tuple(table_type_codes) + (
                    self._date_to_timestamp(end_date),
                    self._date_to_timestamp(start_date),
                )

                cur.execute(query, params)

                # 진행률은 두 루프에 걸쳐 한 번만 센다. 루프마다 1부터 다시 세면
                # 화면의 숫자가 되돌아가 사용자가 멈춘 줄 안다.
                scanned = 0
                total_estimate = 0

                def _report(step: int = 1) -> None:
                    nonlocal scanned
                    scanned += step
                    if on_progress is not None:
                        on_progress(scanned, total_estimate)

                primary_rows = cur.fetchall()
                total_estimate = len(primary_rows)
                _check_cancelled()
                visible = self._visible_tables(cur, [row[0] for row in primary_rows])
                for row in primary_rows:
                    _check_cancelled()
                    _report()

                    table_name, table_data, from_date, to_date, use_flag = row

                    partition_start = self._timestamp_to_date(from_date)
                    partition_end = self._timestamp_to_date(to_date)

                    if partition_start <= end_date and partition_end >= start_date:
                        if table_name in visible:
                            table_type = selected_by_code.get(table_data)
                            if not table_type:
                                parent_table = "_".join(table_name.split("_")[:-1])
                                table_type = selected_names.get(parent_table)
                            if not table_type:
                                continue

                            partitions.append(
                                {
                                    "table_name": table_name,
                                    "table_type": table_type,
                                    "table_type_code": table_type.value,
                                    "start_date": partition_start,
                                    "end_date": partition_end,
                                    # 추정치임을 UI가 정직하게 표기하도록 알린다.
                                    "row_count_estimated": True,
                                    "from_timestamp": from_date,
                                    "to_timestamp": to_date,
                                }
                            )
                            seen_names.add(table_name)

                # 2) fallback: 물리 테이블 패턴 기반 조회
                # partition_table_info가 비어 있거나 코드가 예상과 다를 때를 대비
                for table_type in table_types:
                    _check_cancelled()
                    prefix = f"{table_type.table_name}_%"
                    cur.execute(
                        """
                        SELECT table_name
                        FROM information_schema.tables
                        WHERE table_schema = 'public'
                          AND table_name LIKE %s
                        ORDER BY table_name
                        """,
                        (prefix,),
                    )
                    physical_names = [row[0] for row in cur.fetchall()]
                    # 총계는 여기서 늘어난다(미리 알 수 없다). 진행 수치는 줄지 않는다.
                    total_estimate += len(physical_names)
                    for table_name in physical_names:
                        _check_cancelled()
                        _report()

                        if table_name in seen_names:
                            continue

                        from_ts, to_ts = infer_partition_range(table_type, table_name)
                        if from_ts is None or to_ts is None:
                            continue

                        partition_start = self._timestamp_to_date(from_ts)
                        partition_end = self._timestamp_to_date(to_ts)
                        if partition_start > end_date or partition_end < start_date:
                            continue

                        partitions.append(
                            {
                                "table_name": table_name,
                                "table_type": table_type,
                                "table_type_code": table_type.value,
                                "start_date": partition_start,
                                "end_date": partition_end,
                                # 추정치임을 UI가 정직하게 표기하도록 알린다.
                                "row_count_estimated": True,
                                "from_timestamp": from_ts,
                                "to_timestamp": to_ts,
                            }
                        )
                        seen_names.add(table_name)

                estimates = self._estimate_row_counts(cur, list(seen_names), _check_cancelled)
                _check_cancelled()
                for partition in partitions:
                    partition["row_count"] = estimates.get(partition["table_name"], 0)

        except ScanCancelled:
            # 취소는 오류가 아니다. 여기서 재포장하면 UI가 '탐색 실패'로 알린다.
            raise
        except Exception as e:
            raise Exception(f"파티션 탐색 오류: {str(e)}")
        finally:
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass

        partitions.sort(key=lambda p: (p["table_type_code"], p["from_timestamp"] or 0))
        return partitions

    def _create_connection(self) -> psycopg.Connection:
        """소스 데이터베이스 연결 생성"""
        # connect_timeout 상한이 없으면 방화벽이 패킷을 버릴 때 OS 타임아웃(수십 초)까지
        # 붙잡혀 있고, 그동안 취소 요청조차 읽지 못한다.
        conn: psycopg.Connection = connect_psycopg(
            self.connection_config, connect_timeout=CONNECT_TIMEOUT_SECONDS
        )
        return conn

    def _visible_tables(self, cursor, names: list[str]) -> set[str]:
        if not names:
            return set()
        cursor.execute(
            """
            SELECT table_name
            FROM information_schema.tables
            WHERE table_schema = 'public'
              AND table_name = ANY(%s)
            """,
            (names,),
        )
        return {row[0] for row in cursor.fetchall()}

    def _estimate_row_counts(
        self, cursor, names: list[str], check_cancelled: Callable[[], None]
    ) -> dict[str, int]:
        """테이블 행 수 **추정치**를 얻는다.

        예전에는 파티션마다 `SELECT COUNT(*)`를 돌렸다. 이 도구가 다루는
        파티션은 수백만 행이고 한 번에 수십~수백 개를 훑으므로, 전수 스캔이
        탐색 시간을 지배했다(파티션당 수 초 × 개수). 그 숫자는 목록·툴팁·
        합계 라벨에만 쓰이고 건너뛰기나 완료 판정에는 쓰이지 않으므로,
        플래너 통계(`pg_class.reltuples`)로 충분하다.

        정확한 값이 필요한 곳은 각자 따로 센다:
        - 실행 전 빈 파티션 판정: `CopyMigrationWorker._resolve_total_rows()`
        - 사후 검증: `RowCountVerifyWorker` (`COUNT(*)` 유지)

        ANALYZE 전이면 통계가 없다. PG14+는 `-1`, 그 이전은 `0`을 준다.
        둘 다 '모른다'는 뜻이므로 0으로 눕힌다 — 음수가 합계를 깎으면
        화면의 총합이 실제보다 작아진다.

        조회가 실패해도(잠금 대기 시간 초과·권한 등) 탐색은 이어져야 한다. 탐색 커넥션은
        autocommit이 아니어서 실패한 문장이 트랜잭션을 중단시키므로, SAVEPOINT로 이 조회만
        되돌린다(감사 M-01). SAVEPOINT 복구마저 실패하면(연결 끊김) 예외를 그대로 올린다.
        """
        if not names:
            return {}
        check_cancelled()
        conn = getattr(cursor, "connection", None)
        try:
            with isolated_statement(conn, cursor, name="dbmig_estimate"):
                cursor.execute(
                    """
                    SELECT c.relname, c.reltuples::bigint
                    FROM pg_catalog.pg_class c
                    JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace
                    WHERE c.relname = ANY(%s)
                      AND n.nspname = 'public'
                      AND c.relkind IN ('r', 'p')
                    """,
                    (names,),
                )
                return {name: max(0, int(count or 0)) for name, count in cursor.fetchall()}
        except Exception as exc:
            if not is_db_error(exc) or connection_unusable(conn):
                # 드라이버 오류가 아니거나, SAVEPOINT 복구가 실패해 연결을 더 쓸 수 없는 경우.
                raise
            check_cancelled()
            if len(names) == 1:
                logger.warning("행 수 추정 실패(0으로 표시하고 계속): %s - %s", names[0], exc)
                return {}

        estimates = {}
        for name in names:
            estimates.update(self._estimate_row_counts(cursor, [name], check_cancelled))
        return estimates

    def _date_to_timestamp(self, d: date) -> int:
        """날짜를 밀리초 타임스탬프로 변환"""
        dt = datetime.combine(d, datetime.min.time())
        return int(dt.timestamp() * 1000)

    def _timestamp_to_date(self, ts: int) -> date:
        """밀리초 타임스탬프를 날짜로 변환"""
        return datetime.fromtimestamp(ts / 1000).date()
