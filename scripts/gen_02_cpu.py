# C:\It\PyCharm\langchain_vibecoding\ops-knowledge-bot\scripts\gen_02_cpu.py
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
ctr = itertools.count(191)
def rdate():
    s=date(2018,1,1); e=date(2025,12,31)
    return (s+timedelta(days=random.randint(0,(e-s).days))).isoformat()
def sev(): return random.choices(["P0","P1","P2","P3"],weights=[10,25,45,20],k=1)[0]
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

# 20 条：正则回溯
for s in ps(SVC,20):
    mk(f"{s} 正则表达式回溯导致 CPU 100%",
       [f"{s} 单核 CPU 100%，jstack 显示线程卡在 Pattern.match",
        f"/api/{s.split('-')[0]}/validate 接口响应 > 30s",
        "其他接口正常，只有校验接口卡住"],
       "输入校验正则 (a+)+b 存在 catastrophic backtracking，输入 'aaaa...c' 时匹配时间指数增长（2^n），单次超 30 秒",
       ["替换正则避免嵌套量词，改用确定性自动机",
        "使用 RE2/J 库替代 java.util.regex（保证线性时间）",
        "添加输入长度限制: input.length() < 1000",
        "添加正则匹配超时机制"],
       ["CPU","正则回溯","ReDoS","性能",s],[s],
       "用户输入相关正则必须避免嵌套量词，用 RE2 安全引擎")

# 18 条：GC 抢占 CPU
for s in ps(SVC,18):
    mk(f"{s} GC 线程抢占 CPU 导致业务线程饥饿",
       [f"{s} 业务接口周期性卡顿，每 2 分钟一次",
        "GC 日志 Full GC 耗时 15s，每小时 1 次",
        "GC 线程占 80% CPU"],
       "JVM -Xmx8g 但存活对象仅 500MB，-Xmn256m 新生代太小导致频繁晋升老年代，老年代满触发 Full GC，STW 过长",
       ["调整 -Xmn2g（占堆 1/3）",
        "切换 G1: -XX:+UseG1GC -XX:MaxGCPauseMillis=200",
        "添加 GC 日志: -Xlog:gc*:file=gc.log:time",
        "GC 暂停 > 1s 告警"],
       ["CPU","GC","JVM","Full GC",s],[s],
       "JVM 调优必须基于 GC 日志，新生代大小直接影响 GC 频率")

# 18 条：线程过多上下文切换
for s in ps(SVC,18):
    mk(f"{s} 线程数过多导致上下文切换占 CPU 40%",
       [f"{s} CPU us 30% 但 wa+sy 占 40%",
        "vmstat cs 每秒 50 万次",
        "接口慢但单线程 CPU 不高"],
       "每请求创建 2 线程（业务+RPC），高峰 5000+ 线程。调度开销占 CPU 40%",
       ["Tomcat 线程池: server.tomcat.threads.max=200",
        "RPC 改异步: CompletableFuture 或 WebClient",
        "引入虚拟线程: spring.threads.virtual.enabled=true",
        "线程数监控: pidstat -w -p <pid> 1"],
       ["CPU","上下文切换","线程数",s],[s],
       "避免为每个请求创建新线程，用线程池和异步 IO")

# 16 条：JSON 大请求体
for s in ps(SVC,16):
    mk(f"{s} JSON 解析超大请求体 CPU 飙高",
       [f"{s} /api/batch/import CPU 100%",
        "处理耗时 > 60s 超时",
        "jstack 在 jackson.databind 中"],
       "批量导入接收 50 万条 JSON（800MB），Jackson 反序列化构建 50 万对象，CPU 和内存同时打满",
       ["限制请求体: spring.codec.max-in-memory-size=10MB",
        "改文件上传 + JsonParser 流式解析",
        "分批处理每批 1000 条",
        "网关 client_max_body_size 50m"],
       ["CPU","JSON","Jackson","大请求体",s],[s,"api-gateway"],
       "大请求体必须流式解析")

# 10 条：日志同步写磁盘
for s in ps(SVC,10):
    mk(f"{s} 日志同步写磁盘导致 CPU iowait 飙高",
       [f"{s} iowait 从 5% 升至 60%",
        "接口响应从 80ms 升至 3s",
        "线程 BLOCKED 在 FileOutputStream.write"],
       "Logback 用 FileAppender 未设 immediateFlush=false，每次写日志同步 flush，HDD IOPS 150 被打满",
       ["改用 AsyncAppender + RollingFileAppender",
        "配置 <immediateFlush>false</immediateFlush>",
        "日志磁盘换 SSD",
        "添加 iowait 监控告警"],
       ["CPU","IO Wait","日志","Logback",s],[s],
       "生产环境日志必须异步写入")

# 8 条：HashMap 并发死循环
for s in ps(SVC,8):
    mk(f"{s} HashMap 并发 put 导致 CPU 死循环",
       [f"{s} 某线程 CPU 100% 不释放",
        "jstack 卡在 HashMap.get",
        "重启恢复，运行一段时间复现"],
       "JDK7 HashMap 多线程并发 put，扩容时 resize 形成环形链表，get 进入死循环",
       ["替换为 ConcurrentHashMap",
        "升级 JDK8+（尾插法不再成环但仍非线程安全）",
        "单线程 CPU > 90% 持续 30s 告警",
        "代码审查：共享 Map 必须线程安全"],
       ["CPU","HashMap","死循环","并发",s],[s],
       "HashMap 非线程安全，并发场景用 ConcurrentHashMap")

print(f"CPU cases generated: 191-{next(ctr)-1}")