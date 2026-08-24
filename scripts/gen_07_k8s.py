# C:\It\PyCharm\langchain_vibecoding\ops-knowledge-bot\scripts\gen_07_k8s.py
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
ctr = itertools.count(641)
def rdate():
    s=date(2018,1,1); e=date(2025,12,31)
    return (s+timedelta(days=random.randint(0,(e-s).days))).isoformat()
def sev(): return random.choices(["P0","P1","P2","P3"],weights=[8,25,45,22],k=1)[0]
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

# 20 条：liveness probe 误杀
for s in ps(SVC,20):
    mk(f"{s} liveness probe 误杀导致 Pod 反复重启",
       [f"{s} Pod RESTARTS 不断增加",
        "Liveness probe failed: HTTP 503",
        "服务无法 Ready"],
       "liveness 检查 /health 依赖数据库，DB 抖动返回 503→K8s 杀 Pod→重启又连 DB→循环",
       ["liveness 改查 /ping（不依赖外部）",
        "readiness 查 /health（不可用时摘流量）",
        "failureThreshold=5, timeoutSeconds=10",
        "startup probe: initialDelaySeconds=60"],
       ["Kubernetes","liveness","Pod重启","健康检查",s],[s],
       "liveness 不能依赖外部组件")

# 18 条：资源 limit 过低
for s in ps(SVC,18):
    mk(f"{s} 资源 limit 过低导致 CPU throttle",
       [f"{s} 接口慢但 CPU request 只有 50%",
        "kubectl top 显示 CPU 达 limit 100%",
        "dmesg: cgroup throttling CPU"],
       "cpu limit=500m 实际需 1000m，CFS 500ms 周期只允许 500ms，超过即 throttle",
       ["根据压测: cpu:1000m, memory:1Gi",
        "requests=limit Guaranteed QoS",
        "VPA 自动推荐资源",
        "container_cpu_cfs_throttled_seconds_total 监控"],
       ["Kubernetes","资源限制","CPU throttle",s],[s],
       "CPU limit 必须基于压测设定")

# 15 条：镜像拉取失败
for s in ps(SVC,15):
    mk(f"{s} 镜像拉取失败导致部署卡住",
       ["ImagePullBackOff",
        "Events: unauthorized authentication required",
        "滚动更新卡住"],
       "Harbor robot account token 过期（30 天），imagePullSecret 中 token 失效",
       ["更新 token 重建 imagePullSecret",
        "kubectl create secret docker-registry ...",
        "CI/CD token 自动续期",
        "token 过期前 7 天告警"],
       ["Kubernetes","ImagePullBackOff","Harbor","认证"],[s],
       "镜像仓库 token 需自动续期")

# 15 条：HPA 抖动
for s in ps(SVC,15):
    mk(f"{s} HPA 频繁扩缩容导致服务抖动",
       ["Pod 数量 3-15 频繁波动",
        "新 Pod 未 Ready 分配流量 503",
        "缩容时请求被中断"],
       "HPA cpu target 50%，CPU 在 48%-52% 波动，stabilization window 30s 太短频繁扩缩",
       ["stabilizationWindowSeconds=300",
        "targetCPUUtilizationPercentage=70",
        "readinessGate 确保 Ready 才接流量",
        "HPA 事件监控"],
       ["Kubernetes","HPA","扩缩容","抖动"],[s],
       "HPA 需合理 stabilization window")

# 15 条：ConfigMap 未生效
for s in ps(SVC,15):
    mk(f"{s} ConfigMap 更新后 Pod 未感知新配置",
       ["配置改了但行为未变",
        "/etc/config 文件仍是旧值",
        "重启 Pod 才生效"],
       "ConfigMap volume 挂载，kubelet 同步周期 60s。但应用启动时一次性读到内存，后续不再读文件",
       ["Spring Cloud Config @RefreshScope",
        "inotify 监听文件变更",
        "变更后 kubectl rollout restart",
        "配置变更通知+验证"],
       ["Kubernetes","ConfigMap","配置","热更新",s],[s,"config-service"],
       "应用需实现配置 watch 机制")

# 12 条：PDB 过高
for s in ps(SVC,12):
    mk(f"{s} PDB 配置过高导致节点无法维护",
       ["kubectl drain 失败: violate PDB",
        "节点维护被阻塞",
        "Pod 集中在少数节点"],
       "PDB minAvailable=10 但 Deployment 只有 10 副本，drain 任一个都违反约束",
       ["改 maxUnavailable=1",
        "增加副本到 15 留余量",
        "维护前临时调低 PDB",
        "PDB 合理性检查加入 CI"],
       ["Kubernetes","PDB","drain","维护"],[s],
       "PDB 必须留够余量")

print(f"K8s cases generated: 641-{next(ctr)-1}")