# C:\It\PyCharm\langchain_vibecoding\ops-knowledge-bot\scripts\gen_04_db.py
import json, os, random, itertools
from datetime import date, timedelta

OUT = os.path.join(os.path.dirname(__file__), "..", "backend", "data", "knowledge_base")
os.makedirs(OUT, exist_ok=True)
SVC = ["order-service","payment-service","inventory-service","user-service","gateway-service",
       "notification-service","auth-service","search-service","recommendation-service",
       "logistics-service","warehouse-service","report-service","config-service","file-service",
       "cache-service","scheduler-service","audit-service","billing-service","analytics-service",
       "export-service","import-service","webhook-service","sms-service","email-service",
       "push-service","media-service","comment-service","risk-service","fraud-service",
       "settlement-service","refund-service","coupon-service","promotion-service",
       "cart-service","product-service","category-service","review-service"]
DB=["mysql-orders","mysql-users","mysql-payments","mysql-inventory","mysql-products"]
ctr = itertools.count(371)
def rdate():
    s=date(2018,1,1); e=date(2025,12,31)
    return (s+timedelta(days=random.randint(0,(e-s).days))).isoformat()
def sev(): return random.choices(["P0","P1","P2","P3"],weights=[10,30,40,20],k=1)[0]
def ps(lst,n=1): return random.sample(lst,min(n,len(lst))) if n>1 else [random.choice(lst)]
def save(case):
    num=case["id"].split("-")[1]; tag0=case["tags"][0][:15].replace(" ","")
    svc0=case["affected_services"][0].replace("-service","")[:12]
    with open(os.path.join(OUT,f"case_{num}_{tag0}_{svc0}.json"),"w",encoding="utf-8") as f:
        json.dump(case,f,ensure_ascii=False,indent=2)
def mk(title,symptoms,rc,fixes,tags,svcs,lessons=None):
    c={"id":f"case-{next(ctr):03d}","title":title,"date":rdate(),"severity":sev(),
       "affected_services":svcs,"symptoms":symptoms,"root_cause":rc,"fix_steps":fixes,"tags":tags}
    if lessons: c["lessons_learned"]=lessons
    save(c)

# 18 条：连接泄漏
for s in ps(SVC,18):
    d=random.choice(DB)
    mk(f"{s} 连接泄漏导致 {d} 连接池耗尽",
       [f"{s} 日志: HikariPool - Connection not available, timed out",
        f"{d} SHOW PROCESSLIST 大量 Waiting 连接",
        f"{s} 接口超时率 90%"],
       "导出功能用原生 JDBC Connection，异常分支未关闭。每次泄漏 1 个，HikariCP max=50，50 次后耗尽",
       ["try-with-resources 确保 Connection 关闭",
        "HikariCP leakDetectionThreshold=10000",
        "maximumPoolSize=50, minimumIdle=10, idleTimeout=300000",
        "连接池活跃连接数监控"],
       ["连接池","连接泄漏","HikariCP","MySQL",s],[s,d],
       "数据库连接必须 try-with-resources，连接池开启泄漏检测")

# 15 条：死锁
for _ in range(15):
    s1,s2=ps(SVC,2); d=random.choice(DB)
    mk(f"{d} 死锁导致 {s1} 和 {s2} 请求超时",
       [f"{d} 死锁日志: Deadlock found trying to restart transaction",
        "Lock wait timeout exceeded",
        "SHOW ENGINE INNODB STATUS 显示两事务互等锁"],
       "事务 A 先锁 row_1 再 row_2，事务 B 相反，并发死锁。InnoDB 回滚一个但重试又死锁",
       ["统一加锁顺序：先锁 id 小的",
        "拆为单行操作降低事务粒度",
        "innodb_lock_wait_timeout=10",
        "死锁监控告警"],
       ["死锁","MySQL","InnoDB","锁等待"],[s1,s2,d],
       "并发事务必须按相同顺序获取锁")

# 18 条：缺少索引
for s in ps(SVC,18):
    d=random.choice(DB)
    mk(f"{d} 缺少索引导致全表扫描拖垮数据库",
       [f"{d} CPU 100%，大量 Using filesort",
        "慢查询: 扫描 3000 万行，耗时 45 秒",
        f"{s} 接口从 50ms 升至 10s"],
       "新查询 WHERE user_id=? AND status=? AND created_at BETWEEN ? AND ? ORDER BY amount DESC 缺复合索引，全表扫描+filesort",
       ["ALTER TABLE orders ADD INDEX idx_uid_status_time(user_id,status,created_at,amount)",
        "避免 SELECT * 只查需要字段",
        "查询限时间范围 + LIMIT",
        "long_query_time=1 慢 SQL 监控"],
       ["慢SQL","索引","全表扫描","MySQL"],[s,d],
       "新 SQL 必须经索引审查")

# 15 条：主从延迟
for _ in range(15):
    d=random.choice(DB)
    mk(f"{d} 主从延迟导致读到旧数据",
       ["用户刚下单但列表看不到",
        "Seconds_Behind_Master = 180",
        "从库 Relay_Log_Space 持续增长"],
       "从库报表查询占 IO，relay log 应用跟不上。延迟 3 分钟读不到新订单",
       ["报表迁移专用分析库",
        "关键读请求强制走主库",
        "slave_parallel_workers=4 并行复制",
        "Seconds_Behind_Master > 30s 告警"],
       ["主从延迟","MySQL","复制","读写分离"],[random.choice(SVC),d],
       "读写分离需监控主从延迟，关键业务强制读主")

# 12 条：DDL 锁表
for _ in range(12):
    d=random.choice(DB)
    mk(f"{d} DDL 变更锁表导致业务中断",
       ["orders 表读写全部阻塞",
        "大量 Waiting for table metadata lock",
        "业务不可用 15 分钟"],
       "高峰期 ALTER TABLE ADD COLUMN，MySQL 5.6 Online DDL 需 metadata lock。长查询持读锁未释放，DDL 等待→后续查询全阻塞",
       ["DDL 必须低峰期执行",
        "用 pt-online-schema-change 或 gh-ost 无锁变更",
        "DDL 前检查长事务: information_schema.innodb_trx TIME>60",
        "数据库变更走审批+自动化工具"],
       ["DDL锁表","MySQL","metadata lock"],[random.choice(SVC),d],
       "DDL 变更必须低峰执行，用无锁变更工具")

# 12 条：连接数打满
for _ in range(12):
    d=random.choice(DB)
    mk(f"{d} 连接数打满导致所有服务不可用",
       [f"{d} Too many connections (max=500)",
        "所有依赖 MySQL 的服务同时超时",
        "Threads_connected=503 > 500"],
       "3 服务各 HikariCP max=200，总需求 600 超 max_connections=500",
       ["SET GLOBAL max_connections=1000",
        "各服务 maximumPoolSize=50 按需配置",
        "引入 ProxySQL 统一管理连接复用",
        "Threads_connected/max > 80% 告警"],
       ["连接数","MySQL","max_connections","连接池"],[random.choice(SVC),random.choice(SVC),d],
       "连接池大小按实际需求设，不能盲目配大")

print(f"DB cases generated: 371-{next(ctr)-1}")