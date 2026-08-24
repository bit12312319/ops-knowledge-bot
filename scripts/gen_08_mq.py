# C:\It\PyCharm\langchain_vibecoding\ops-knowledge-bot\scripts\gen_08_mq.py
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
MQ=["rabbitmq","kafka-cluster"]
ctr = itertools.count(731)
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

# 25 条：消费者异常重试
for s in ps(SVC,25):
    m=random.choice(MQ)
    mk(f"{s} 消费者异常导致消息反复重试",
       ["某消息被重复消费 1000+ 次",
        f"{s} 日志: 同一条 NullPointerException",
        "死信队列持续增长"],
       "消费者调下游返回 null 未做空判断，NPE。RabbitMQ nack+requeue=true 重新入队又失败，死循环",
       ["修复代码：空值判断+异常捕获",
        "重试最多 3 次，指数退避 1s/2s/4s",
        "超限路由死信队列人工处理",
        "消费者全局异常处理"],
       ["消息队列","重试","死信队列","NPE",s],[s,m],
       "消费者必须有全局异常捕获和合理重试策略")

# 25 条：积压恢复打垮下游
for _ in range(25):
    s=random.choice(SVC); m=random.choice(MQ)
    s2=random.choice([x for x in SVC if x!=s])
    mk(f"{s} 消息积压恢复瞬时流量打垮 {s2}",
       ["消息积压 500 万条",
        f"消费者加速后 {s2} 被打垮 CPU 100%",
        f"{s2} 大量 503"],
       "消费者暂停 2 小时积压 500 万，修复后全速消费，下游 QPS 从 500 暴增到 50000",
       ["RateLimiter.acquire() 限 1000/s",
        "渐进加速: 100→500→2000 QPS",
        "下游 Sentinel 熔断 QPS 上限 5000",
        "积压 > 100000 告警"],
       ["消息队列","积压","限流","瞬时流量"],[s,s2,m],
       "积压恢复必须限流渐进")

# 20 条：Broker 磁盘满
for _ in range(20):
    m=random.choice(MQ)
    mk(f"{m} Broker 磁盘满导致写入失败",
       ["QuotaExceededException",
        "Broker: Log directory /data/kafka is full",
        "所有 MQ 业务暂停"],
       "log.retention.hours=168 数据暴增 3 倍后 7 天日志占满 500GB，>90% 拒绝写入",
       ["log.retention.hours=48",
        "清理旧 segment",
        "扩容至 1TB 或增加 Broker",
        "磁盘 > 80% 告警"],
       ["Kafka","磁盘满","Broker"],[random.choice(SVC),m],
       "MQ 磁盘需监控和合理保留策略")

# 20 条：消息体过大
for s in ps(SVC,20):
    m=random.choice(MQ)
    mk(f"{s} 消息体过大导致传输超时",
       ["生产者 TimeoutException after 30000ms",
        "消费者 fetch 超时",
        "Message size 8MB exceeds max.message.bytes"],
       "订单导出将完整数据序列化为单条消息 8MB，超 Kafka 默认 1MB 限制",
       ["消息只传 ID+变更类型，消费者按需拉取",
        "启用压缩: compression.type=lz4",
        "调大 max.message.bytes=10MB（不推荐）",
        "大数据改文件传输+消息通知"],
       ["消息队列","大消息","Kafka","超时"],[s,m],
       "消息体应轻量，大数据用文件+通知模式")

print(f"MQ cases generated: 731-{next(ctr)-1}")