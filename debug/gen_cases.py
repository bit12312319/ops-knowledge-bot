"""
合成运维案例生成器 —— 从模板组合生成 10000 条案例
用法: .venv\Scripts\python.exe debug\gen_cases.py
"""

import json
import random
import os
from pathlib import Path
from datetime import datetime, timedelta

KB_DIR = Path(__file__).resolve().parent.parent / "backend" / "data" / "knowledge_base"

random.seed(42)  # 可复现

# ═══════════════════════════════════════════════════════════
# 组件池
# ═══════════════════════════════════════════════════════════

SERVICES = [
    "api-gateway", "payment-service", "order-service", "inventory-service",
    "user-service", "warehouse-service", "notification-service",
    "mysql-users", "mysql-orders", "mysql-payments", "mysql-inventory",
    "mysql-warehouse", "redis-cache", "RabbitMQ", "ElasticSearch",
    "log-processor", "data-sync-worker", "report-service",
    "auth-service", "billing-service", "fraud-detection",
    "shipping-service", "recommendation-engine", "search-indexer",
    "sso-service", "file-storage", "cdn-proxy",
]

SEVERITIES = ["P0", "P1", "P2", "P3"]

ROOT_CAUSE_TEMPLATES = [
    "{service} 的 {component} 配置错误，{detail}",
    "{service} 在 {scenario} 时 {what}，导致 {consequence}",
    "{upstream} 调用 {downstream} 超时未设 {setting}，{result}",
    "{service} {resource} 达到上限 {limit}，{trigger} 导致 {impact}",
    "运维在 {operation} 时误操作了 {target}，{outcome}",
    "新上线的 {feature} 功能引入了 {bug_type}，{effect}",
    "{service} 的 {cache_or_db} {action} 失败，引发 {cascade}",
    "{attack_type} 攻击穿透了 {defense}，{damage}",
    "调度任务 {job_name} 在 {condition} 下 {behavior}，{aftermath}",
    "{service} 升级 {version} 后 {incompat} 不兼容，{symptom}",
]

COMPONENTS = [
    "连接池", "线程池", "JVM 堆内存", "Metaspace", "Nginx upstream",
    "HikariCP", "JedisPool", "HttpClient 连接池", "gRPC channel",
    "Kafka consumer group", "Zookeeper 会话", "数据库连接",
    "缓存 key 序列化", "JSON 反序列化", "日志滚动策略",
]

SCENARIOS = [
    "大促流量洪峰", "深夜批处理", "灰度发布", "故障演练",
    "数据库主从切换", "Redis 集群扩容", "K8s 节点驱逐",
    "网络分区恢复", "证书轮换", "配置热更新",
]

RESOURCE_LIMITS = [
    "连接数 500", "线程数 200", "内存 2GB", "磁盘 500GB",
    "文件描述符 65535", "inode 1000000", "带宽 1Gbps",
    "QPS 10000", "消息积压 100 万", "数据库行数 1 亿",
]

FIX_STEP_POOLS = [
    ["调整 {param} 从 {old} 到 {new}", "加监控告警", "写 runbook"],
    ["重启 {service}", "回滚到上一版本", "扩容实例数", "暂时关闭 {feature}"],
    ["迁移到 {new_tech}", "加缓存层", "限流 + 熔断", "代码修复 + 单元测试"],
    ["加 {resource} 配额", "优化 {component} 配置", "灰度发布验证", "压测确认修复"],
    ["紧急 hotfix", "数据修复脚本", "通知受影响的用户", "复盘 + postmortem"],
]

TAGS_POOL = [
    ["OOM", "内存", "JVM"],
    ["CPU飙升", "性能", "线程"],
    ["磁盘满", "inode", "日志"],
    ["网络超时", "丢包", "连接"],
    ["数据库", "死锁", "慢查询", "连接池"],
    ["缓存", "Redis", "雪崩", "穿透"],
    ["Kubernetes", "Pod", "容器"],
    ["安全", "攻击", "漏洞", "泄露"],
    ["部署", "发布", "回滚", "CI/CD"],
    ["消息队列", "积压", "Kafka", "RabbitMQ"],
    ["配置错误", "环境不一致", "ConfigMap"],
    ["级联故障", "雪崩", "依赖"],
    ["监控", "告警", "盲区"],
    ["GC", "STW", "堆外内存", "Metaspace"],
    ["并发", "竞态", "死锁", "线程安全"],
    ["API", "版本", "兼容性"],
    ["SSL", "证书", "过期"],
    ["DNS", "服务发现", "负载均衡"],
    ["ES", "ElasticSearch", "集群"],
    ["Nginx", "gateway", "代理"],
]


def pick(vals):
    return random.choice(vals)


def pick_n(vals, n):
    return random.sample(vals, min(n, len(vals)))


def fill(template: str, **kwargs) -> str:
    """Template fill with random choices for placeholders."""
    import re
    def replacer(m):
        name = m.group(1)
        if name in kwargs:
            return str(kwargs[name])
        # auto-fill from component pools
        if name == "service": return pick(SERVICES)
        if name == "component": return pick(COMPONENTS)
        if name == "scenario": return pick(SCENARIOS)
        if name == "resource": return pick(["内存","CPU","磁盘","连接数","线程数","文件描述符"])
        if name == "limit": return pick(RESOURCE_LIMITS)
        if name == "setting": return pick(["timeout","retry","maxPoolSize","queueCapacity"])
        if name == "what": return pick(["内存泄漏","CPU 飙升","磁盘 IO 阻塞","连接耗尽"])
        if name == "consequence": return pick(["请求超时","服务 OOM","数据库被拖垮"])
        if name == "upstream": return pick(["gateway","payment","order"])
        if name == "downstream": return pick(["inventory","user","warehouse","notification"])
        if name == "result": return pick(["线程堆积","雪崩","超时后无限重试"])
        if name == "trigger": return pick(["并发突增","定时任务","攻击流量"])
        if name == "impact": return pick(["所有请求排队","OOM Kill","CPU Throttling"])
        if name == "operation": return pick(["发布","扩容","迁移","重启","配置变更"])
        if name == "target": return pick(["数据库","Redis集群","Nginx配置","K8s Deployment"])
        if name == "outcome": return pick(["服务不可用 2 小时","数据不一致","全部 Pod 重启"])
        if name == "feature": return pick(["批量导出","实时计算","智能推荐"])
        if name == "bug_type": return pick(["内存泄漏","死循环","NPE","并发竞态"])
        if name == "effect": return pick(["CPU 100%","频繁 OOM","数据错乱"])
        if name == "cache_or_db": return pick(["缓存","数据库连接","Redis 集群"])
        if name == "action": return pick(["过期策略","淘汰机制","主从同步"])
        if name == "cascade": return pick(["所有请求穿透到 DB","缓存数据全部丢失"])
        if name == "attack_type": return pick(["DDoS","SQL 注入","XSS","CSRF"])
        if name == "defense": return pick(["WAF","限流器","熔断器","防火墙"])
        if name == "damage": return pick(["数据库被打满","用户数据泄露","服务完全拒绝"])
        if name == "job_name": return pick(["报表生成","数据同步","缓存预热","对账"])
        if name == "condition": return pick(["数据量过大","内存不足","网络抖动"])
        if name == "behavior": return pick(["死循环","内存溢出","无限重试"])
        if name == "aftermath": return pick(["磁盘写满","CPU 100%","进程被 Kill"])
        if name == "version": return pick(["v2.1","v3.0","v1.5"])
        if name == "incompat": return pick(["API 版本","数据库 schema","序列化格式"])
        if name == "symptom": return pick(["接口报 500","数据读取为空","消费者停止消费"])
        if name == "param": return pick(["maxThreads","poolSize","maxConnections","heapSize"])
        if name == "old": return pick(["10","50","256m","1000"])
        if name == "new": return pick(["100","200","1g","5000"])
        if name == "new_tech": return pick(["K8s","Redis Cluster","gRPC","Kafka Streams"])
        return f"{{{name}}}"
    return re.sub(r"\{(\w+)\}", replacer, template)


def generate_case(idx: int) -> dict:
    """生成一条合成案例"""
    service = pick(SERVICES)
    affected = list(set([service] + pick_n(SERVICES, random.randint(1, 4))))

    # 症状
    symptom_count = random.randint(2, 4)
    symptoms = [
        pick([
            f"{pick(affected)} 响应时间从 {random.randint(10,100)}ms 飙升至 {random.randint(1000,20000)}ms",
            f"{pick(affected)} CPU 使用率 {random.randint(80,100)}%",
            f"{pick(affected)} 内存使用率 {random.randint(85,100)}%",
            f"{pick(affected)} 频繁 Full GC",
            f"错误日志大量 {pick(['OutOfMemoryError','ConnectionTimeout','Deadlock','NullPointerException','StackOverflow'])}",
            f"用户投诉 {pick(['下单失败','支付超时','登录不了','页面打不开'])}率 {random.randint(10,90)}%",
            f"kubectl get pods 显示 {random.choice(['CrashLoopBackOff','ImagePullBackOff','OOMKilled','Pending'])}",
            f"数据库连接数达到 {random.randint(500,5000)}（上限）",
            f"Redis 命中率从 {random.randint(80,95)}% 降到 {random.randint(1,20)}%",
            f"消息队列积压 {random.randint(10,500)} 万条",
            f"磁盘使用率 {random.randint(90,100)}%",
            f"网络丢包率 {random.randint(10,50)}%",
        ])
        for _ in range(symptom_count)
    ]

    # 根因
    root_cause = fill(pick(ROOT_CAUSE_TEMPLATES))

    # 修复步骤
    fix_count = random.randint(3, 5)
    fix_steps = []
    for i in range(fix_count):
        step = pick(pick(FIX_STEP_POOLS))
        fix_steps.append(fill(step))

    # 标签
    tags = pick_n(sum(TAGS_POOL, []), random.randint(3, 6))

    # 日期
    days_ago = random.randint(0, 2000)
    date = (datetime.now() - timedelta(days=days_ago)).strftime("%Y-%m-%d")

    # 标题
    title_templates = [
        f"{service} {pick(['OOM','CPU 飙升','磁盘满','连接耗尽','超时','Crash'])}故障",
        f"{service} {pick(['数据库','缓存','消息队列','网络'])}{pick(['连接泄漏','死锁','雪崩','分区'])}",
        f"由于{root_cause[:30]}导致 {service} {pick(['不可用','性能下降','数据不一致'])}",
        f"{service} {pick(['线程池','连接池','内存池'])}耗尽导致的{pick(['雪崩','级联故障','全链路超时'])}",
        f"{pick(['大促','攻防演练','迁移','升级'])}期间 {service} {pick(['未通过','触发','导致'])} {pick(['压测','告警','回滚'])}",
    ]
    title = pick(title_templates)

    return {
        "id": f"gen-{idx:05d}",
        "title": title,
        "date": date,
        "severity": pick(SEVERITIES),
        "affected_services": affected,
        "symptoms": symptoms,
        "root_cause": root_cause,
        "fix_steps": fix_steps,
        "tags": tags,
    }


def generate_all(count: int = 10000):
    """生成 count 条案例并写入 knowledge_base"""
    for i in range(1, count + 1):
        case = generate_case(i)
        filepath = KB_DIR / f"gen_{i:05d}.json"
        with open(filepath, "w", encoding="utf-8") as f:
            json.dump(case, f, ensure_ascii=False)
        if i % 1000 == 0:
            print(f"  {i}/{count} ...")


if __name__ == "__main__":
    import sys
    count = int(sys.argv[1]) if len(sys.argv) > 1 else 10000
    print(f"生成 {count} 条合成案例...")
    generate_all(count)
    print(f"完成。文件数: {len(os.listdir(KB_DIR))}")
