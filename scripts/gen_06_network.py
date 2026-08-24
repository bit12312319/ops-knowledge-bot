# C:\It\PyCharm\langchain_vibecoding\ops-knowledge-bot\scripts\gen_06_network.py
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
ctr = itertools.count(551)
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

# 18 条：DNS 异常
for _ in range(18):
    s=random.choice(SVC)
    mk(f"DNS 解析异常导致 {s} 全部超时",
       [f"{s} 调用下游全部超时",
        "ping 域名不通但 ping IP 正常",
        "nslookup 返回 SERVFAIL"],
       "CoreDNS Pod 内存 limit 128Mi 被 OOMKill，新 Pod 启动期间 DNS 全部失败",
       ["CoreDNS 内存 limit 提升到 512Mi",
        "CoreDNS anti-affinity 多副本不同节点",
        "服务间添加 IP 直连 fallback",
        "DNS 解析成功率监控"],
       ["DNS","CoreDNS","网络","Kubernetes"],[s,random.choice(SVC)],
       "DNS 是基础设施核心，CoreDNS 需足够资源和冗余")

# 18 条：防火墙误拦截
for _ in range(18):
    s1,s2=ps(SVC,2)
    mk(f"防火墙规则误拦截 {s1} 到 {s2} 内网调用",
       [f"{s1} 调用 {s2}: Connection timed out",
        "telnet 目标端口不通，localhost 正常",
        "iptables 新增 DROP 规则匹配目标端口"],
       "安全团队更新防火墙将 10.0.0.0/8 的 8080 加入黑名单，误配导致内网也被拦截",
       ["iptables-restore < rules.v4.bak 回滚",
        "区分源地址，内网白名单放行",
        "变更灰度：先一台生效观察 10 分钟",
        "网络连通性自动巡检脚本"],
       ["防火墙","iptables","网络","内网"],[s1,s2],
       "防火墙变更必须区分内外网并灰度验证")

# 18 条：conntrack 满
for _ in range(18):
    s=random.choice(SVC)
    mk(f"TCP conntrack 表满导致 {s} 丢包",
       ["dmesg: nf_conntrack table full dropping packet",
        "服务间间歇性超时",
        "TIME_WAIT 连接 200 万+"],
       "高并发短连接 TIME_WAIT 累积 200 万，nf_conntrack 表满后新连接被丢弃",
       ["sysctl -w net.netfilter.nf_conntrack_max=1048576",
        "sysctl -w net.ipv4.tcp_tw_reuse=1",
        "服务间改 HTTP keep-alive 长连接",
        "conntrack 使用率监控"],
       ["conntrack","TCP","TIME_WAIT","网络"],[s],
       "高并发需关注 conntrack 和 TIME_WAIT 复用")

# 18 条：网卡丢包
for _ in range(18):
    s=random.choice(SVC)
    mk(f"网卡丢包导致 {s} 间歇性超时",
       ["接口间歇性超时",
        "ifconfig eth0 RX dropped: 500000+",
        "TCPBacklogDrop: 120000"],
       "突发流量网卡 ring buffer 溢出，当前 256 最大 4096，默认太小",
       ["ethtool -G eth0 rx 4096 tx 4096",
        "sysctl -w net.core.rmem_max=16777216",
        "sysctl -w net.ipv4.tcp_rmem='4096 87380 16777216'",
        "rx_dropped 监控"],
       ["网卡丢包","ring buffer","网络"],[s],
       "高并发需调大网卡 ring buffer")

# 10 条：MTU 不匹配
for _ in range(10):
    s1,s2=ps(SVC,2)
    mk(f"MTU 不匹配导致 {s1} 到 {s2} 大包丢失",
       ["小请求正常，大包超时",
        "ping -s 1472 成功 ping -s 1500 失败",
        "tcpdump 大包重传"],
       "经 VPN 隧道封装增加 50 字节，1500+50 超物理 MTU 被丢弃，ICMP FragNeeded 被防火墙拦截",
       ["ip link set eth0 mtu 1400",
        "iptables TCPMSS --clamp-mss-to-pmtu",
        "sysctl -w net.ipv4.ip_no_pmtu_disc=0",
        "防火墙放行 ICMP Type 3 Code 4"],
       ["MTU","VPN","网络","大包丢失"],[s1,s2],
       "VPN 场景需考虑封装开销降低 MTU")

print(f"Network cases generated: 551-{next(ctr)-1}")