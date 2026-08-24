# C:\It\PyCharm\langchain_vibecoding\ops-knowledge-bot\scripts\gen_09_deploy.py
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
ctr = itertools.count(821)
def rdate():
    s=date(2018,1,1); e=date(2025,12,31)
    return (s+timedelta(days=random.randint(0,(e-s).days))).isoformat()
def sev(): return random.choices(["P0","P1","P2","P3"],weights=[12,30,38,20],k=1)[0]
def ps(lst,n=1): return random.sample(lst,min(n,len(lst))) if n>1 else [random.choice(lst)]
def save(case):
    num=case["id"].split("-")[1]; tag0=case["tags"][0][:15].replace(" ","")
    tag0="".join(c for c in tag0 if c not in r'\/:*?"<>|')
    svc0=case["affected_services"][0].replace("-service","")[:12]
    with open(os.path.join(OUT,f"case_{num}_{tag0}_{svc0}.json"),"w",encoding="utf-8") as f:
        json.dump(case,f,ensure_ascii=False,indent=2)
def mk(title,symptoms,rc,fixes,tags,svcs,lessons=None):
    c={"id":f"case-{next(ctr):03d}","title":title,"date":rdate(),"severity":sev(),
       "affected_services":svcs,"symptoms":symptoms,"root_cause":rc,"fix_steps":fixes,"tags":tags}
    if lessons: c["lessons_learned"]=lessons
    save(c)

# 20 条：环境变量遗漏
for s in ps(SVC,20):
    d=random.choice(DB)
    mk(f"{s} 环境变量遗漏导致连接错误数据库",
       [f"{s} 数据写入测试环境",
        "生产出现测试数据",
        "DB_HOST 指向 test-mysql"],
       "新环境 ConfigMap 未创建，环境变量为空，代码 fallback 到硬编码默认值（测试地址）",
       ["kubectl rollout undo",
        "移除默认值 fallback，缺失时启动失败",
        "部署前检查所有必需环境变量",
        "ConfigMap 校验工具验证完整性"],
       ["部署","环境变量","ConfigMap",s],[s,d],
       "配置缺失必须 fail-fast")

# 20 条：灰度比例过大
for s in ps(SVC,20):
    mk(f"{s} 灰度比例过大导致大面积故障",
       ["50% 用户反馈异常",
        "灰度组错误率 80% 对照组正常",
        "新版本大量 500"],
       "直接灰度 50%，未测试到的边界条件（优惠券+满减除零异常）影响一半用户",
       ["灰度降到 0% 切回旧版",
        "策略: 1%→5%→20%→50%→100% 每阶段 30min",
        "灰度 vs 对照组错误率对比",
        "补充组合场景集成测试"],
       ["灰度发布","部署","回滚",s],[s,"api-gateway"],
       "灰度必须从小比例逐步放量")

# 20 条：滚动更新提前终止
for s in ps(SVC,20):
    mk(f"{s} 滚动更新时旧 Pod 被提前终止",
       ["部署期间 5% 请求 502",
        "支付回调中途被中断",
        "upstream prematurely closed connection"],
       "旧 Pod SIGTERM 后立即退出，支付回调需 45s 处理，长请求被强制中断",
       ["server.shutdown=graceful",
        "terminationGracePeriodSeconds=120",
        "preStop hook: sleep 10 等 Endpoint 摘除",
        "关键操作幂等性"],
       ["滚动更新","优雅关闭","SIGTERM","请求丢失"],[s,"api-gateway"],
       "长连接必须配优雅关闭和足够等待时间")

# 15 条：基础镜像变更
for s in ps(SVC,15):
    mk(f"{s} Dockerfile 基础镜像变更导致缺系统库",
       ["CrashLoopBackOff",
        "error loading shared libraries: libssl.so.1.1",
        "旧版正常新版无法启动"],
       "FROM openjdk:11-jre-slim 自动拉最新，底层从 Debian 10 升 12，libssl 1.1→3.0，BouncyCastle 不兼容",
       ["锁定镜像 digest: FROM openjdk@sha256:...",
        "临时 apt-get install libssl1.1",
        "升级 BouncyCastle 兼容 3.0",
        "CI 镜像 digest 校验"],
       ["Docker","基础镜像","系统库","CrashLoopBackOff"],[s],
       "基础镜像必须锁定版本 digest")

# 15 条：CI 缓存问题
for s in ps(SVC,15):
    mk(f"{s} CI 构建缓存导致打包旧版本依赖",
       ["新版本出现已修复的 bug",
        "jar 中依赖版本与 pom.xml 不一致",
        "本地构建正常 CI 有问题"],
       "Maven 本地仓库缓存旧版本，版本范围 [1.2.0,2.0.0) 缓存中有 1.2.0 被优先选择",
       ["mvn dependency:purge-local-repository",
        "精确版本号而非范围",
        "CI 添加 mvn dependency:tree 对比",
        "容器化 CI 一次性构建环境"],
       ["CI/CD","Maven","缓存","依赖冲突"],[s],
       "CI 缓存需要定期清理或使用一次性环境")

print(f"Deploy cases generated: 821-{next(ctr)-1}")