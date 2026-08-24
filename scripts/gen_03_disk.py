# C:\It\PyCharm\langchain_vibecoding\ops-knowledge-bot\scripts\gen_03_disk.py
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
ctr = itertools.count(281)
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

# 20 条：binlog 未清理
for d in DB*4:
    mk(f"{d} binlog 未清理磁盘满",
       [f"{d} INSERT/UPDATE 报错: No space left on device",
        "df -h /data 使用率 100%",
        "binlog 目录累计 450GB"],
       "expire_logs_days 在 my.cnf 设置但被动态参数覆盖，SHOW VARIABLES 显示值为 0，30 天 binlog 占满磁盘",
       ["PURGE BINARY LOGS BEFORE '2025-01-01 00:00:00'",
        "SET GLOBAL expire_logs_days = 7",
        "确认 my.cnf [mysqld] expire_logs_days=7 无覆盖",
        "磁盘 > 85% 告警"],
       ["磁盘满","MySQL","binlog",d],[random.choice(SVC),d],
       "binlog 必须配自动清理并定期验证参数")

# 18 条：日志级别 DEBUG
for s in ps(SVC,18):
    mk(f"{s} 日志级别误设 DEBUG 撑爆磁盘",
       ["磁盘 24 小时内从 30% 升至 100%",
        f"日志目录占用 200GB，写入速度 100MB/min"],
       "开发动态调日志为 DEBUG 排查问题后忘改回 INFO，DEBUG 量是 INFO 的 40 倍",
       ["find /var/log -name '*.log' -mtime +1 -delete",
        "日志级别改回 INFO + 配置变更审计",
        "logrotate: maxsize 1G, rotate 7, compress",
        "日志级别变更自动告警"],
       ["磁盘满","日志","DEBUG","logrotate",s],[s],
       "生产日志级别变更需审批和自动回滚")

# 15 条：heap dump 未清理
for s in ps(SVC,15):
    mk(f"{s} heap dump 文件频繁生成未清理",
       ["df -h /data 100%",
        "du -sh /tmp/*.hprof 累计 50GB",
        "每次 OOM 生成 2GB hprof"],
       "-XX:+HeapDumpOnOutOfMemoryError 未配 HeapDumpPath 和大小限制，一周 OOM 25 次累积 50GB",
       ["find /tmp -name '*.hprof' -mtime +3 -delete",
        "配置 -XX:HeapDumpPath=/data/dumps -XX:HeapDumpMaxFileSize=1g",
        "cron 定期清理超 3 天 dump",
        "修复 OOM 根因"],
       ["磁盘满","heap dump","OOM","hprof",s],[s],
       "heap dump 需限制大小和自动清理")

# 12 条：Docker 镜像
for s in ps(SVC,12):
    mk(f"Docker 镜像数据占满 {s} 节点磁盘",
       ["节点磁盘 100%，新 Pod 无法拉取镜像",
        "docker system df 可回收 150GB",
        "kubelet: FailedCreatePodSandBox no space"],
       "CI 每天构建 20+ 镜像版本未清理，悬空镜像 150GB + 停止容器可写层 30GB",
       ["docker image prune -a --filter 'until=168h'",
        'daemon.json: {"storage-opt": ["size=10G"]}',
        "cron: docker system prune -af --volumes --filter 'until=72h'",
        "节点磁盘 > 80% 告警"],
       ["磁盘满","Docker","镜像","Kubernetes"],[s],
       "Docker 需要定期清理悬空镜像和停止容器")

# 15 条：inode 耗尽
for s in ps(SVC,15):
    mk(f"inode 耗尽导致 {s} 无法创建文件",
       ["df -h 60% 但 df -i 100%",
        "创建文件: No space left on device",
        "文件数 2000 万+"],
       "会话缓存每会话一个文件，2000 万小文件耗尽 inode。ext4 inode 在 mkfs 时固定",
       ["find /data/sessions -mtime +1 -delete",
        "会话存储迁移到 Redis",
        "新分区: mkfs.ext4 -i 16384",
        "df -i > 80% 告警"],
       ["inode","磁盘","小文件",s],[s],
       "磁盘监控不能只看容量，inode 同样需要告警")

print(f"Disk cases generated: 281-{next(ctr)-1}")