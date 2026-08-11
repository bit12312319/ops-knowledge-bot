"""各案例专属的模拟数据生成器。

每个生成器返回一个字典，包含：
  - logs: (app, [(ts_ns, line), ...]) 元组列表
  - traces: (service_name, [span_dict, ...]) 元组列表
"""

from scripts.mock_data.loki_pusher import ns_from_now

# 时间基准：事件分布在 5 分钟前到 1 分钟前之间
_T0 = -300  # 5 分钟前
_T1 = -240  # 4 分钟前
_T2 = -180  # 3 分钟前
_T3 = -120  # 2 分钟前


def generate_case_001() -> dict:
    """case_001: inventory-service 全量加载导致 OOM。

    时间线: T0-T1 正常, T2 OOM 错误开始,
    T3 级联故障扩散到 payment-service 和 order-service。
    """
    return {
        "logs": [
            (
                "inventory-service",
                [
                    (ns_from_now(_T0 + 0), "[INFO] Full GC (Allocation Failure)  PSYoungGen: 0K->0K"),
                    (ns_from_now(_T0 + 10), "[INFO] GC pause 45ms"),
                    (ns_from_now(_T2 + 0), "[WARN] 堆内存使用率 85%，eden 区已满"),
                    (ns_from_now(_T2 + 5), "[WARN] 堆内存使用率 92%"),
                    (ns_from_now(_T2 + 10), "[ERROR] java.lang.OutOfMemoryError: Java heap space"),
                    (ns_from_now(_T2 + 11), "[ERROR]   at InventoryService.loadAllStock(InventoryService.java:142)"),
                    (ns_from_now(_T2 + 12), "[ERROR]   at StockController.checkStock(StockController.java:58)"),
                    (ns_from_now(_T2 + 15), "[ERROR] java.lang.OutOfMemoryError: Java heap space"),
                    (ns_from_now(_T2 + 16), "[FATAL] JVM 因连续 OOM 错误即将终止"),
                ],
            ),
            (
                "payment-service",
                [
                    (ns_from_now(_T3 + 0), "[ERROR] GET /api/inventory/check-stock 超时（30000ms）"),
                    (ns_from_now(_T3 + 5), "[ERROR] inventory-service 熔断器已打开"),
                    (ns_from_now(_T3 + 10), "[WARN] 支付请求队列深度: 8500（阈值: 5000）"),
                ],
            ),
            (
                "order-service",
                [
                    (ns_from_now(_T3 + 2), "[ERROR] 依赖 inventory-service 的 check-stock 调用失败: 上游超时"),
                    (ns_from_now(_T3 + 8), "[WARN] 订单创建延迟，重试次数 > 3"),
                ],
            ),
        ],
        "traces": [
            (
                "gateway",
                [{
                    "span_name": "POST /api/payment/create",
                    "start_ns": ns_from_now(_T2 - 5),
                    "duration_ns": 31_000_000_000,  # 31s 超时
                    "parent_span_id": None,
                    "status_code": 2,  # 错误
                    "attributes": {"http.method": "POST", "http.status_code": "504"},
                }],
            ),
            (
                "payment-service",
                [
                    {
                        "span_name": "PaymentService.processPayment",
                        "start_ns": ns_from_now(_T2 - 3),
                        "duration_ns": 30_500_000_000,
                        "parent_span_id": None,
                        "status_code": 2,
                    },
                    {
                        "span_name": "GET /api/inventory/check-stock",
                        "start_ns": ns_from_now(_T2 - 2),
                        "duration_ns": 30_000_000_000,  # 30s
                        "parent_span_id": None,
                        "status_code": 2,
                        "attributes": {"error": "timeout", "target": "inventory-service:8083"},
                    },
                ],
            ),
            (
                "inventory-service",
                [{
                    "span_name": "InventoryService.loadAllStock",
                    "start_ns": ns_from_now(_T2 - 1),
                    "duration_ns": 29_000_000_000,
                    "parent_span_id": None,
                    "status_code": 2,
                    "attributes": {"error": "OutOfMemoryError", "rows_loaded": "500000"},
                }],
            ),
        ],
    }


def generate_case_002() -> dict:
    """case_002: 第三方支付渠道 API 变慢导致 payment-service CPU 飙升至 95%。"""
    return {
        "logs": [
            (
                "payment-service",
                [
                    (ns_from_now(_T2 + 0), "[WARN] 第三方支付渠道 FastPay 响应时间: 3200ms（阈值: 500ms）"),
                    (ns_from_now(_T2 + 15), "[WARN] 第三方支付渠道 FastPay 响应时间: 4800ms"),
                    (ns_from_now(_T2 + 30), "[ERROR] 第三方支付渠道 FastPay 超时（5000ms）"),
                    (ns_from_now(_T3 + 0), "[WARN] 线程池 payment-executor 活跃线程: 180/200"),
                    (ns_from_now(_T3 + 5), "[ERROR] 线程池 payment-executor 已耗尽（200/200）"),
                    (ns_from_now(_T3 + 10), "[ERROR] RejectedExecutionException: 任务 PaymentProcessor-98765 被线程池拒绝"),
                    (ns_from_now(_T3 + 20), "[CRITICAL] CPU 使用率: 95%, 系统负载: 12.4"),
                    (ns_from_now(_T3 + 30), "[WARN] FastPay 熔断器半开，正在重试..."),
                ],
            ),
            (
                "gateway",
                [
                    (ns_from_now(_T3 + 5), "[ERROR] POST /api/payment/charge 返回 504，上游 payment-service 超时"),
                    (ns_from_now(_T3 + 12), "[ERROR] POST /api/payment/charge 返回 504，上游 payment-service 超时"),
                    (ns_from_now(_T3 + 25), "[WARN] 支付接口限流中，504 比率: 45%"),
                ],
            ),
        ],
        "traces": [
            (
                "payment-service",
                [
                    {
                        "span_name": "PaymentService.charge",
                        "start_ns": ns_from_now(_T3 + 0),
                        "duration_ns": 5_200_000_000,  # 5.2s
                        "parent_span_id": None,
                        "status_code": 2,
                    },
                    {
                        "span_name": "FastPay API: POST /v2/charge",
                        "start_ns": ns_from_now(_T3 + 1),
                        "duration_ns": 5_000_000_000,  # 5s
                        "parent_span_id": None,
                        "status_code": 2,
                        "attributes": {"http.status_code": "0", "error": "read timeout"},
                    },
                ],
            ),
        ],
    }


def generate_case_015() -> dict:
    """case_015: 慢 SQL 导致 MySQL 主从复制延迟。"""
    return {
        "logs": [
            (
                "order-service",
                [
                    (ns_from_now(_T1 + 0), "[INFO] 日报查询开始: SELECT * FROM orders WHERE created_at > '2025-01-09' ORDER BY id"),
                    (ns_from_now(_T1 + 30), "[WARN] 慢查询检测: 已执行 45s, 扫描行数: 8,500,000"),
                    (ns_from_now(_T2 + 0), "[WARN] 慢查询: 已执行 120s, 使用磁盘 filesort"),
                    (ns_from_now(_T2 + 10), "[ERROR] 从库读取返回过期数据: 订单 #88923 状态不一致"),
                    (ns_from_now(_T2 + 15), "[ERROR] Seconds_Behind_Master: 320s, 从库延迟超过阈值（30s）"),
                    (ns_from_now(_T2 + 20), "[WARN] 关键订单查询强制走主库"),
                    (ns_from_now(_T3 + 0), "[CRITICAL] 主库 CPU: 92%, 连接数: 145/150"),
                ],
            ),
            (
                "mysql-orders",
                [
                    (ns_from_now(_T1 + 30), "[WARN] 长时间查询: tid=12345, 耗时=45s, 检查行数=8,500,000, 未使用索引"),
                    (ns_from_now(_T2 + 0), "[WARN] 长时间查询: tid=12345, 耗时=120s, 使用 filesort"),
                    (ns_from_now(_T2 + 10), "[WARN] 从库 I/O 线程: relay log 落后"),
                    (ns_from_now(_T2 + 15), "[CRITICAL] 从库 SQL 线程: Seconds_Behind_Master = 320"),
                    (ns_from_now(_T3 + 0), "[CRITICAL] 主库 CPU: 92%, binlog dump 线程堵塞"),
                ],
            ),
        ],
        "traces": [
            (
                "order-service",
                [
                    {
                        "span_name": "GET /api/reports/daily-orders",
                        "start_ns": ns_from_now(_T1 + 0),
                        "duration_ns": 125_000_000_000,  # 125s
                        "parent_span_id": None,
                        "status_code": 1,  # 正常但慢
                        "attributes": {"http.method": "GET", "http.status_code": "200"},
                    },
                    {
                        "span_name": "mysql: SELECT * FROM orders WHERE created_at > '...' ORDER BY id",
                        "start_ns": ns_from_now(_T1 + 1),
                        "duration_ns": 122_000_000_000,  # 122s
                        "parent_span_id": None,
                        "status_code": 1,
                        "attributes": {
                            "db.system": "mysql",
                            "db.statement": "SELECT * FROM orders WHERE created_at > '2025-01-09' ORDER BY id",
                            "db.rows_examined": "20000000",
                        },
                    },
                ],
            ),
        ],
    }


# 案例 ID 到生成函数的映射
GENERATORS = {
    "001": generate_case_001,
    "002": generate_case_002,
    "015": generate_case_015,
}
