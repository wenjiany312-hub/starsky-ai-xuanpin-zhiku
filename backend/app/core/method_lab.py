"""第三批方法复核。只消费显式证据，不产生打样授权或 S1 分数。"""
from __future__ import annotations

from collections import defaultdict
from decimal import Decimal
from datetime import date
from math import floor
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, PositiveInt

from app.core import cost_engine

VERSION = "3.1"
CARDS = [
    ("market", "美国叶类目机会", "XP-02/13/30/31/38/45/46", "亚马逊 US 末级叶节点同窗样本与价带结构分析口径", "美国站同叶节点、同窗、同意图及结构用途"),
    ("cost", "采购双上限", "XP-08/17/22/26/40/50", "亚马逊佣金/FBA 费率阶梯与广告前后采购双上限核算口径", "同规格套数有成交价样本，已实测包规并询价"),
    ("design", "改款验证", "XP-54/56", "评论痛点分级、结构微创新与用户愿付价差核验口径", "已有差异点或样品，可做感知与溢价测试"),
    ("supplier", "供应商准入", "XP-49/55", "供应商 5 项硬证、书面交期与样品交付双闸口口径", "同 SKU 书面报价与交付核验"),
    ("trial", "试单止损", "XP-47/48", "最大可承受试错额反推安全首单量与止损线口径", "已拟试单数量、预算与止损条件"),
]


class Evidence(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, allow_inf_nan=False, strict=True)


def num(label, **kwargs):
    return Field(None, title=label, ge=0, **kwargs)


def positive(label):
    return Field(None, title=label, gt=0)


class Scope(Evidence):
    site: str | None = Field(None, title="站点 US")
    leaf: str | None = Field(None, title="叶节点 ID")
    window: str | None = Field(None, title="统计起止（统一窗口）")
    intent: str | None = Field(None, title="购买意图")
    structure: str | None = Field(None, title="结构用途")
    form: str | None = Field(None, title="形态")
    spec: str | None = Field(None, title="规格")
    pack: PositiveInt | None = Field(None, title="每套件数")


class Peer(Scope):
    asin: str | None = Field(None, title="ASIN")
    parent: str | None = Field(None, title="父 ASIN（独立填自身）")
    price: float | None = positive("套价 USD")
    units: int | None = num("窗内父体销量")
    fresh: bool | None = Field(None, title="按本窗定义属新品")


class Quote(Evidence):
    supplier: str | None = Field(None, title="供应商")
    sku: str | None = Field(None, title="SKU")
    spec: str | None = Field(None, title="规格")
    pack: PositiveInt | None = Field(None, title="每套件数")
    moq: PositiveInt | None = Field(None, title="阶梯起订套数")
    price: float | None = positive("元/套")
    source: str | None = Field(None, title="报价凭证")
    quoted: str | None = Field(None, title="日期 YYYY-MM-DD")
    written: bool | None = Field(None, title="书面确认")
    qualified: bool | None = Field(None, title="厂家资质核验通过")


class Study(Scope):
    sku: str | None = Field(None, title="目标 SKU")
    source: str | None = Field(None, title="样本来源 / 日期")
    population: PositiveInt | None = Field(None, title="原榜总行数")
    definition: str | None = Field(None, title="新品定义")
    capture: float | None = num("预计可获取销量 %", le=100)
    target: PositiveInt | None = Field(None, title="窗内目标单量")
    peers: list[Peer] = Field(default_factory=list, title="榜单明细")
    dimensions: str | None = Field(None, title="实测长×宽×高 cm")
    weight: float | None = positive("实测 kg")
    logistics: str | None = Field(None, title="对应包规的物流费凭证")
    fx: float | None = positive("人民币/USD")
    freight: float | None = num("头程 USD")
    fba: float | None = num("履约 USD")
    storage: float | None = num("仓储 USD")
    other: float | None = num("其他 USD")
    referral: float | None = num("佣金 %", le=100)
    returns: float | None = num("退货损失 %", le=100)
    duty: float | None = num("关税 %")
    before: float | None = num("广告前目标 %", le=100)
    after: float | None = num("广告后贡献目标 %", le=100)
    mode: Literal["CPC/CVR", "TACoS"] | None = Field(None, title="广告口径")
    cpc: float | None = num("CPC USD")
    cvr: float | None = Field(None, gt=0, le=100, title="CVR %")
    tacos: float | None = num("TACoS %", le=100)
    quotes: list[Quote] = Field(default_factory=list, title="阶梯报价（每档一行）")
    change: str | None = Field(None, title="改款差异点")
    noticed: bool | None = Field(None, title="用户可感知")
    tested: bool | None = Field(None, title="样测通过")
    proof: str | None = Field(None, title="样测与溢价证据")
    increment: float | None = num("增量成本 元/套")
    premium: float | None = num("可验证溢价 USD")
    quantity: PositiveInt | None = Field(None, title="试单套数")
    budget: float | None = num("最大损失预算 元")
    extra: float | None = num("额外最大损失 元（广告、处置等）")
    stop: float | None = num("止损线 元")
    spent: float | None = num("已损失 元")
    rule: str | None = Field(None, title="监控周期与停投动作")
    conflict: str | None = Field(None, title="其他证据冲突")
    reject: str | None = Field(None, title="人工淘汰原因")


def missing(obj, names):
    return [type(obj).model_fields[k].title for k in names.split() if getattr(obj, k) in (None, "")]


def band(prices):
    values = sorted(prices)
    def quantile(p):
        pos = (len(values) - 1) * p
        i = int(pos)
        return round(values[i] + (values[min(i+1, len(values)-1)] - values[i]) * (pos-i), 2)
    return [quantile(p) for p in (.25, .5, .75)] if values else [None]*3


def ratio(n, d):
    return round(100*n/d, 2) if d and n is not None else None


def market(s, gaps, conflicts):
    keys = "site leaf window intent structure"
    gaps.extend(missing(s, keys+" form spec pack population definition capture target source"))
    if s.site and s.site != "US":
        conflicts.append("仅适用 US")
    if s.population and len(s.peers) > s.population:
        conflicts.append("样本行数超过原榜")
    groups = defaultdict(list)
    parents = defaultdict(set)
    for p in s.peers:
        if p.asin and p.parent:
            parents[p.asin.upper()].add(p.parent.upper())
    log = []
    for i, p in enumerate(s.peers):
        diff = [Scope.model_fields[k].title for k in keys.split() if getattr(s,k) and getattr(p,k)
                and getattr(s,k) != getattr(p,k)]
        absent = missing(s, keys) + missing(p, keys+" asin parent")
        row = {"行": i+1, "ASIN": p.asin, "父体": p.parent}
        log.append(row)
        if diff or p.site and p.site != "US":
            row.update(归类="排除", 理由="、".join(diff) or "非 US")
        elif absent:
            row.update(归类="待核", 理由="缺"+"、".join(absent))
        else:
            groups[p.parent.upper()].append((p, row))
    direct = []
    for parent, rows in groups.items():
        first = rows[0][0]
        if any(len(parents[p.asin.upper()]) > 1 or
               p.model_dump(exclude={"asin","parent"}) != first.model_dump(exclude={"asin","parent"})
               for p,_ in rows):
            conflicts.append(parent+" 父子映射或父体指标不一致")
            for _, row in rows:
                row.update(归类="待核", 理由="父子冲突，补统一父体数据")
            continue
        direct.append(first)
        for j, (_, row) in enumerate(rows):
            row.update(归类="去重" if j else "纳入", 理由="同父体仅计一次" if j else "站点、叶节点、窗口、意图、结构用途一致")
    n = len(direct)
    if not n:
        gaps.append("直竞父体")
    if any(x["归类"]=="待核" for x in log):
        gaps.append("待核行")
    if s.population and len(log)<s.population:
        gaps.append("未覆盖榜单")
    known = [p.units for p in direct if p.units is not None]
    total = sum(known) if n and len(known)==n else None
    fresh = [p for p in direct if p.fresh] if s.definition and n and all(p.fresh is not None for p in direct) else None
    if total is None:
        gaps.append("全体销量")
    elif not total:
        gaps.append("零销量无法计算份额")
    if fresh is None:
        gaps.append("新品标注")
    if any(missing(p,"form spec pack price") for p in direct):
        gaps.append("父体形态/规格/套数/价格")
    bands = []
    target_band = [None]*3
    for key in dict.fromkeys((p.form,p.spec,p.pack) for p in direct):
        group = [p for p in direct if (p.form,p.spec,p.pack)==key]
        prices = [p.price for p in group if p.price]
        a,b,c = band(prices) if all(key) else [None]*3
        bands.append(dict(形态=key[0],规格=key[1],件数=key[2],有效价=len(prices),父体=len(group),P25=a,P50=b,P75=c))
        if key==(s.form,s.spec,s.pack):
            target_band = [a,b,c]
    if target_band[0] is None:
        gaps.append("同款同套价带")
    reachable = int(total*Decimal(str(s.capture))/100) if total is not None and s.capture is not None else None
    summary = dict(原榜=s.population,扫描=len(log),覆盖率=ratio(len(log),s.population) if len(log)<=(s.population or 0) else None,
                   直竞父体=n if log else None,销量已知=len(known) if n else None,销量=total,
                   新品销量=sum(p.units for p in fresh) if fresh is not None and total is not None else None,新品父体=len(fresh) if fresh is not None else None,
                   新品链接占比=ratio(len(fresh),n) if fresh is not None else None,
                   新品销量占比=ratio(sum(p.units for p in fresh),total) if fresh is not None and total else None,
                   父体CR3=ratio(sum(sorted(known,reverse=True)[:3]),total),
                   可达单量=reachable,目标=s.target,差额=reachable-s.target if reachable is not None and s.target else None)
    return summary, target_band, bands, log


def scenario(s, q, price, label, table):
    # 直接使用未舍入的精算核心。变价时按采购 + 头程重算税基。
    result = cost_engine._calc_core(dict(
        sale_local=price, purchase_cny=q.price, fx_to_usd=1, cny_per_usd=s.fx,
        vat_rate=0, vat_included=False, freight_local=s.freight, fba_local=s.fba,
        storage_local=s.storage, other_local=s.other, referral_pct=s.referral/100,
        return_rate=s.returns/100, duty_rate=s.duty/100, target_margin_pct=s.before,
        ad_mode="cpc" if s.mode=="CPC/CVR" else "tacos", cpc_local=s.cpc,
        cvr=(s.cvr or 0)/100, tacos=(s.tacos or 0)/100), table)
    pre, post = result["pre_ad_profit_local"], result["net_profit_local"]

    def ceiling(profit, target):
        limit = q.price + (profit-price*target/100)*s.fx/(1+s.duty/100)
        return floor(limit*100+1e-8)/100

    return dict(供应商=q.supplier,起订=q.moq,报价=q.price,情景=label,售价=price,
                关税=round(result["duty_local"],2),退货=round(result["return_loss_local"],2),
                广告口径=result["ad_basis"],广告费=round(result["ad_cost_local"],2),
                广告前=round(pre,2),广告后=round(post,2),
                前目标=s.before,后目标=s.after,前上限=result["cost_ceiling_cny"],后上限=ceiling(post,s.after),
                双达标=pre+1e-9>=price*s.before/100 and post+1e-9>=price*s.after/100)


def recommendations(s, prd, facts):
    return [
        f"有 {len(s.peers)} 行样本" if s.peers and s.site=="US" else "",
        ("有同款价格或报价" if s.quotes or any(p.price and p.spec==s.spec and p.pack==s.pack and s.pack and s.spec for p in s.peers)
         else "已有精算记录，复核采购条件" if facts.get("cost_model") else "") if s.site=="US" else "",
        "已有改款或打样记录" if s.change or prd else "",
        "已有报价或供应商记录" if s.quotes or (prd.get("supplier_7d") or {}).get("supplier_count") or
        (facts.get("factory_score") or {}).get("shortlist") else "",
        "已拟试单或预算" if s.quantity or s.budget is not None else "",
    ]


def analyse(s, prd, facts=None):
    facts = facts or {}
    gaps = {k:[] for k,*_ in CARDS}
    issues = {k:[] for k,*_ in CARDS}
    summary, prices, bands, log = market(s,gaps["market"],issues["market"])
    if prd.get("site") and s.site and s.site!=prd["site"]:
        issues["market"].append("打样站点与原任务冲突")
    gates = prd.get("gates") or {}
    for key, gate in [("design","gate_a_sample_experience"), ("supplier","gate_b_supplier_delivery"),
                      ("trial","gate_compliance_cost")]:
        status = (gates.get(gate) or {}).get("status")
        if status!="PASS":
            (issues if status=="FAIL" else gaps)[key].append("打样 "+gate+" "+(status or "待核"))
    if prd.get("bulk_po_unblocked") is not True:
        gaps["trial"].append("原 PRD 大货锁未解除")
    gaps["design"] += missing(s,"change noticed tested proof increment premium fx")
    if s.noticed is False or s.tested is False:
        issues["design"].append("感知或样测未通过")
    delta = None
    if not missing(s,"premium fx increment"):
        delta = round(s.premium*s.fx-s.increment,2)
        if delta<=0:
            issues["design"].append("溢价未覆盖增量成本")
    gaps["trial"] += missing(s,"quantity budget extra stop spent rule")
    if s.budget is not None and s.spent is not None and s.spent>=s.budget:
        issues["trial"].append("预算已耗尽，暂停试单与投放")
    if s.stop is not None:
        if s.budget is not None and s.stop>s.budget:
            issues["trial"].append("止损线超预算")
        if s.spent is not None and s.spent>=s.stop:
            issues["trial"].append("已触线，暂停试单与投放")
    ads = " cpc cvr" if s.mode=="CPC/CVR" else " tacos" if s.mode else ""
    gaps["cost"] += missing(s,"dimensions weight logistics fx freight fba storage other referral returns duty before after mode"+ads)
    if prices[0] is None:
        gaps["cost"].append("同款同套价带")
    if s.dimensions:
        try:
            dims = [float(x) for x in s.dimensions.lower().replace("×","x").replace("*","x").split("x")]
            if len(dims)!=3 or not all(0<x<float("inf") for x in dims):
                raise ValueError
        except ValueError:
            gaps["cost"].append("实测尺寸格式应为 长x宽x高")
    gaps["supplier"] += missing(s,"sku spec pack")
    tiers, scenarios, active = [], [], {}
    table = cost_engine.load_fee_table("US")
    suppliers = (prd.get("supplier_7d") or {}).get("suppliers") or []
    seen = set()
    for q in s.quotes:
        matches = [r for r in suppliers if q.supplier and q.supplier in (r.get("name"),r.get("supplier_id"))]
        qualified = len(matches)==1 and matches[0].get("scores_complete") is True
        if not qualified:
            gaps["supplier"].append((q.supplier or "未具名厂家")+" 待对齐打样七维硬证")
        if q.qualified and matches and not qualified:
            issues["supplier"].append((q.supplier or "厂家")+" 自报准入与打样记录冲突")
        reason = missing(q,"supplier sku spec pack moq price source quoted written qualified")
        if any(getattr(q,k)!=getattr(s,k) for k in ("sku","spec","pack")):
            reason.append("SKU/规格/套数不一致")
        if q.written is False or q.qualified is False:
            reason.append("非书面或未通过准入")
        if q.quoted:
            try:
                if date.fromisoformat(q.quoted)>date.today():
                    raise ValueError
            except ValueError:
                reason.append("日期无效")
        if any(r.supplier==q.supplier and r.moq==q.moq and r.sku==q.sku and r.spec==q.spec
               and r.pack==q.pack and r.price!=q.price for r in s.quotes):
            reason.append("同档价格冲突")
        key = (q.supplier, q.moq)
        duplicate = not reason and key in seen
        if not reason:
            seen.add(key)
        tier = dict(厂家=q.supplier,SKU=q.sku,规格=q.spec,件数=q.pack,起订=q.moq,单价=q.price,
                    来源=q.source,日期=q.quoted,书面=q.written,资质=q.qualified,打样七维齐全=qualified,核验="同档去重" if duplicate else "、".join(reason) or "书面与资质已确认",
                    起订占款=round(q.price*q.moq,2) if q.price and q.moq else None,试单最大损失=None)
        tiers.append(tier)
        if duplicate:
            continue
        if reason:
            dest = issues if any(x in reason for x in ("SKU/规格/套数不一致","非书面或未通过准入","日期无效","同档价格冲突")) else gaps
            dest["supplier"].append((q.supplier or "未知厂家")+"："+"、".join(reason))
            continue
        if s.quantity and q.moq<=s.quantity and (q.supplier not in active or active[q.supplier][0].moq<q.moq):
            active[q.supplier]=(q,tier)
        if not gaps["cost"] and s.site=="US":
            for label, price in zip(("保守 P25","基准 P50","乐观 P75"),prices):
                scenarios.append(scenario(s,q,price,label,table))
    if gaps["supplier"] or issues["supplier"]:
        gaps["trial"].append("复核厂家准入")
    if not s.quotes:
        gaps["supplier"].append("同 SKU 书面报价")
    if not seen:
        gaps["supplier"].append("可用报价")
    if not scenarios:
        gaps["cost"].append("可核算阶梯")
    conservative = [x for x in scenarios if x["情景"]=="保守 P25"]
    if conservative and not any(x["双达标"] for x in conservative):
        issues["cost"].append("保守价无达标报价")
    if not active:
        gaps["trial"].append("满足试单数量的报价")
    for q,tier in active.values():
        if not missing(s,"fx freight duty extra spent fba storage other"):
            landed = (q.price+s.freight*s.fx)*(1+s.duty/100)
            loss = round(s.spent+s.extra+s.quantity*(landed+(s.fba+s.storage+s.other)*s.fx),2)
            tier["试单最大损失"]=loss
            if s.budget is not None and loss>s.budget:
                issues["trial"].append(q.supplier+" 最大损失超预算")
        else:
            gaps["trial"].append("补齐到岸与履约成本")
        applicable = [x for x in conservative if x["供应商"]==q.supplier and x["起订"]==q.moq]
        if not applicable:
            gaps["trial"].append(q.supplier+" 试单档保守双目标未证实")
        elif not all(x["双达标"] for x in applicable):
            issues["trial"].append(q.supplier+" 试单档保守双目标未达标")
    if s.reject:
        issues["trial"].append("已人工淘汰："+s.reject)
    prior = ((facts.get("cost_model") or {}).get("inputs") or {}).get("target_margin_pct")
    if s.before is not None and prior is not None and s.before != prior:
        issues["cost"].append(f"复核明示目标 {s.before:g}% 与原精算 {prior}% 不同，按复核目标重算")
    if s.conflict:
        issues["market"].append(s.conflict)
    if gaps["market"] or issues["market"]:
        gaps["cost"].append("样本待复核，情景仅供参考")
    if summary["差额"] is not None and summary["差额"]<0:
        issues["market"].append("可达低于目标")
    if gaps["cost"]:
        gaps["trial"].append("先核准保守采购条件")
    reasons = recommendations(s, prd, facts)
    def status(key):
        if key=="trial" and (any(issues.values()) or any(gaps.values()) or s.reject):
            return "暂停试单"
        if issues[key]:
            return "需处理"
        if gaps[key]:
            return "待补采"
        return "人工复核"

    cards = [dict(方法=name,状态=status(k),推荐依据=why or "待取证",适用=condition,补采="、".join(dict.fromkeys(gaps[k])) or "—",
                  冲突或风险="、".join(issues[k]) or "—",编号=xp,出处=source,版本=VERSION)
             for (k,name,xp,source,condition),why in zip(CARDS,reasons)]
    risks = [v for arr in issues.values() for v in arr]
    todo = [v for arr in gaps.values() for v in arr]
    first = conservative[0] if conservative else {}
    for row,peer in zip(log,s.peers):
        row.update({f.title:getattr(peer,k) for k,f in Peer.model_fields.items() if k not in ("asin","parent")})
    basis = dict(站点=s.site,叶节点=s.leaf,窗口=s.window,意图=s.intent,结构用途=s.structure,
                   形态=s.form,规格=s.spec,件数=s.pack,新品定义=s.definition,获取率=s.capture,
                   目标=s.target,广告模式=s.mode,汇率=s.fx,前目标=s.before,后目标=s.after,试单量=s.quantity,
                   损失预算=s.budget,佣金率=s.referral,退货损失率=s.returns,税率=s.duty)
    if s.mode=="CPC/CVR":
        basis.update(CPC=s.cpc,CVR=s.cvr)
    elif s.mode=="TACoS":
        basis.update(TACoS=s.tacos)
    metrics = dict(**basis,直竞=summary["直竞父体"],可达=summary["可达单量"],差额=summary["差额"],
                   P25=prices[0],P50=prices[1],P75=prices[2],新品销量占比=summary["新品销量占比"],CR3=summary["父体CR3"],
                   最低有效报价=min((x["报价"] for x in conservative),default=None),前上限=first.get("前上限"),后上限=first.get("后上限"),
                   保守达标档数=sum(x["双达标"] for x in conservative) if conservative else None,
                   试单最大损失=max((t["试单最大损失"] for t in tiers if t["试单最大损失"] is not None),default=None),
                   缺证="；".join(dict.fromkeys(todo)) or None,溢价减增量元=delta,大货解锁=prd.get("bulk_po_unblocked"),
                   冲突="；".join(risks) or None,淘汰理由=s.reject,
                   下一步="淘汰" if s.reject else "暂停试单："+issues["trial"][0] if issues["trial"] else
                   "优先处理："+risks[0] if risks else "补采："+todo[0] if todo else "人工复审")
    old_inputs = (facts.get("cost_model") or {}).get("inputs") or {}
    sections = {"方法推荐与补采":cards,
                "核算假设":[dict(费率表="US",最低佣金USD=table["referral_min_local"],
                                  广告计费="广告单" if s.mode=="CPC/CVR" else "混合" if s.mode=="TACoS" else None,
                                  关税基数="采购加头程",价格情景="同形态同规格同套数 P25 / P50 / P75")],
                "原精算参考（不代替实测）":[dict(原售价=old_inputs.get("sale_price_local"),
                        原采购元=old_inputs.get("purchase_cost_cny"),原广告模式=old_inputs.get("ad_mode"),
                        原广告前目标=old_inputs.get("target_margin_pct"),原广告后贡献USD=facts.get("net_profit_after_ad_usd"))],
                "打样厂家核验":[dict(厂家=r.get("name"),编号=r.get("supplier_id"),硬证及评分完整=r.get("scores_complete"),
                                      缺证="、".join(r.get("missing_proofs") or [])) for r in suppliers],
                "打样硬门":[dict(样品体验=(gates.get("gate_a_sample_experience") or {}).get("status"),
                              供应交付=(gates.get("gate_b_supplier_delivery") or {}).get("status"),
                              成本合规=(gates.get("gate_compliance_cost") or {}).get("status"),
                              原大货解锁=prd.get("bulk_po_unblocked"))],"直竞与机会（占比均为 %）":[summary],"形态价带 USD":bands,"逐行归类":log,
                "阶梯与试单（元）":tiers,"三情景（上限为元，售价和损益为 USD，目标为 %）":scenarios,
                "改款与止损":[dict(溢价减增量元=delta,止损线=s.stop,已损失=s.spent,动作=s.rule,大货解锁=prd.get("bulk_po_unblocked"))],
                "复核输入":[{"字段":f.title,"值":getattr(s,k)} for k,f in Study.model_fields.items() if k not in ("peers","quotes")]}
    return dict(metrics=metrics, basis=list(basis), sections=sections, recommended=[k for (k,*_),why in zip(CARDS,reasons) if why])
