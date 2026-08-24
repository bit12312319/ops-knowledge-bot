# C:\It\PyCharm\langchain_vibecoding\ops-knowledge-bot\scripts\gen_01_oom.py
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

ctr = itertools.count(101)

def rdate():
    s=date(2018,1,1); e=date(2025,12,31)
    return (s+timedelta(days=random.randint(0,(e-s).days))).isoformat()

def sev():
    return random.choices(["P0","P1","P2","P3"],weights=[10,30,40,20],k=1)[0]

def ps(lst,n=1):
    return random.sample(lst,min(n,len(lst))) if n>1 else [random.choice(lst)]

def save(case):
    num = case["id"].split("-")[1]
    tag0 = case["tags"][0][:15].replace(" ","")
    svc0 = case["affected_services"][0].replace("-service","")[:12]
    with open(os.path.join(OUT,f"case_{num}_{tag0}_{svc0}.json"),"w",encoding="utf-8") as f:
        json.dump(case,f,ensure_ascii=False,indent=2)

def mk(title,symptoms,rc,fixes,tags,svcs,lessons=None):
    c={"id":f"case-{next(ctr):03d}","title":title,"date":rdate(),"severity":sev(),
       "affected_services":svcs,"symptoms":symptoms,"root_cause":rc,"fix_steps":fixes,"tags":tags}
    if lessons: c["lessons_learned"]=lessons
    save(c)

# ── 30 条：批量导出/大对象 OOM ──
for s in ps(SVC,30):
    mk(f"{s} 批量导出 Excel 导致 OOM",
       [f"{s} 导出接口 /api/export 请求全部超时",
        "JVM heap 使用率 98%，Full GC 每 10 秒一次",
        "日志出现 java.lang.OutOfMemoryError: Java heap space",
        "Pod 被 OOMKilled"],
       "导出使用 Apache POI XSSF 将全部数据加载到 SXSSFWorkbook，单次导出 80 万行，每行约 2KB，总计 ~3GB 堆内存，JVM -Xmx 只设了 2GB",
       ["改用 SXSSFWorkbook 流式写入: new SXSSFWorkbook(100) 只保留 100 行在内存",
        "分批处理，每批 5000 行写入临时文件后合并",
        "导出改异步任务 + 下载链接",
        "添加 -XX:+HeapDumpOnOutOfMemoryError -XX:HeapDumpPath=/tmp/dump"],
       ["OOM","Excel导出","POI","内存",s],[s,"file-service"],
       "大数据量导出必须流式处理，不能全量加载到内存")

# ── 20 条：ThreadLocal 泄漏 ──
for s in ps(SVC,20):
    mk(f"{s} ThreadLocal 泄漏导致内存持续增长",
       [f"{s} 内存 6 小时内从 45% 线性增长到 97%",
        "Full GC 后老年代占用不下降",
        "服务运行 2 天后 OOM，需定时重启"],
       "Filter 中 ThreadLocal 存储 UserInfo，finally 未 remove()。Tomcat 线程复用，每次泄漏 ~500KB，500 QPS 下 6 小时泄漏 ~5GB",
       ["Filter.doFilter finally 中添加 UserContext.clear()",
        "封装 ThreadLocal 工具类提供 try-finally 自动清理",
        "VisualVM 分析 heap dump 确认 ThreadLocal$ThreadLocalMap 大对象",
        "添加 JVM 内存 > 80% Prometheus 告警"],
       ["内存泄漏","ThreadLocal","OOM","Java",s],[s,"api-gateway"],
       "ThreadLocal 必须在 finally 中清理，线程池场景尤其重要")

# ── 20 条：本地缓存无上限 ──
for s in ps(SVC,20):
    mk(f"{s} 本地缓存无上限导致 OOM",
       [f"{s} 堆内存持续增长",
        "jmap -histo 显示 HashMap$Node 2000 万+",
        "运行 4 小时后 OOM Kill"],
       "ConcurrentHashMap 缓存 categoryId 由外部系统动态创建无上限，3 个月增长到 2000 万，每 entry ~200B，总计 4GB",
       ["改用 Caffeine: maximumSize(10000).expireAfterWrite(1, HOURS)",
        "大数量缓存改 Redis 集中缓存",
        "添加缓存大小监控超阈值告警",
        "JVM -Xmx4g 临时缓解"],
       ["OOM","本地缓存","ConcurrentHashMap","内存泄漏",s],[s],
       "本地缓存必须设容量上限和过期策略")

# ── 20 条：MQ 消费者 OOM ──
MQ=["rabbitmq","kafka-cluster"]
for s in ps(SVC,20):
    mk(f"{s} MQ 消费者批量拉取未限流导致 OOM",
       [f"{s} 消费者内存持续增长至 OOM",
        "Kafka lag 正常但处理延迟高",
        "heap dump 显示 ArrayList 存储 200 万消息对象"],
       "Kafka consumer max.poll.records=500000（误配应为 500），每次 poll 50 万条×1KB=500MB，4 线程总计 2GB",
       ["修正: max.poll.records=500, fetch.max.bytes=52428800",
        "逐条处理而非全部加载到 List",
        "添加 consumer 内存和 poll 耗时监控",
        "消费者 JVM 独立 -Xmx1g"],
       ["OOM","Kafka","消费者","max.poll.records",s],[s,random.choice(MQ)],
       "消息消费必须限制单次拉取量")

print(f"OOM cases generated: 101-{next(ctr)-1}")