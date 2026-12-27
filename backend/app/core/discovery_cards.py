"""选品规则卡的保守局部复核引擎。只注册本地固定函数，导入卡仅提供筛选提示。"""
from datetime import date, timedelta
from typing import Annotated, Literal

from pydantic import Field, StringConstraints

from app.core.method_lab import CARDS, VERSION, Evidence

ORIGIN = "AI 选品智库 V5.0 标准选品规则库（本地确定性复核口径）"
# 以下检索词为本地任务建议，不是放行阈值。
SEEDS = {
    "market": "organizer", "cost": "storage", "design": "leak proof",
    "supplier": "holder", "trial": "kit",
}
BUILTINS = [
    dict(id=k, name=name, source=f"{xp} · {source}", grade="未标注", version=VERSION,
         rule=rule, terms=[SEEDS[k]]) for k, name, xp, source, rule in CARDS
]
for key, name, grade, source, rule, terms in [
    ("XP-37", "同窗需求证伪", "C", "亚马逊 US 同窗宽词/精确词/同义词与点击形态校验口径",
     "核对 US 同窗宽词、精确形态词、同义词与主要点击形态，站外曲线可选", ["organizer", "viral"]),
    ("XP-07", "旺季倒排", "C", "亚马逊季节品起量/峰值/退潮与 FBA 入仓物流周期倒排口径",
     "承接 XP-36，按最迟可售日倒排书面交期和缓冲", ["christmas", "seasonal"]),
    ("XP-11", "同用途组合规格", "C", "亚马逊多词根点击用途交集与工厂组合交付校验口径",
     "交叉核对原词、点击用途和组合交付", ["tray", "stackable"]),
    ("XP-29", "推荐字段核验", "D", "原卡等级 D（仅作候选入口，冲突按D执行）· 亚马逊商机/扩站/新品推荐与类目研究隔离核验口径",
     "分开扩站、新品推荐与类目研究，独立核实美国站", ["new release", "recommendation"]),
]:
    BUILTINS.append(dict(id=key, name=name, grade=grade, source=f"{ORIGIN} · {source}",
                         version="local-1", rule=rule, terms=terms))

Text = Annotated[str, StringConstraints(min_length=1, max_length=500)]
Number = Annotated[float, Field(ge=0)]
Days = Annotated[int, Field(ge=0, le=3650)]
WAIT = "待验证"


def result(reason, state=WAIT, **details):
    return dict(state=state, reason=reason, **details)


class Series(Evidence):
    原词: Text
    单位: Text
    曲线: list[Number]


class Demand(Evidence):
    站点: Text | None = None
    任务: Text
    形态规格: Text
    采样日: date
    周起始日: list[date]
    站外: Series | None = None
    宽词: Series | None = None
    精确: Series | None = None
    同义: list[Series] = []
    主要点击ASIN形态: dict[Text, Text] = {}
    点击完整: bool = False

    def evaluate(self):
        if self.站点 != "US":
            return result("补 US 同窗证据")
        dates = self.周起始日
        required = [self.宽词, self.精确, *self.同义]
        optional = [self.站外] if self.站外 is not None else []
        if (len(dates) < 2 or dates[-1] > self.采样日 or
                any((b-a).days != 7 for a, b in zip(dates, dates[1:])) or
                any(not s or len(s.曲线) != len(dates) for s in required + optional)):
            return result("补齐同窗逐周原曲线、单位和采样日期")
        named = [s for s in required if s is not None]
        if len({s.原词.casefold() for s in named}) != len(named):
            return result("精确、同义、宽词需分开取证")
        values = list(self.主要点击ASIN形态.values())
        if not self.同义 or not values or not self.点击完整:
            return result("补同任务同义词与完整主要点击 ASIN 形态")
        delta = [s.曲线[-1]-s.曲线[0] for s in required]
        if all(x > 0 for x in delta) and all(v == self.形态规格 for v in values):
            return result("站内各序列首尾同升，点击形态吻合，仍需核销量与利润", "本窗支持")
        if all(x < 0 for x in delta[1:]) and self.形态规格 not in values and all(
                v not in ("未知", "待核", "不明") for v in values):
            return result("精确和同义均降，完整主要点击均为其他形态", "本窗证伪")
        return result("信号分歧，核对替代形态与实际转化", "分歧")


class Segment(Evidence):
    天数: Days
    缓冲: Days
    书面依据: Text


class Season(Evidence):
    起量: date
    峰值: date
    退潮: date
    最迟可售: date
    最早启动: date
    入仓: Segment | None = None
    运输: Segment | None = None
    生产: Segment | None = None
    验样: Segment | None = None
    无更快路径凭证: Text | None = None
    旺季库存清货: Text | None = None
    全年库存清货: Text | None = None

    def evaluate(self):
        d = self.最迟可售
        times = {}
        if not (d <= self.起量 <= self.峰值 <= self.退潮):
            return result("复核 XP-36 起量、峰值、退潮与最迟可售日", 最晚启动=None)
        for key in ("入仓", "运输", "生产", "验样"):
            step = getattr(self, key)
            if not step:
                return result("补书面时长与缓冲：" + key, 倒排=times, 最晚启动=None)
            try:
                d -= timedelta(days=step.天数 + step.缓冲)
            except OverflowError as exc:
                raise ValueError("倒排日期越界") from exc
            times[key] = d.isoformat()
        detail = dict(倒排=times, 最晚启动=d.isoformat())
        if self.最早启动 > d:
            if self.无更快路径凭证:
                return result("已错过最晚启动，转下一窗口", "推迟", **detail)
            return result("核实替代交付路径", **detail)
        if not self.旺季库存清货 or not self.全年库存清货:
            return result("补齐旺季和全年库存清货情景", **detail)
        return result("时间路径可行，复核库存敞口", "排期可行", **detail)


class Word(Evidence):
    原词: Text
    点击ASIN用途: dict[Text, Text] = {}
    属性: list[Text] = []
    点击完整: bool = False


class Spec(Evidence):
    任务: Text
    词组: list[Word]
    交付: Text | None = None
    组合供给: Text | None = None
    组合属性: list[Text] = []

    def evaluate(self):
        if len({w.原词 for w in self.词组}) < 2 or any(
                not w.点击完整 or not w.点击ASIN用途 for w in self.词组):
            return result("补两组独立原词和完整点击 ASIN 用途")
        uses = [set(w.点击ASIN用途.values()) for w in self.词组]
        if {self.任务} in uses and any(self.任务 not in u and not u.intersection(
                {"未知", "待核", "不明"}) for u in uses):
            return result("完整点击指向跨用途，不拼接规格", "组合证伪")
        attrs = set(self.组合属性)
        if (any(u != {self.任务} for u in uses) or not self.交付 or not self.组合供给 or
                len(attrs) < 2 or any(not attrs.intersection(w.属性) for w in self.词组)
                or not attrs.issubset({a for w in self.词组 for a in w.属性})):
            return result("补同用途属性交集、组合供给与交付凭证")
        return result("组合仍需独立验证", "生成规格", 规格="＋".join(dict.fromkeys(self.组合属性)))


class Referral(Evidence):
    类型: Literal["扩站", "新品推荐", "类目研究"]
    站点: Text
    日期: date
    预测期: Text | None = None
    原字段定义: dict[Text, Text] = {}
    原字段值: dict[Text, Text] = {}
    US用途: Literal["吻合", "不适配"] | None = None
    用途凭证: Text | None = None
    US规格吻合凭证: Text | None = None
    US价带: Text | None = None
    US直竞: Text | None = None
    US费用: Text | None = None
    US准入: Text | None = None

    def evaluate(self):
        info = dict(具体款退货率=None)
        if self.类型 == "类目研究":
            return result("只作类目背景，另采具体款数据和预测窗口", **info)
        if self.US用途 == "不适配" and self.用途凭证:
            return result("已核实美国用途不适配", "用途证伪", **info)
        if (self.站点 != "US" or self.预测期 in (None, "未知", "待核") or
                not self.原字段值 or self.原字段定义.keys() != self.原字段值.keys() or
                self.US用途 != "吻合" or not all([self.用途凭证, self.US规格吻合凭证,
                                             self.US价带, self.US直竞, self.US费用, self.US准入])):
            return result("补预测期、定义、原值和 US 用途规格价带直竞费用准入独立复核", **info)
        return result("仅候选，转 XP-37 同窗验证，不合并窗口", "候选", **info)


ENGINES = {"XP-37": Demand, "XP-07": Season, "XP-11": Spec, "XP-29": Referral}
