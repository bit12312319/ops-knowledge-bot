# C:\It\PyCharm\langchain_vibecoding\ops-knowledge-bot\scripts\gen_10_misc.py
import json, os, random, itertools
from datetime import date, timedelta

OUT = os.path.join(os.path.dirname(__file__), "..", "backend", "data", "knowledge_base")
os.makedirs(OUT, exist_ok=True)
SVC=["order-service","payment-service","inventory-service","user-service","gateway-service",
     "notification-service","auth-service","search-service","recommendation-service",
     "logistics-service","warehouse-service","report-service","config-service","file-service",
     "cache-service","scheduler-service","audit-service","billing-service","analytics-service",
     "export-service","import-service","webhook-service","sms-service","email-service",
     "push-service","media-service","comment-service","risk-service","fraud-service",
     "settlement-service","refund-service","coupon-service","promotion-service",
     "cart-service","product-service","category-service","review-service"]
DB=["mysql-orders","mysql-users","mysql-payments","mysql-inventory","mysql-products"]
RD=["redis-cache","redis-session","redis-rate-limit"]
ctr=itertools.count(911)
def rdate():
    s=date(2018,1,1);e=date(2025,12,31)
    return (s+timedelta(days=random.randint(0,(e-s).days))).isoformat()
def sev(): return random.choices(["P0","P1","P2","P3"],weights=[10,25,45,20],k=1)[0]
def ps(l,n=1): return random.sample(l,min(n,len(l))) if n>1 else [random.choice(l)]
def save(c):
    n=c["id"].split("-")[1];t=c["tags"][0][:15].replace(" ","")
    sv=c["affected_services"][0].replace("-service","")[:12]
    with open(os.path.join(OUT,f"case_{n}_{t}_{sv}.json"),"w",encoding="utf-8") as f:
        json.dump(c,f,ensure_ascii=False,indent=2)
def mk(title,sy,rc,fx,tags,svcs,le=None):
    c={"id":f"case-{next(ctr):03d}","title":title,"date":rdate(),"severity":sev(),
       "affected_services":svcs,"symptoms":sy,"root_cause":rc,"fix_steps":fx,"tags":tags}
    if le: c["lessons_learned"]=le
    save(c)

# ── 15 条：API Key 泄露 ──
for s in ps(SVC,15):
    mk(f"{s} API Key 泄露到公开 GitHub",
       ["安全告警: GitHub 发现有效 Access Key","云账单异常消费 $5000","异常 IP 调用管理接口"],
       "开发将 AWS Key 硬编码在 application.yml 推到公开仓库，攻击者扫描到 Key 后开矿机",
       ["立即轮换 Key 禁用旧 Key","代码移除硬编码改用 Vault","CI 添加 git-secrets 扫描","git filter-branch 清除历史密钥"],
       ["安全","密钥泄露","GitHub",s],[s,"auth-service"],"密钥不能出现在代码中")

# ── 15 条：SQL 注入 ──
for s in ps(SVC,15):
    d=random.choice(DB)
    mk(f"{s} SQL 注入导致数据库被拖库",
       ["UNION SELECT 注入点","异常 SELECT 导出全表","用户数据疑似泄露"],
       "搜索接口 LIKE '%{{user_input}}%' 未转义拼接，输入 \"' UNION SELECT * FROM users --\" 拖库",
       ["改 PreparedStatement + ? 参数化查询","WAF 拦截 SQL 注入特征","数据库账号最小权限","CI 添加 OWASP ZAP 扫描"],
       ["安全","SQL注入",s],[s,d],"所有 SQL 必须参数化查询")

# ── 10 条：SSL 证书过期 ──
for s in ps(SVC,10):
    mk(f"{s} SSL 证书过期导致 HTTPS 全部失败",
       ["HTTPS 请求被拒绝","NET::ERR_CERT_DATE_INVALID","Nginx SSL certificate failed"],
       "SSL 证书过期，certbot cron 因服务器时区变更错过执行",
       ["certbot renew && nginx -s reload","证书过期前 30/7/1 天分级告警","certbot 改 systemd timer","openssl s_client 监控证书到期"],
       ["SSL","证书","Nginx",s],[s],"证书续期必须有监控不能只靠 cron")

# ── 10 条：网关 502 ──
for s in ps(SVC,10):
    mk(f"api-gateway upstream {s} 502 Bad Gateway",
       ["大量 502 Bad Gateway","Nginx: upstream prematurely closed connection",f"{s} 健康检查超时"],
       f"{s} 因 OOM 频繁重启，Nginx upstream 重启期间无法连接，proxy_read_timeout 仅 5s",
       ["proxy_next_upstream_tries=3","proxy_read_timeout=30s","修复后端 OOM","Nginx 502 告警"],
       ["Nginx","502","网关","upstream"],["api-gateway",s],"网关需合理超时和重试配置")

# ── 10 条：限流误伤 ──
for s in ps(SVC,10):
    mk(f"api-gateway 限流规则误伤 {s} 正常流量",
       [f"{s} 正常请求返回 429","限流日志显示正常 IP 被拦截","用户投诉无法使用"],
       "按 IP 限 100 QPS，企业用户 NAT 出口 IP 相同，多用户共享一 IP 被限",
       ["限流维度改 用户ID+IP 组合","企业白名单单独阈值","限流变更灰度验证","误伤率 > 5% 告警"],
       ["网关","限流","429","NAT"],["api-gateway",s],"限流需考虑 NAT 场景")

# ── 10 条：告警风暴 ──
for _ in range(10):
    s=random.choice(SVC)
    mk(f"{s} 告警风暴导致关键告警被淹没",
       ["短时间收到 5000+ 条告警","P0 故障混在 P3 中","运维无法快速定位问题"],
       "微服务架构下下游故障导致上游级联告警，一个根因触发上百条告警，关键告警被淹没",
       ["告警分级: P0 电话+短信 P1 IM P2 邮件","告警收敛: 同一根因合并为一条","AlertManager group_by 聚合相关告警","定期告警演练验证通路"],
       ["监控","告警风暴","AlertManager",s],[s],"告警需要分级和收敛机制")

# ── 10 条：监控盲区 ──
for _ in range(10):
    s=random.choice(SVC)
    mk(f"{s} 监控盲区导致故障发现延迟 4 小时",
       [f"{s} 错误率 50% 但无告警","4 小时后客服反馈才发现","Prometheus 系统指标正常但业务指标缺失"],
       "监控只覆盖 CPU/内存/QPS 系统指标，未覆盖下单成功率/支付成功率等业务指标",
       ["加业务指标埋点（成功数/失败数）","SLA: 成功率 < 99% 立即告警","Grafana 业务看板","每月故障演练验证告警通路"],
       ["监控","盲区","业务指标",s],[s],"监控必须覆盖业务指标不能只看系统指标")

# ── 10 条：网关超时配置 ──
for s in ps(SVC,10):
    mk(f"api-gateway 超时配置不当导致 {s} 请求中断",
       [f"{s} 正常处理 3s 但网关 1s 超时","客户端收到 504 Gateway Timeout",f"{s} 日志显示请求实际处理成功但响应被丢弃"],
       "gateway proxy_read_timeout=1s 但后端报表接口正常需 3s，网关提前断开连接，后端继续处理浪费资源",
       ["proxy_read_timeout=30s 匹配后端最慢接口","不同路由配不同超时: location /api/report timeout=60s","后端添加请求取消检测: context.isCancelled()","添加网关超时分布监控"],
       ["网关","超时","504","配置"],["api-gateway",s],"网关超时需与后端实际处理时间匹配")

print(f"Misc cases generated: 911-{next(ctr)-1}")