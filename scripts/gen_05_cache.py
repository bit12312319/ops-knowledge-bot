# C:\It\PyCharm\langchain_vibecoding\ops-knowledge-bot\scripts\gen_05_cache.py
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
RD=["redis-cache","redis-session","redis-rate-limit"]
MQ=["rabbitmq","kafka-cluster"]
ctr = itertools.count(461)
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

# 18 条：BigKey
for s in ps(SVC,18):
    r=random.choice(RD)
    mk(f"{r} BigKey 导致 Redis 单线程阻塞",
       ["Redis 响应延迟 500ms+，正常 key 也被阻塞",
        "redis-cli --bigkeys 发现 hash field 800 万",
        f"{s} 缓存读取全部超时"],
       "所有用户会话存入单个 hash key，HGETALL 遍历 800 万 field 耗时 3 秒，Redis 单线程阻塞",
       ["拆为 'session:{uid}' 独立 key，每个 < 10KB",
        "禁止 HGETALL 大 hash，改用 HSCAN",
        "定期 redis-cli --bigkeys 巡检",
        "hmax-ziplist-entries 128"],
       ["Redis","BigKey","HGETALL","单线程阻塞"],[s,r],
       "Redis 禁止 BigKey，大 hash 必须拆分")

# 18 条：热 key
for s in ps(SVC,18):
    r=random.choice(RD)
    mk(f"{r} 热 key 导致单分片 CPU 打满",
       ["集群某分片 CPU 100%，其他正常",
        "该分片 ops/sec 达 10 万+",
        f"{s} 接口延迟飙升"],
       "爆款商品 key 'stock:10001' 秒杀 QPS 8 万全落单分片达到瓶颈",
       ["本地缓存: Caffeine 5 秒 TTL",
        "DECR + Lua 原子操作",
        "热 key 分片: 'stock:10001:{0-9}'",
        "redis-cli --hotkeys 检测"],
       ["Redis","热key","单分片","秒杀"],[s,r],
       "热 key 需本地缓存+分片双重保护")

# 18 条：缓存穿透
for s in ps(SVC,18):
    r=random.choice(RD); d=random.choice(DB)
    mk(f"{r} 缓存穿透攻击导致 {d} 被打垮",
       [f"{r} 命中率从 95% 降至 10%",
        f"{d} CPU 飙升到 99%",
        "大量查询不存在的 ID"],
       "攻击者构造大量不存在的 ID 查询，缓存和 DB 都没有，每次穿透到 DB",
       ["不存在数据缓存空值 TTL=60s",
        "加布隆过滤器预判 key 是否存在",
        "接入 WAF 限流",
        "添加缓存命中率监控"],
       ["缓存穿透","Redis","布隆过滤器","攻击"],[s,r,d],
       "缓存穿透用空值缓存+布隆过滤器防御")

# 18 条：双写不一致
for _ in range(18):
    s=random.choice(SVC); r=random.choice(RD); d=random.choice(DB)
    mk(f"{s} 缓存与数据库双写不一致",
       ["商品页价格与下单时不一致",
        "修改信息后仍显示旧数据",
        "不一致持续数小时"],
       "先更新 DB 再删缓存，删缓存因网络超时失败。TTL 24 小时，读请求一直命中旧缓存",
       ["延迟双删: 更新DB→删缓存→sleep 500ms→再删缓存",
        "删缓存失败发 MQ 重试队列",
        "重要数据 TTL 不超 30 分钟",
        "定期脚本比对缓存与 DB"],
       ["缓存一致性","双写","Redis","延迟双删"],[s,r,d],
       "缓存删除失败必须有重试机制")

# 18 条：缓存雪崩
for _ in range(18):
    s=random.choice(SVC); r=random.choice(RD); d=random.choice(DB)
    mk(f"{r} 缓存雪崩导致 {d} 被打垮",
       [f"{r} 命中率从 99% 降至 20%",
        f"{d} QPS 暴增 10 倍",
        f"{s} 接口延迟飙升"],
       "大批 key 同时过期（TTL 设相同值），请求全部穿透到 DB，瞬时 QPS 达 DB 上限 5 倍",
       ["TTL 加随机值: TTL + random(0-600s)",
        "热点数据本地缓存 Caffeine 二级缓存",
        "接入 Sentinel 限流降级",
        "缓存过期时间分散设置"],
       ["缓存雪崩","Redis","TTL","数据库"],[s,r,d],
       "缓存 TTL 必须加随机值避免同时过期")

print(f"Cache cases generated: 461-{next(ctr)-1}")