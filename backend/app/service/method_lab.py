"""按运行隔离复核输入与入池标记。历史文件只读，报告按最新硬门生成。"""
import json
import re

from app.core.config import settings
from app.core.jsonio import lock_for, write_json
from app.core.method_lab import CARDS, VERSION, Study, Peer, analyse, recommendations

FILE = "method_lab.json"
NOTES = [
    "仅辅助复核，不改变选品结论、S1 五轴或打样硬门。空白代表缺证。榜单与报价均需人工核实。",
    "以父体为单位。覆盖率分母为原榜行数，新品链接占比分母为直竞父体数，新品销量占比与 CR3 分母为直竞总销量。CR3 按销量前三父体计。",
    "价带按同形态规格套数的有效套价线性插值。可达量按直竞窗内销量乘自估获取率向下取整，不外推未覆盖部分。",
    "三情景只改变售价。按实测包规对应的手填头程和履约费计算，关税基数为采购加头程。双上限分别按广告前与广告后目标反解，负上限表示零采购也无法达标。",
    "CPC/CVR 仅计广告单，TACoS 仅计混合贡献。改款溢价减增量未扣费税，不计入报价情景。",
    "试单按每厂数量可用的最高起订档，假设零回收，累计损失加全批到岸、履约、仓储、其他及额外损失。池内展示各厂最坏值。"
]


def read(path):
    if path.is_symlink():
        raise ValueError("不读取符号链接")
    if not path.exists():
        backup = path.with_name(FILE+".bak")
        if path.name != FILE or not backup.exists():
            return {}
        return read(backup)
    doc = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(doc,dict):
        raise ValueError("文件格式错误")
    return doc


def directory(task):
    root = settings.RUNS_DIR.resolve()
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,127}", task):
        raise ValueError("非法编号")
    d = root/task
    if d.is_symlink() or not (d/"run.json").is_file():
        raise FileNotFoundError(task)
    return d


def load(task):
    d = directory(task)
    meta = read(d/"run.json").get("task") or {}
    if meta.get("task_id",task)!=task:
        raise ValueError("任务编号冲突")
    prd = read(d/"prd_sampling.json")
    saved = read(d/FILE)
    site = meta.get("target_market")
    facts = read(d/"facts.json").get("facts") or {}
    if "study" in saved:
        study = Study.model_validate(saved["study"])
    else:
        peers = []
        for row in facts.get("top_competitors_sample") or []:
            if isinstance(row,dict):
                price = row.get("price")
                peers.append(Peer(asin=row.get("asin"),price=price if site=="US" and type(price) in (float,int) and price>0 else None))
        target = ((facts.get("cost_model") or {}).get("inputs") or {}).get("target_margin_pct")
        before = target if type(target) in (float,int) and 0 <= target <= 100 else None
        study = Study(site=site, peers=peers, before=before)
    if site and study.site!=site:
        raise ValueError("复核站点与原任务不一致")
    return study, prd, saved, meta.get("title") or task, facts


def save(task, study=None, member=None):
    path = directory(task)/FILE
    with lock_for(path):
        _, prd, saved, _, facts = load(task)
        if study is not None:
            site = read(path.parent/"run.json")["task"].get("target_market")
            if site and study.site!=site:
                raise ValueError("站点须与原任务一致")
            analyse(study,prd,facts)
            saved["study"]=study.model_dump()
        if member is not None:
            saved["member"]=member
        saved["version"]=VERSION
        write_json(path,saved)


def workbench(task):
    study, prd, saved, title, facts = load(task)
    result = analyse(study,prd,facts)
    pool, index, errors = [], [], []
    for path in sorted(settings.RUNS_DIR.glob("*/run.json")):
        key = path.parent.name
        try:
            s, p, data, name, f = load(key)
            methods = [card[0] for card, why in zip(CARDS, recommendations(s,p,f)) if why]
            item = dict(id=key,title=name,methods=methods,member=bool(data.get("member")))
            index.append(item)
            if item["member"]:
                review = result if key==task else analyse(s,p,f)
                pool.append(dict(**item,metrics=review["metrics"],basis=review["basis"]))
        except (ValueError,OSError,TypeError,AttributeError) as exc:
            errors.append(key+" 无法读取："+type(exc).__name__)
    differences = []
    if len(pool)>1:
        for k in dict.fromkeys(k for r in pool for k in r["basis"]):
            vals = {r["metrics"].get(k) for r in pool}
            if len(vals)>1 or None in vals or "" in vals:
                differences.append(k)
        if any(r["metrics"]["缺证"] for r in pool):
            differences.append("有候选未补齐证据")
    return dict(**result,study=study.model_dump(),schema=Study.model_json_schema(),
                methods={k:name for k,name,*_ in CARDS},title=title,index=index,pool=pool,
                differences=differences,errors=errors,notes=NOTES,member=bool(saved.get("member")))
