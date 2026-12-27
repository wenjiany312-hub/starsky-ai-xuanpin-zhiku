"""离线冒烟自检：不调数据源、不调模型、不花任何额度，几秒跑完。

用途：装好之后先跑一遍，确认依赖齐全、内置方法论能加载、判定引擎和报告渲染正常。
    backend/.venv/bin/python -I backend/test_smoke.py        （Windows：backend\\.venv\\Scripts\\python.exe）
全部通过退出码 0；任何一项失败打印原因并退出 1。
"""
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

CHECKS = []


def check(name):
    def deco(fn):
        CHECKS.append((name, fn))
        return fn
    return deco


@check("依赖与应用可导入")
def _imports():
    from main import app  # noqa: F401
    import openpyxl, yaml, httpx  # noqa: F401,E401


@check("内置方法论全部能加载、没有写错的阈值")
def _packs():
    from app.service.method_pack_service import method_pack_service
    packs = [p for p in method_pack_service.list() if p["source"] == "builtin"]
    assert len(packs) >= 5, f"内置方法论只加载到 {len(packs)} 套"
    bad = {p["id"]: p["warnings"] for p in packs if p.get("warnings")}
    assert not bad, f"内置方法论有没生效的阈值：{bad}"


@check("没有数据时判成「未研判」而不是「暂缓」")
def _no_data_verdict():
    from app.core import rules, scoring
    outcomes = rules.evaluate({})
    axes = scoring.score_axes(outcomes, {}, None)
    v = scoring.decide({}, outcomes, axes, evidence_ratio=0.0)
    assert v["verdict"] == "未研判", v["verdict"]


@check("估算出来的毛利不触发一票否决")
def _estimated_margin():
    from app.core import facts, scoring, rules
    eco = facts.economics(sale_price=12.0, purchase_cost_cny=40.0)["facts"]
    assert eco.get("economics_estimated"), eco
    t = rules.thresholds()
    blockers = scoring._hard_blockers([], eco, t)
    assert not [b for b in blockers if b["rule"] in ("R11", "R12")], blockers


@check("错误信息里的密钥会被打码")
def _redact():
    from app.core.redact import redact
    out = redact("401 for url 'https://x.com/mcp?key=SECRET1234567890&keyword=cat'")
    assert "SECRET" not in out and "keyword=cat" in out, out


@check("数据源把错误写在正文里时不算取数成功")
def _error_body():
    from app.core.connectors import _error_body
    assert _error_body('{"code":"QUOTA_EXCEEDED","message":"额度用完"}')
    assert _error_body({"code": 200, "data": {"x": 1}}) is None


@check("JSON 文件损坏时回退到上一版，不清空历史")
def _jsonio():
    from app.core.jsonio import read_json, write_json
    with tempfile.TemporaryDirectory() as d:
        p = Path(d) / "t.json"
        write_json(p, {"a": 1})
        write_json(p, {"a": 1, "b": 2})
        p.write_text("{broken", encoding="utf-8")
        assert read_json(p, default={}) == {"a": 1}


@check("主文件丢失时从 .bak 恢复任务，不写空覆盖历史")
def _storage_bak_recovery():
    import json
    from app.repository.storage import TaskRepository
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        (root / "tasks.json.bak").write_text(
            json.dumps({"T1": {"task_id": "T1", "keyword": "cat"}}), encoding="utf-8")
        repo = TaskRepository(storage_dir=root)
        assert "T1" in repo._read_all_tasks(), "只剩 .bak 时任务历史被清空"
        repo._write_all_tasks({"T1": {"task_id": "T1"}, "T2": {"task_id": "T2"}})
        bak = json.loads((root / "tasks.json.bak").read_text(encoding="utf-8"))
        assert "T1" in bak, "第一次保存把唯一的完好备份覆盖成了空"


@check("数据源读回响应时断线不自动重发（避免付费工具重复扣点）")
def _mcp_no_double_charge():
    import asyncio
    import httpx
    from app.core.mcp_client import MCPHttpClient, MCPRequestError

    def run(exc_factory):
        calls = {"n": 0}

        class Boom:
            def __init__(self, *a, **k): pass
            async def __aenter__(self): return self
            async def __aexit__(self, *a): return False
            async def post(self, *a, **k):
                calls["n"] += 1
                raise exc_factory()

        real = httpx.AsyncClient
        httpx.AsyncClient = Boom
        try:
            c = MCPHttpClient("sif", "https://example.invalid/mcp")
            c._initialized, c._session_id = True, "s-1"
            try:
                asyncio.run(c.call_tool("market_get_keyword_competition", {"keyword": "cat"}))
            except MCPRequestError as exc:
                return exc, calls["n"]
            raise AssertionError("断线没有报错")
        finally:
            httpx.AsyncClient = real

    err, n = run(lambda: httpx.ReadError("connection reset"))
    assert err.session_expired is False, "读回阶段断线被当成会话失效，会自动重发付费调用"
    assert n == 1, f"读回阶段断线后重发了 {n} 次，付费工具会被重复扣点"
    err2, _ = run(lambda: httpx.ConnectError("unreachable"))
    assert err2.session_expired is True, "连不上数据源时应该允许重连一次"


@check("报告 HTML 能渲染（含中英对照子行）")
def _report():
    from app.core.report_html import render
    html = render("# 测试\n> 结论：**做**\n\n## 用户声音\n- 中文译文\n  原文：English\n")
    assert 'class="sub"' in html and "<h2>" in html


@check("接口路由齐全")
def _routes():
    from main import app
    paths = set(app.openapi().get("paths", {}))
    for need in ("/api/v1/workflows/execute", "/api/v1/method-packs/generate", "/api/v1/system/preflight",
                 "/api/v1/license/status", "/api/v1/license/activate",
                 "/api/v1/system/update/check", "/api/v1/system/update/apply"):
        assert need in paths, f"缺少接口 {need}"


@check("授权码：乱填 / 改过的签名都进不来")
def _license_tamper():
    import base64
    import json as _json
    from app.core import license as lic

    def b64e(b):
        return base64.urlsafe_b64encode(b).decode().rstrip("=")

    body = b64e(_json.dumps({"v": 1, "p": "pro", "n": "t", "e": "2099-01-01", "d": "", "i": "2026-11-02"}).encode())
    zero_sig = b64e(b"\x00" * (lic._K))
    for bad in ("", "XZ2." + body + "." + zero_sig, "XZ1." + body, "XZ1." + body + ".!!!"):
        data, error = lic.decode_key(bad)
        assert data is None and error, f"坏码 {bad[:16]}… 被当成有效"
    data, error = lic.decode_key("XZ1." + body + "." + zero_sig)
    assert data is None and "校验" in error, error


def _with_trial_root(d):
    """把授权/试用状态的三处落点重定向到临时目录，测试不碰真实用户目录。"""
    from app.core import license as lic
    return lic, lic._STATE_ROOT_OVERRIDE


def _seed_trial(lic, started_at, runs_used=0, last_seen=None, tampered=False):
    state = lic._new_trial_state(started_at=started_at, runs_used=runs_used)
    state["last_seen"] = last_seen or lic._today().isoformat()
    if tampered:
        state["tampered"] = True
    lic._persist_trial(state)


@check("试用到期或次数用完 → 拦截跑数，但列表接口仍可读（到期只读）")
def _license_read_only():
    import datetime as _dt
    from fastapi import HTTPException
    from app.core import license as lic

    old = lic._STATE_ROOT_OVERRIDE
    with tempfile.TemporaryDirectory() as d:
        lic._STATE_ROOT_OVERRIDE = Path(d)
        try:
            # 很早开始、已跑 0 次 → 到期
            _seed_trial(lic, "2020-01-01T00:00:00", runs_used=0)
            st = lic.status()
            assert st["state"] == "expired" and not st["can_run"], st
            try:
                lic.require_active("发起选品运行")
                raise AssertionError("试用到期了还能发起运行")
            except HTTPException as exc:
                assert exc.status_code == 402 and ("只读" in str(exc.detail) or "查看" in str(exc.detail)), exc.detail

            # 今天开始、已跑满 30 次 → 次数用完
            today = lic._today().isoformat()
            _seed_trial(lic, today + "T00:00:00", runs_used=30)
            st = lic.status()
            assert st["state"] == "expired" and "30 次" in st["reason"], st

            # 第 14 天 → 时间到期（哪怕只跑了 1 次）；第 13 天且剩 1 次 → 仍在试用
            started_14 = (lic._today() - _dt.timedelta(days=14)).isoformat()
            _seed_trial(lic, started_14 + "T00:00:00", runs_used=1)
            st = lic.status()
            assert st["state"] == "expired" and "14 天" in st["reason"], st
            started_13 = (lic._today() - _dt.timedelta(days=13)).isoformat()
            _seed_trial(lic, started_13 + "T00:00:00", runs_used=29)
            st = lic.status()
            assert st["state"] == "trial" and st["can_run"] and st["trial"]["runs_left"] == 1, st
            lic.consume_run()  # 原子扣一次
            st = lic.status()
            assert st["state"] == "expired" and "30 次" in st["reason"], st

            # 只读接口不受影响：授权状态和运行列表都能打开
            from fastapi.testclient import TestClient
            from main import app
            client = TestClient(app)
            assert client.get("/api/v1/license/status").status_code == 200
            assert client.get("/api/v1/workflows/tasks").status_code == 200
        finally:
            lic._STATE_ROOT_OVERRIDE = old


@check("试用状态防重置：三处副本签名校验、删除自动修复、改坏锁定、时钟回拨拦截")
def _trial_hardening():
    import datetime as _dt
    import json as _json
    from app.core import license as lic

    old = lic._STATE_ROOT_OVERRIDE
    with tempfile.TemporaryDirectory() as d:
        lic._STATE_ROOT_OVERRIDE = Path(d)
        try:
            _seed_trial(lic, lic._today().isoformat() + "T00:00:00", runs_used=7)
            points = lic._trial_points()
            assert len(points) == 3, points
            assert all(p.is_file() for _k, p in points), "试用状态应写入三处副本"
            legacy = points[0][1]

            # 1) 删掉主 trial.json：其余两处仍在，状态不重置并自动补齐
            legacy.unlink()
            st = lic.status()
            assert st["state"] == "trial" and st["trial"]["runs_left"] == 23, st
            assert legacy.is_file(), "删除主文件后没有从其他副本修复"

            # 2) 改主文件想重置次数：签名验不过，锁定试用（不允许洗白重来）
            raw = _json.loads(legacy.read_text(encoding="utf-8"))
            raw["data"]["runs_used"] = 0
            legacy.write_text(_json.dumps(raw), encoding="utf-8")
            st = lic.status()
            assert st["state"] == "expired" and "修改或损坏" in st["reason"], st
            # 锁定标记同步到了三处，后续不能靠删一个文件解锁
            assert all(p.is_file() for _k, p in points)
            st2 = lic.status()
            assert st2["state"] == "expired" and not st2["can_run"], st2

            # 3) 系统日期调回：拦截
            _seed_trial(lic, lic._today().isoformat() + "T00:00:00", runs_used=1,
                        last_seen=(lic._today() + _dt.timedelta(days=3)).isoformat())
            st = lic.status()
            assert st["state"] == "expired" and "日期被调回" in st["reason"], st

            # 4) 旧版无签名 trial.json 可以平滑迁移，并补齐三处签名副本
            for _k, p in points:
                p.unlink(missing_ok=True)
            legacy.parent.mkdir(parents=True, exist_ok=True)
            today = lic._today().isoformat()
            legacy.write_text(_json.dumps({"started_at": today + "T00:00:00", "runs_used": 2}), encoding="utf-8")
            st = lic.status()
            assert st["state"] == "trial" and st["trial"]["runs_left"] == 28, st
            assert all(p.is_file() for _k, p in points), "旧版试用状态没有迁移到三处签名副本"

            # 5) 不再允许环境变量后门改试用参数/目录
            src = Path(lic.__file__).read_text(encoding="utf-8")
            for backdoor in ("AIXP_TRIAL_DAYS", "AIXP_TRIAL_RUNS", "AIXP_LICENSE_DIR"):
                assert backdoor not in src, f"license.py 仍留有环境变量后门 {backdoor}"
            assert (lic.TRIAL_DAYS, lic.TRIAL_RUNS) == (14, 30), (lic.TRIAL_DAYS, lic.TRIAL_RUNS)
        finally:
            lic._STATE_ROOT_OVERRIDE = old


@check("正式授权权限：试用期拦截下载/导出/编辑，激活后可下载，到期恢复只读")
def _license_permissions():
    import datetime as _dt
    from unittest.mock import patch
    from fastapi import HTTPException
    from fastapi.testclient import TestClient
    from app.core import license as lic

    old = lic._STATE_ROOT_OVERRIDE
    with tempfile.TemporaryDirectory() as d:
        lic._STATE_ROOT_OVERRIDE = Path(d)
        try:
            _seed_trial(lic, lic._today().isoformat() + "T00:00:00", runs_used=1)
            st = lic.status()
            assert st["state"] == "trial" and st["can_run"] and not st["can_export"], st
            try:
                lic.require_licensed("下载报告")
                raise AssertionError("试用期居然通过了下载权限检查")
            except HTTPException as exc:
                assert exc.status_code == 402 and "正式授权" in str(exc.detail), exc.detail

            # 未真正落盘任务时：拦截发生在查找任务之前（402 而不是 404）
            from main import app
            client = TestClient(app)
            assert client.get("/api/v1/workflows/tasks/NOPE/files/report.html").status_code == 402
            assert client.post("/api/v1/workflows/tasks/NOPE/export-starsky", json={}).status_code == 402
            assert client.delete("/api/v1/workflows/tasks/NOPE").status_code == 402
            assert client.get("/api/v1/workflows/starsky/config").status_code == 402
            # 查看端点与列表/状态不拦截（试运行可看报告）；不存在任务给 404 说明没被授权拦住
            assert client.get("/api/v1/workflows/tasks/NOPE/view/verdict.json").status_code == 404
            assert client.get("/api/v1/workflows/tasks").status_code == 200

            # 一次性买断码（e=9999-12-31）：永久有效、无到期天数，解锁下载/导出/编辑
            lifetime_payload = {"v": 1, "p": "lifetime", "n": "买断客户", "e": "9999-12-31",
                                "d": lic.device_code(), "i": lic._today().isoformat()}
            with patch.object(lic, "_read_license", return_value="XZ1.fake.signature"), \
                 patch.object(lic, "decode_key", return_value=(lifetime_payload, "")):
                lt = lic.status()
            assert lt["state"] == "licensed" and lt["lifetime"] is True and lt["can_export"] and lt["can_edit"], lt
            assert lt["expires_on"] is None and lt["days_left"] is None, lt

            # 模拟已授权：应通过权限检查（随后因为任务不存在给 404 / 配置 200）
            fake_status = {**st, "state": "licensed", "can_run": True, "can_export": True, "can_edit": True}
            with patch.object(lic, "status", return_value=fake_status):
                lic.require_licensed("下载报告")
                assert client.get("/api/v1/workflows/tasks/NOPE/files/report.html").status_code == 404
                assert client.delete("/api/v1/workflows/tasks/NOPE").status_code == 404
                assert client.get("/api/v1/workflows/starsky/config").status_code == 200

            # 授权到期：只读，可看历史状态但不可下载/导出/运行
            _seed_trial(lic, lic._today().isoformat() + "T00:00:00", runs_used=1)
            expired = {**fake_status, "state": "expired", "can_run": False,
                       "can_export": False, "can_edit": False, "reason": "授权已到期"}
            with patch.object(lic, "status", return_value=expired):
                try:
                    lic.require_licensed("导出")
                    raise AssertionError("到期后还能导出")
                except HTTPException as exc:
                    assert exc.status_code == 402 and "有效授权" in str(exc.detail), exc.detail
        finally:
            lic._STATE_ROOT_OVERRIDE = old


@check("GitHub 一键更新：检查版本、SHA-256 校验、白名单覆盖、备份与本地数据/授权保留")
def _updater_roundtrip():
    import hashlib
    import io
    import zipfile
    from unittest.mock import patch
    from app.core import updater

    res = updater.check_update(lambda: ("v9.9.9", "9.9.9", "https://github.com/x/y/releases/tag/v9.9.9"))
    assert res["has_update"] and res["status"] == "update_available" and res["latest_version"] == "9.9.9", res

    def _offline():
        raise RuntimeError("offline")
    off = updater.check_update(_offline)
    assert off["status"] == "offline" and not off["has_update"], off

    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        (root / "data_storage").mkdir()
        (root / "data_storage/keep.txt").write_text("keep", encoding="utf-8")
        (root / "config/local").mkdir(parents=True)
        (root / "config/local/secret.json").write_text('{"api_key":"secret"}', encoding="utf-8")
        (root / "method_packs/user").mkdir(parents=True)
        (root / "method_packs/user/mine.yaml").write_text("mine", encoding="utf-8")
        (root / "backend/app").mkdir(parents=True)
        (root / "backend/app/old.txt").write_text("old", encoding="utf-8")
        (root / "frontend/dist").mkdir(parents=True)
        (root / "frontend/dist/index.html").write_text("old", encoding="utf-8")

        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as zf:
            zf.writestr("AI选品智库/backend/app/core/config.py", 'APP_VERSION: str = "9.9.9"\n')
            zf.writestr("AI选品智库/frontend/dist/index.html", "<html>new</html>")
            zf.writestr("AI选品智库/backend/app/core/updater.py", "# new updater\n")
            zf.writestr("AI选品智库/data_storage/hacked.txt", "no")
            zf.writestr("AI选品智库/config/local/evil.json", "no")
            zf.writestr("AI选品智库/../evil.txt", "no")
            zf.writestr("AI选品智库/method_packs/user/evil.yaml", "no")
            zf.writestr("AI选品智库/backend/.venv/lib/x.py", "no")
        zip_bytes = buf.getvalue()
        sha = hashlib.sha256(zip_bytes).hexdigest()

        try:
            updater._apply_zip_bytes(zip_bytes, "0" * 64, "9.9.9", base_dir=root, current_version="4.3.4")
            raise AssertionError("SHA-256 不对还能更新")
        except updater.UpdateError as exc:
            assert "SHA-256" in str(exc), exc
        assert not (root / "backend/app/core/config.py").exists()

        out = updater._apply_zip_bytes(zip_bytes, f"{sha}  package.zip\n", "9.9.9",
                                       base_dir=root, current_version="4.3.4")
        assert out["updated_files"] == 3 and out["backup_dir"], out
        assert '9.9.9' in (root / "backend/app/core/config.py").read_text(encoding="utf-8")
        assert "new" in (root / "frontend/dist/index.html").read_text(encoding="utf-8")
        assert (root / "data_storage/keep.txt").read_text(encoding="utf-8") == "keep"
        assert (root / "config/local/secret.json").read_text(encoding="utf-8") == '{"api_key":"secret"}'
        assert (root / "method_packs/user/mine.yaml").read_text(encoding="utf-8") == "mine"
        for forbidden in ("data_storage/hacked.txt", "config/local/evil.json",
                          "method_packs/user/evil.yaml", "backend/.venv/lib/x.py"):
            assert not (root / forbidden).exists(), f"更新触碰了受保护路径：{forbidden}"
        assert not (Path(d).parent / "evil.txt").exists(), "更新包发生路径穿越"
        backup = Path(out["backup_dir"])
        assert (backup / "frontend/dist/index.html").read_text(encoding="utf-8") == "old"
        assert (backup / "manifest.json").is_file()

        with patch.object(updater, "check_update", return_value={
                "current_version": "4.3.4", "latest_version": "9.9.9", "has_update": True,
                "status": "update_available", "latest_tag": "v9.9.9",
                "release_url": "https://github.com/wenjiany312-hub/starsky-ai-xuanpin-zhiku/releases/tag/v9.9.9"}), \
             patch.object(updater, "_asset_platform", return_value="windows"):
            urls = []
            def _download(url):
                urls.append(url)
                return sha.encode("utf-8") if url.endswith(".sha256") else zip_bytes
            res2 = updater.apply_update(base_dir=root, downloader=_download)
            assert res2["updated"] and res2["updated_to"] == "9.9.9" and res2["restart_required"], res2
            assert urls[0].endswith("starsky-ai-xuanpin-zhiku-v9.9.9-windows.zip.sha256"), urls
            assert urls[1].endswith("starsky-ai-xuanpin-zhiku-v9.9.9-windows.zip"), urls


@check("内置离线 HTML 产品手册与 /manual 路由：安装包携带且关键配置章节齐全")
def _bundled_manual():
    from fastapi.testclient import TestClient
    from main import app
    root = Path(__file__).resolve().parents[1]
    manual = root / "docs" / "产品使用说明.html"
    assert manual.is_file(), "缺少 docs/产品使用说明.html"
    html = manual.read_text(encoding="utf-8")
    for needle in ("产品使用说明", "配置接入指引", "MagPie", "SIF", "西柚", "1688", "¥499", "90 天", "14 天", "30 次"):
        assert needle in html, f"产品手册缺少关键内容：{needle}"
    client = TestClient(app)
    res = client.get("/manual")
    assert res.status_code == 200 and "text/html" in res.headers.get("content-type", ""), res.status_code
    assert "AI 选品智库" in res.text and "配置接入指引" in res.text


@check("卡密核销失败处理：Cloudflare 验证网页不误报成卡密无效，保留人工发码兜底")
def _card_redeem_errors():
    import io
    import urllib.error
    from unittest.mock import patch
    from fastapi import HTTPException
    from app.core import license as lic

    def make_http_error(code, body, content_type="application/json"):
        return urllib.error.HTTPError(lic.CARD_REDEEM_URL, code, "err", {"Content-Type": content_type},
                                      io.BytesIO(body.encode("utf-8")))

    # 明确的 JSON 403：保留服务器原因
    with patch.object(lic.urllib.request, "urlopen", side_effect=make_http_error(403, '{"detail":"卡密无效"}', "application/json")):
        try:
            lic.redeem_card_key("SSXP-499-AAAA-BBBB-CCCC")
            raise AssertionError("403 没有抛错")
        except HTTPException as exc:
            assert exc.status_code == 403 and "卡密无效" in str(exc.detail), exc.detail

    # Cloudflare 人机验证 HTML 403：不能提示卡密无效，应给出人工发码兜底
    with patch.object(lic.urllib.request, "urlopen", side_effect=make_http_error(403, "<!DOCTYPE html><title>Just a moment...</title>", "text/html")):
        try:
            lic.redeem_card_key("SSXP-499-AAAA-BBBB-CCCC")
            raise AssertionError("HTML 403 没有抛错")
        except HTTPException as exc:
            assert exc.status_code == 503 and "安全验证" in str(exc.detail) and "229003618" in str(exc.detail), exc.detail

    # 网络断线：同样不丢卡密，提示人工兜底
    with patch.object(lic.urllib.request, "urlopen", side_effect=TimeoutError("timeout")):
        try:
            lic.redeem_card_key("SSXP-499-AAAA-BBBB-CCCC")
            raise AssertionError("网络失败没有抛错")
        except HTTPException as exc:
            assert exc.status_code == 503 and "229003618" in str(exc.detail), exc.detail


@check("发码工具签出的码能验签、能激活、能拒掉别的设备（仅发行方机器）")
def _license_issue_roundtrip():
    import os
    import subprocess
    from unittest.mock import patch
    from app.core import license as lic

    priv = Path(os.environ.get("AIXP_SIGNING_DIR") or (Path.home() / ".aixp-license-signing")) / "private.pem"
    if not priv.exists():
        print("    （本机没有签发私钥，跳过——只对发行方有意义的检查）", end="")
        return
    root = Path(__file__).resolve().parent.parent
    tool = root / "tools" / "license_key.py"
    if not tool.exists():
        return
    old = lic._STATE_ROOT_OVERRIDE
    with tempfile.TemporaryDirectory() as d:
        lic._STATE_ROOT_OVERRIDE = Path(d) / "state"
        try:
            out = Path(d) / "k.txt"
            subprocess.run([sys.executable, "-I", str(tool), "issue", "--name", "自检", "--days", "1",
                            "--any-machine", "--out", str(out)], cwd=str(root), check=True,
                           capture_output=True, text=True)
            key = out.read_text(encoding="utf-8").strip()
            data, error = lic.decode_key(key)
            assert data and data["n"] == "自检", error
            wrong = key[:-2] + ("AA" if key[-2:] != "AA" else "BB")
            assert lic.decode_key(wrong)[0] is None, "改过结尾的码还能用"

            st = lic.activate(key)
            assert st["state"] == "licensed" and st["can_run"] and st["can_export"], st
            lic.require_active("发起选品运行")  # 不抛错
            lic.require_licensed("下载报告")    # 已授权不抛错
            assert lic.deactivate()["state"] != "licensed"

            # 一次性买断码：--until 9999-12-31 签出的码激活后永久有效
            out_lt = Path(d) / "k_lt.txt"
            subprocess.run([sys.executable, "-I", str(tool), "issue", "--name", "买断自检", "--until", "9999-12-31",
                            "--device", lic.device_code(), "--out", str(out_lt)], cwd=str(root), check=True,
                           capture_output=True, text=True)
            st_lt = lic.activate(out_lt.read_text(encoding="utf-8").strip())
            assert st_lt["state"] == "licensed" and st_lt["lifetime"] is True and st_lt["can_export"], st_lt
            assert st_lt["expires_on"] is None and st_lt["days_left"] is None, st_lt
            assert lic.deactivate()["state"] != "licensed"

            # 模拟链动小铺卡密：前缀走在线核销换回 XZ1，再按离线码激活
            with patch.object(lic, "redeem_card_key", return_value=key) as redeem:
                st2 = lic.activate("SSXP-499-AAAA-BBBB-CCCC")
                assert st2["state"] == "licensed", st2
                assert redeem.call_count == 1 and redeem.call_args.args[0] == "SSXP-499-AAAA-BBBB-CCCC"
            assert lic.deactivate()["state"] != "licensed"

            # 绑到别的设备的码，本机激活必须报错
            out2 = Path(d) / "k2.txt"
            subprocess.run([sys.executable, "-I", str(tool), "issue", "--name", "别人的机", "--days", "1",
                            "--device", "1111-2222-3333", "--out", str(out2)], cwd=str(root), check=True,
                           capture_output=True, text=True)
            lic._STATE_ROOT_OVERRIDE = Path(d) / "state2"
            try:
                lic.activate(out2.read_text(encoding="utf-8").strip())
                raise AssertionError("绑定别的设备的码在本机激活成功了")
            except Exception as exc:  # HTTPException(400)
                assert getattr(exc, "status_code", None) == 400, exc
        finally:
            lic._STATE_ROOT_OVERRIDE = old


@check("软性未过项不管几条只降一档，不重复罚分")
def _soft_fail_one_tier():
    from app.core import scoring
    from app.core.rules import RuleOutcome
    axes = {k: {"score": 4.0, "basis": ""} for k in
            ("market_capacity", "competition", "trend", "differentiation", "margin_barrier")}  # 75 分
    outs = [RuleOutcome(id=f"R0{i}", name="x", axis="competition", status="PASS") for i in range(1, 7)]
    outs += [RuleOutcome(id="R14", name="难度", axis="competition", status="FAIL"),
             RuleOutcome(id="R16", name="y", axis="margin_barrier", status="FAIL")]
    v = scoring.decide({"ip_findings_count": 0}, outs, axes, evidence_ratio=1.0)
    assert v["points"] >= 70 and v["verdict"] == "有条件做", (v["points"], v["verdict"], v["reason"])


@check("六道门：缺数据封顶「观察」、表单字符串不误判、用的是用户填的采购价")
def _six_gates_gates():
    from app.core import six_gates as hk
    # 只有发货风险不过、其余全缺：不能跳到「小批量试款」
    assert hk.from_facts({}, {"max_loss_ok": False})["conclusion"] == "观察"
    # 表单传来的 "false" 不是「可承受」
    g = hk.from_facts({}, {"max_loss_ok": "false"})
    assert next(x for x in g["gates"] if x["index"] == 6)["status"] == "fail", g["gates"]
    # 采购价：用户填的 ¥14.3 优先于 1688 中位价 ¥80
    g = hk.from_facts({"supply_price_cny_median": 80, "sale_price_usd": 25},
                      {"purchase_price_cny": 14.3, "cny_usd_rate": 7.2})
    assert g["inputs"]["cost_cny"] == 14.3 and g["inputs"]["rate"] == 7.2, g["inputs"]
    # 六门齐全全过 → 做
    full = {"ip_reviewed": True, "max_loss_ok": True, "product_reason": "两片装性价比",
            "purchase_price_cny": 10, "head_sales": 3000, "target_orders": 300}
    facts = {"sale_price_usd": 29.99, "fba_fee_usd": 5, "search_volume_trend_pct": 5}
    assert hk.from_facts(facts, full)["conclusion"].startswith("做"), hk.from_facts(facts, full)["reason"]


@check("六道门·方法论口径：运营异常封顶、同特征不足封顶、首批用同特征 S、高成本不再打折")
def _six_gates_method_rules():
    from app.core import six_gates as hk
    facts = {"sale_price_usd": 29.99, "fba_fee_usd": 5, "search_volume_trend_pct": 5}
    full = {"ip_reviewed": True, "max_loss_ok": True, "product_reason": "两片装性价比",
            "purchase_price_cny": 10, "head_sales": 3000, "target_orders": 300}
    # 真实口径：全过的案例，加一个运营异常 → 必须降为观察，且写明原因
    g = hk.from_facts(facts, {**full, "anomalies": "合并评论、烧广告"})
    assert g["conclusion"] == "观察" and "运营异常" in g["reason"], g["reason"]
    assert g["anomalies"] == ["合并评论", "烧广告"], g["anomalies"]
    # 同特征只有 1 个 → 观察、置信度低
    g = hk.from_facts(facts, {**full, "peer_count": 1})
    assert g["conclusion"] == "观察" and g["confidence"] == "低", (g["conclusion"], g["confidence"])
    # 同特征 3 个、全过 → 做，但不会是「高」以外的降级误判；2 个 → 置信度「中」
    assert hk.from_facts(facts, {**full, "peer_count": 3})["conclusion"] == "做"
    assert hk.from_facts(facts, {**full, "peer_count": 2})["confidence"] == "中"
    # 首批：给了同特征 S=100 → 100 × k1 × 2 = 200，且口径写明是 S
    g = hk.from_facts(facts, {**full, "peer_avg_monthly": 100})
    assert g["first_batch"] == 200 and "同特征" in g["first_batch_detail"]["basis"], g["first_batch_detail"]
    # 没给 S：回落目标月销 300 × 2 = 600，并标注偏高
    g = hk.from_facts(facts, full)
    assert g["first_batch"] == 600 and "偏高" in g["first_batch_detail"]["basis"], g["first_batch_detail"]
    # 高成本（采购 ¥100）不再打 ×0.7：方法里没有这条线
    g = hk.from_facts(facts, {**full, "purchase_price_cny": 100, "peer_avg_monthly": 100})
    assert g["first_batch"] == 200 and g["first_batch_detail"]["factor"] == 1.0, g["first_batch_detail"]
    # 无产品原因且未饱和不成立 → 产品原因门 fail → 不做（方法 §4 取舍规则）
    no_reason = {k: v for k, v in full.items() if k != "product_reason"}
    g = hk.from_facts(facts, {**no_reason, "low_review_avg": 2, "ref_reviews_median": 100})
    assert g["conclusion"] == "不做" and "产品原因门" in g["reason"], (g["conclusion"], g["reason"])


@check("数据源路由：市场筛选卖家精灵优先、关键词西柚优先、用户指定可覆盖")
def _source_routing():
    from app.core import connectors as C
    # 内置顺序：六道门的筛选动作卖家精灵优先回落 Sorftime；关键词数据西柚（免费）优先
    assert C.CAPABILITY_ROUTES["market.product_search"][:2] == ["sellersprite", "sorftime"], \
        C.CAPABILITY_ROUTES["market.product_search"]
    assert C.CAPABILITY_ROUTES["market.keyword_trend"][0] == "xydc"
    assert C.CAPABILITY_ROUTES["market.keyword_competition"][0] == "sif", "竞争格局必须 SIF 优先（月销字段只有它有）"
    # 用户设置 > 方法包显式指定 > 内置默认
    assert C.resolve_routes("market.product_search") == ["sellersprite", "sorftime", "xydc"]
    assert C.resolve_routes("market.product_search", prefer=["sorftime"]) == ["sorftime"]
    assert C.resolve_routes("market.product_search", prefer=["不存在的源"]) == ["sellersprite", "sorftime", "xydc"]
    old = C.settings_store

    class _Fake:
        def get(self, *a, **k):
            return {"market.product_search": ["sorftime"], "market.keyword_trend": ["bogus", "sif"]}

    C.settings_store = _Fake()
    try:
        assert C.resolve_routes("market.product_search") == ["sorftime"], "用户指定的路由没有生效"
        # 用户手动指定压过方法包声明：用户的选择最先
        assert C.resolve_routes("market.product_search", prefer=["xydc"]) == ["sorftime"], "用户设置应压过包声明"
        # 写错的连接器 id 被丢掉，只留合法的那部分（["bogus","sif"] → ["sif"]）
        assert C.resolve_routes("market.keyword_trend") == ["sif"], C.resolve_routes("market.keyword_trend")
    finally:
        C.settings_store = old
    # 全部候选都没接入时，错误信息要写明该接谁
    msg = C.missing_source_error("market.product_search", ["sellersprite", "sorftime", "xydc"])
    assert "卖家精灵" in msg and "Sorftime" in msg and "接入" in msg, msg
    # 卖家精灵商品筛选参数：月销降序、词组匹配
    req = C._ss_products({"keyword": "silicone baking mat", "country": "US", "size": 100})["request"]
    assert req["order"] == {"field": "total_units", "desc": True} and req["matchType"] == 1, req


@check("同特征竞品筛查：三源样本解析与六道门上游数字")
def _peer_screen_metrics():
    from app.core import facts as F
    ss = {"data": {"items": [
        {"asin": "A1", "title": "mat 1", "price": 20.0, "rating": 4.6, "ratings": 10,
         "units": 1000, "availableDate": 1735689600000},
        {"asin": "A2", "title": "mat 2", "price": 22.0, "rating": 4.5, "ratings": 150,
         "units": 800},
        {"asin": "A3", "title": "mat 3", "price": 18.0, "rating": 4.4, "ratings": 20,
         "units": 600},
        {"asin": "A4", "title": "mat 4", "price": 25.0, "rating": 4.7, "ratings": 900,
         "units": 100},
    ]}}
    rows = F.screen_rows(ss, "sellersprite")
    assert len(rows) == 4 and rows[0]["monthly_orders"] == 1000 and rows[0]["reviews"] == 10, rows[0]
    d = F.peer_metrics(rows)
    assert d["peer_count"] == 4 and d["peer_avg_monthly"] == 625 and d["head_monthly_sales"] == 1000, d
    assert d["low_review_avg"] == 800 and d["low_review_sellers"] == 2, d          # 评论 ≤30：1000、600
    assert d["ref_reviews_median"] == 800 and d["unsaturation_ref_n"] == 1, d      # 100–200：800
    assert d["review_band_difficulty_pct"] == 128.0 and d["unsaturation_ratio"] == 1.0, d
    cliff = d["peer_cliff"]
    assert cliff["ratio"] == 1.33 and cliff["head_tier"] == 2, cliff               # 800 → 600 断崖
    # Sorftime / 西柚的行结构也认得出（-1 = 无数据要变成缺值）
    st = {"data": [{"asin": "B1", "title": "x", "price": 19.9, "ratings": 4.5, "rating_count": 15,
                    "monthly_sales_volume": 700, "online_date": "2026-01-15"},
                   {"asin": "B2", "monthly_sales_volume": -1}]}
    rows2 = F.screen_rows(st, "sorftime")
    assert len(rows2) == 2 and rows2[1]["monthly_orders"] is None and rows2[0]["listed_age_days"] is not None
    xy = {"data": {"list": [
        {"asin": "C1", "asinInfo": {"price": 21.0, "stars": 4.5, "ratings": 12},
         "asinsTrends": {"periods": [{"period": "last30days", "sales": {"value": 900}}]}},
        {"asin": "C2", "asinInfo": {"price": 21.0, "stars": 4.5, "ratings": 120}}]}}
    rows3 = F.screen_rows(xy, "xydc")
    assert rows3[0]["monthly_orders"] == 900 and rows3[1]["monthly_orders"] is None, rows3
    # peer_params：注入参数并带 peer_auto 口径；build() 里样本指标要压过 SIF 竞争格局的小样本
    src = {"peer_screen": {"payload": ss, "connector": "sellersprite", "eid": "EV-9"},
           "low_review_max": 30, "ref_reviews_min": 100, "ref_reviews_max": 200}
    pp = F.peer_params(src)
    assert pp["peer_count"] == 4 and pp["peer_avg_monthly"] == 625 and pp["peer_auto"] is True, pp
    src["competition"] = {"payload": {"top_competitors": [{"monthly_orders": 500, "review_count": 50,
                                                           "price": 20}]}, "connector": "sif", "eid": "EV-8"}
    facts = F.build(src)["facts"]
    assert facts["head_monthly_sales"] == 1000 and facts["review_band_difficulty_pct"] == 128.0, \
        "100 个样本的口径应压过 SIF top10 的小样本"
    assert facts.get("peer_screen_source", "").startswith("sellersprite")


@check("六道门：自动竞品样本出数但置信度封顶「中」")
def _six_gates_peer_auto():
    from app.core import six_gates as hk
    facts = {"sale_price_usd": 29.99, "fba_fee_usd": 5, "search_volume_trend_pct": 5}
    full = {"ip_reviewed": True, "max_loss_ok": True, "product_reason": "两片装性价比",
            "purchase_price_cny": 10, "head_sales": 3000, "target_orders": 300,
            "peer_count": 100, "peer_avg_monthly": 250, "peer_auto": True}
    g = hk.from_facts(facts, full)
    assert g["conclusion"] == "做" and g["confidence"] == "中", (g["conclusion"], g["confidence"])
    assert any("人工确认" in x for x in g["todo"]), g["todo"]
    # 人工口径（不带 peer_auto）仍是「高」——封顶只针对自动样本
    manual = hk.from_facts(facts, {k: v for k, v in full.items() if k != "peer_auto"})
    assert manual["confidence"] == "高", manual["confidence"]


@check("0 条是事实：Reddit / 1688 查成功但为空，记 0 而不是缺数据")
def _empty_is_fact():
    from app.core import facts as F
    f = F.build({"voc": {"payload": [], "eid": "EV-01", "error": None},
                 "supply": {"payload": [], "eid": "EV-02", "error": None, "query": "x"},
                 "ip": {"payload": None, "eid": "EV-03", "error": "超时"}})["facts"]
    assert f.get("voc_count") == 0 and f.get("has_voc") is False, f
    assert f.get("supply_offers") == 0, f
    assert f.get("ip_findings_count") is None, "失败的专利检索不能记成 0 命中"


@check("没有 ASIN 列的中文竞品表也认成竞品表")
def _upload_cn_competitors():
    from app.service.upload_service import UploadService
    with tempfile.TemporaryDirectory() as d:
        u = UploadService()
        u.dir, u.index = Path(d), Path(d) / "index.json"
        m = u.save("t.csv", "品名,售价,评论数,月销量\n甲,12.99,1102,3000\n乙,17.99,611,900\n".encode("utf-8"))
        assert m["kind"] == "competitors", m
        assert u.save("k.csv", "关键词,周搜索量\ndish mat,3000\n".encode())["kind"] == "keywords"


@check("图片地址只许公网：本机 / 局域网地址直接拒")
def _image_url_public_only():
    import asyncio
    from app.service.image_service import fetch_remote
    for url in ("http://127.0.0.1:8006/api/v1/license/status", "http://localhost:8006/x.jpg",
                "http://198.18.0.1/a.jpg", "http://192.168.1.1/a.jpg",
                "http://169.254.169.254/latest/meta-data/", "ftp://example.com/a.jpg"):
        try:
            asyncio.run(fetch_remote(url))
            raise AssertionError(f"{url} 没被拦")
        except ValueError:
            pass


@check("发布包只带买家文档，不带变现方案 / 路线图 / 发码流程")
def _release_docs():
    import importlib.util
    root = Path(__file__).resolve().parents[1]
    tool = root / "tools" / "package_release.py"
    if not tool.exists():
        print("    （买家包里本来就不带 tools/，跳过——只对发行方源码树有意义）", end="")
        return
    spec = importlib.util.spec_from_file_location("package_release", tool)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    docs = {str(p) for p in mod.collect("mac") if str(p).startswith("docs")}
    for bad in ("变现方案", "roadmap", "授权码", "v3_完善规划", "architecture_blueprint", "分发与安装"):
        assert not any(bad in x for x in docs), (bad, docs)
    assert any("安装与使用" in x for x in docs), docs
    assert not any("license_key" in str(p) or "workspace_navigator" in str(p) for p in mod.collect("windows"))



@check("社媒 VOC 前导选品：方法包加载、三重验证三道门与本地语料匹配")
def _voc_lead_method():
    from app.service.method_pack_service import method_pack_service
    from app.core import voc as voc_mod
    from app.service import voc_service
    # 1. 方法包加载
    pack = method_pack_service.get("voc-reddit-lead")
    assert pack is not None, "未找到 voc-reddit-lead 方法包"
    assert pack.get("decision", {}).get("mode") == "voc", "方法包 decision.mode 必须为 voc"
    assert pack.get("thresholds", {}).get("voc", {}).get("min_mentions") is not None

    # 2. 三道门判定
    facts_pass = {
        "voc_lead": {"ok": True, "mentions": 150, "trend_pct": 15.0, "pain_rate": 0.35, "top_pain_pct": 28.0, "top_pain_name": "挑食拒食"},
        "search_volume_weekly": 8800, "search_volume_trend_pct": 25.0, "top3_click_share": 0.22,
    }
    v_pass = voc_mod.decide(facts_pass)
    assert v_pass["verdict"] == "做", f"全过应判「做」，实际判「{v_pass['verdict']}」"
    assert len(v_pass["gates"]) == 3
    assert all(g["status"] == "pass" for g in v_pass["gates"])

    # 平台门不过 -> 证伪「不做」
    facts_fail = dict(facts_pass, search_volume_weekly=200)  # 周搜 < 300 否决
    v_fail = voc_mod.decide(facts_fail)
    assert v_fail["verdict"] == "不做", f"平台门不及格应判「不做」，实际判「{v_fail['verdict']}」"

    # 3. 本地语料匹配（语料库是各人自己的，发布包不带；没有语料就跳过这一步）
    if not any(d.exists() for d in (voc_service.VOC_DATA_DIR / "pet-us" / "patterns" / "samples",
                                    voc_service.VOC_DIR / "corpus")):
        print("    （本机没有本地 VOC 语料库，跳过语料匹配——语料需自行准备）", end="")
        return
    docs, fname = voc_service.find_local_samples("freeze dried food topper")
    assert docs and len(docs) >= 50, f"应匹配到本地语料样本，实际={fname}"


@check("VOC 品类扫描：随包带品类词典，扫描收尾能把状态改成完成 / 失败")
def _voc_scan_status():
    from app.service import voc_service

    # 1. 品类词典跟着包走：没有它，品类扫描一发起就报「没有产品词典」
    cats = {c["id"]: c for c in voc_service.load_categories()}
    assert voc_service.GENERAL_ID in cats, "缺兜底品类配置 config/voc_categories/general-us.json"
    assert any(c.get("products") for c in cats.values()), "没有任何带产品词典的品类配置，品类扫描无法发起"

    # 2. 收尾写状态：以前形参和关键字重名，扫描跑完状态永远停在「运行中」
    old = voc_service.VOC_DIR
    with tempfile.TemporaryDirectory() as tmp:
        voc_service.VOC_DIR = Path(tmp)
        try:
            st = {"scan_id": "VOC-SMOKE", "status": "running", "progress": 0, "log": []}
            voc_service._upd("VOC-SMOKE", st, "完成", 100, status="done")
            saved = voc_service.get_scan("VOC-SMOKE")
            assert saved and saved["status"] == "done" and saved["progress"] == 100, saved
            voc_service._upd("VOC-SMOKE", st, "失败", 70, status="failed", error="x")
            saved = voc_service.get_scan("VOC-SMOKE")
            assert saved["status"] == "failed" and saved["error"] == "x", saved
        finally:
            voc_service.VOC_DIR = old


@check("工程底座：Mac 打包版本号与 APP_VERSION 自动同步，外挂语料路径支持环境变量与本机探测")
def _base_foundation_sync():
    root = Path(__file__).resolve().parents[1]
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))
    import make_mac_app
    from app.core.config import settings
    assert make_mac_app.VERSION == settings.APP_VERSION, (make_mac_app.VERSION, settings.APP_VERSION)
    kb_candidates = settings.resolve_selection_kb_paths()
    assert any("06-选品知识库" in str(p) for p in kb_candidates), kb_candidates
    voc_dir = settings.resolve_voc_data_dir()
    assert "voc-data" in str(voc_dir), voc_dir


@check("灵感雷达第一轨：6国站点目录、巨头/财经降噪、日德三语保留与自定义 Skill 防内网 SSRF")
def _radar_track1_safety_and_i18n():
    import asyncio
    from app.core.radar_catalog import (
        SUPPORTED_SITES, get_site_catalog, calc_cost_tier,
        is_clean_product_signal, normalize_signal_keywords,
    )
    from app.core.radar_collectors import execute_yaml_skill

    assert SUPPORTED_SITES == ("US", "UK", "DE", "JP", "CA", "AU")
    for s in SUPPORTED_SITES:
        cat = get_site_catalog(s)
        assert cat["code"] == s and len(cat["platforms"]) >= 8, (s, cat)

    assert calc_cost_tier(2, False)["tier"] == "light"
    assert calc_cost_tier(5, False)["tier"] == "balanced"
    assert calc_cost_tier(8, True)["tier"] == "deep"

    # 巨头垄断与财经八卦必须拦掉
    assert not is_clean_product_signal("Amazon Gift Card $50", "US")
    assert not is_clean_product_signal("Apple AirPods Pro 2 Case Apple Watch", "US")
    assert not is_clean_product_signal("Amazon Q3 quarterly earnings stock surge tariff news", "US")

    # 正常英/德/日实体商品必须保留且三语词槽不丢字
    assert is_clean_product_signal("silicone sink splash guard", "US")
    assert is_clean_product_signal("Spülbecken Spritzschutz Silikon", "DE")
    assert is_clean_product_signal("珪藻土 水切りマット キッチン", "JP")

    jp_kw = normalize_signal_keywords("珪藻土 水切りマット", "JP")
    assert "珪藻土" in jp_kw["keyword_market"], jp_kw
    de_kw = normalize_signal_keywords("Spülbecken Spritzschutz", "DE")
    assert "Spülbecken" in de_kw["keyword_market"], de_kw

    # 自定义 YAML 采集 Skill 严禁请求内网或非 https 地址
    for bad_url in ("http://127.0.0.1:8006/health", "https://192.168.1.1/feed.xml", "file:///etc/passwd"):
        try:
            asyncio.run(execute_yaml_skill({"id": "bad", "name": "bad", "mode": "rss", "url": bad_url}, "US"))
            raise AssertionError(f"未拦截危险地址: {bad_url}")
        except ValueError:
            pass


@check("灵感雷达第二轨与接口：站点 MCP 可用性过滤、国家码 GB/EU 映射、泛价格带防误算与试用保护")
def _radar_track2_and_api():
    from fastapi.testclient import TestClient
    from main import app
    from app.core import connectors as conn_mod
    from app.service.radar_service import build_workbench_params

    # 1) 站点过滤：JP 只有 TikTok；AU 无雷达 MCP 爆款；DE Temu 映射为 EU；UK TikTok 映射为 GB
    jp_caps = {c["capability"] for c in conn_mod.available_radar_mcp("JP", include_offline=True)}
    assert jp_caps == {"radar.tiktok_trending"}, jp_caps
    au_caps = {c["capability"] for c in conn_mod.available_radar_mcp("AU", include_offline=True)}
    assert au_caps == set(), au_caps
    ca_caps = {c["capability"]: c["connectors"] for c in conn_mod.available_radar_mcp("CA", include_offline=True)}
    assert ca_caps == {"radar.potential_products": ["xydc"]}, ca_caps

    sorftime_def = conn_mod._BY_ID["sorftime"]
    tk_uk_args = conn_mod._adapt_args(sorftime_def, "radar.tiktok_trending", {"keyword": "desk lamp", "country": "UK"})
    assert tk_uk_args["site"] == "GB" and tk_uk_args["name"] == "desk lamp", tk_uk_args
    temu_de_args = conn_mod._adapt_args(sorftime_def, "radar.temu_trending", {"keyword": "desk lamp", "country": "DE"})
    assert temu_de_args["site"] == "EU" and temu_de_args["name"] == "desk lamp", temu_de_args

    # 2) 日本站泛价格带 ¥2400-¥5800 绝不塞进美元 sale 参数
    q = build_workbench_params({
        "site": "JP", "title_zh": "硅藻土沥水垫", "keyword_market": "珪藻土 水切りマット",
        "keyword_en": "diatomite drying mat", "keyword_zh": "硅藻土沥水垫",
        "platform_label": "Amazon JP ABA", "metrics": {"price_hint": "¥2400-¥5800", "unit_price_exact": None},
        "recommended_pack_id": "starsky-s1-quick",
    })
    assert "sale" not in q and q["market"] == "JP" and q["kw"] == "珪藻土 水切りマット" and q["kw_en"] == "diatomite drying mat", q
    assert "¥2400-¥5800" in q["source_note"], q

    # 3) API 路由与只读免拦校验
    client = TestClient(app)
    r_cat = client.get("/api/v1/radar/catalog?site=DE")
    assert r_cat.status_code == 200 and r_cat.json()["site"]["code"] == "DE"
    r_lat = client.get("/api/v1/radar/latest?site=US")
    assert r_lat.status_code == 200


@check("6国选品日历与风暴：跨年备货窗口倒排、南北半球本地化节日、LLM离线兜底与随包打包")
def _calendar_6_sites_and_year_wrap():
    import asyncio
    import datetime
    import importlib.util
    from fastapi.testclient import TestClient
    from main import app
    from app.service import calendar_service

    # 1) 6 国 YAML 齐全且包含各国标志性差异节点
    for s in ("US", "UK", "DE", "JP", "CA", "AU"):
        cal = calendar_service.load_calendar(s)
        assert {e["month"] for e in cal["events"]} == set(range(1, 13)), s

    uk_months = {e["id"]: e["month"] for e in calendar_service.load_calendar("UK")["events"]}
    assert any(m == 3 and "mother" in eid for eid, m in uk_months.items()), uk_months
    ca_months = {e["id"]: e["month"] for e in calendar_service.load_calendar("CA")["events"]}
    assert any(m == 10 and "thanksgiving" in eid for eid, m in ca_months.items()), ca_months
    au_events = calendar_service.load_calendar("AU")["events"]
    assert any("eofys" in e["id"] or "财年" in e["name"] for e in au_events), au_events

    # 2) 跨年倒排测试：12 月 21 日看次年 3 月节日，days_until 必须是正数且命中黄金备货窗
    dec21 = datetime.date(2026, 12, 21)
    win = calendar_service.list_events_with_windows("US", today=dec21, lead_days=85)
    mar_events = [e for e in win["events"] if e["month"] == 3]
    assert mar_events and all(60 <= e["days_until"] <= 110 for e in mar_events), mar_events
    assert any(e["window_status"] == "golden_sea" for e in win["events"]), win["golden_events"]

    # 3) 离线规则兜底头脑风暴（不联网调 LLM 也能产出结构化三语礼品候选卡）
    from unittest.mock import patch
    with tempfile.TemporaryDirectory() as tmp, patch.object(calendar_service, "HISTORY_PATH", Path(tmp) / "history.json"):
        res = asyncio.run(calendar_service.brainstorm_holiday_gifts(
            "JP", calendar_service.load_calendar("JP")["events"][2]["id"],
            audience="独居上班族", use_radar_signals=False, verify_with_mcp=False, allow_llm=False))
        assert calendar_service.list_brainstorms() == [res]
    assert res["generated_by"] == "rule_fallback" and len(res["candidates"]) >= 3, res
    c0 = res["candidates"][0]
    assert c0["keyword_market"] and c0["keywords"]["gift_kw"] and c0["workbench_query"]["pack"] == "seasonal-window", c0

    # 4) HTTP 接口只读可用 & 发布包带齐日历与雷达插件目录
    client = TestClient(app)
    r = client.get("/api/v1/calendar/events?site=AU&lead_days=85")
    assert r.status_code == 200 and len(r.json()["events"]) >= 10

    tool = Path(__file__).resolve().parents[1] / "tools" / "package_release.py"
    if tool.exists():
        spec = importlib.util.spec_from_file_location("package_release", tool)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        packed = {p.as_posix() for p in mod.collect("mac")}
        assert "config/calendars/US.yaml" in packed and "config/calendars/JP.yaml" in packed, packed
        assert "config/radar_skills/crowdfunding_gadgets.yaml" in packed, packed
        assert "config/fee_tables/US.yaml" in packed and "config/fee_tables/JP.yaml" in packed, packed
        assert "config/compliance/checklists.yaml" in packed, packed


@check("雷达来源可信度：排名缺失留空、只选 MCP 不拉默认源、日德实测价和零销量")
def _radar_data_quality():
    import asyncio
    import httpx
    from unittest.mock import AsyncMock, patch
    from app.core import radar_collectors as collectors
    from app.core.radar_catalog import has_product_noun, is_clean_product_signal, normalize_signal_keywords
    from app.service.radar_service import _parse_mcp_items

    assert not is_clean_product_signal("年末跨境邮政包裹延误")
    assert not has_product_noun("ブラッククローバー", "JP")
    assert not has_product_noun("Quarterly marketplace report", "US")
    assert has_product_noun("Spülbecken Spritzschutz", "DE")
    assert has_product_noun("収納ボックス", "JP")
    assert normalize_signal_keywords("収納ボックス", "JP")["keyword_zh"] == "收纳盒"

    html = "".join(
        f'<div class="table-body-item"><a class="table-body-item-words-word">{term}</a>'
        f'<div class="table-body-item-rank">{spans}</div></div>'
        for term, spans in [
            ("silicone mat", "<span>—</span><span>15</span>"),
            ("sink rack", "<span>1,234</span>"),
            ("dish organizer", "<span>123</span><span>222</span>"),
        ]
    )
    fake = AsyncMock()
    fake.get.return_value = httpx.Response(200, text=html)
    rows, status = asyncio.run(collectors.fetch_amz123_aba("US", fake))
    assert status["count"] == 3 and rows[0]["metrics"]["rank_delta"] == 99, status
    assert rows[1]["metrics"]["aba_rank"] == 1234 and rows[1]["metrics"]["rank_delta"] is None
    assert rows[2]["metrics"]["aba_rank"] is None and "持平" not in rows[2]["summary"]
    with patch.object(collectors.httpx, "AsyncClient", side_effect=AssertionError("多余公开源请求")):
        assert asyncio.run(collectors.collect_first_track("US", [])) == ([], [], [])
    with patch.object(collectors.ArcticShift, "search", autospec=True, return_value=[
        {"title": "desk organizer", "subreddit": "BuyItForLife", "id": "xyz", "score": 8}
    ]) as search:
        rows, status = asyncio.run(collectors.fetch_reddit_arctic("US"))
        assert search.await_count == 2 and status["status"] == "ok" and rows[0]["recommended_pack_id"] == "voc-reddit-lead"
    def item(site, **row):
        return _parse_mcp_items(site, "radar.potential_products", "xydc", [{"title": "dish rack", **row}])[0]
    jp = item("JP", price="¥4,100", monthly_sales=0)
    assert jp["workbench_query"]["sale"] == "27.06" and jp["metrics"]["monthly_sales"] == 0
    assert item("DE", price="19,99 €")["workbench_query"]["sale"] == "21.59"
    for row in ({"price": "¥2,400–¥5,800"}, {"min_price": 2500}, {"price": 500, "currency": "UNKNOWN"}):
        assert "sale" not in item("JP", **row)["workbench_query"]


@check("选品日历端到端：自定义周期、跨站拒绝、只用今日雷达、趋势证据与试用计数隔离")
def _calendar_handoff():
    import datetime
    from unittest.mock import patch
    from fastapi.testclient import TestClient
    from main import app
    from app.core import license as license_service
    from app.core.connectors import CapabilityResult
    from app.service import calendar_service as cal

    client = TestClient(app)
    events = client.get("/api/v1/calendar/events?site=JP&lead_days=110").json()
    assert all(e["window_status"] == "golden_sea" and e["order_deadline_date"] >= events["as_of"]
               for e in events["golden_events"])
    # 按固定档期 ID 选择，避免跨午夜/换季导致 events 列表顺序变化引发误报
    event = next(e for e in events["events"] if e["id"] == "jp-shin-seikatsu")
    body = {"site": "JP", "event_id": event["id"], "lead_days": 110, "verify_with_mcp": True}
    snapshot = {"fetched_at": "2001-01-01T08:00:00", "aba_keywords": [
        {"title_zh": "沥水垫", "keyword_market": "珪藻土 水切りマット", "keyword_en": "drying mat"}]}
    trend = CapabilityResult("market.keyword_trend", True, connector="sif", data={
        "latest": {"search_volume": 11}, "search_volumes": [10] * 4 + [11] * 4})
    with (tempfile.TemporaryDirectory() as tmp,
          patch.object(cal, "HISTORY_PATH", Path(tmp) / "history.json"),
          patch.object(cal.radar_service, "get_latest", return_value=snapshot),
          patch.object(cal.llm_gateway, "chat", return_value={"content": "[]"}),
          patch.object(cal.connector_registry, "available_capabilities", return_value={"market.keyword_trend": ["sif"]}),
          patch.object(cal.connector_registry, "call", return_value=trend) as calls,
          patch.object(license_service, "require_active") as auth,
          patch.object(license_service, "note_run") as counter):
        assert client.post("/api/v1/calendar/brainstorm", json={**body, "site": "US"}).status_code == 422
        rec = client.post("/api/v1/calendar/brainstorm", json=body).json()
        assert rec["lead_days"] == 110 and rec["order_deadline_date"] == event["order_deadline_date"]
        assert rec["radar_signals_used"] == 0 and 0 < calls.await_count <= 5
        cand = rec["candidates"][0]
        assert cand["mcp_trend"]["trend_pct"] == 10 and "sale" not in cand["workbench_query"]
        snapshot["fetched_at"] = datetime.datetime.now().isoformat()
        rec = client.post("/api/v1/calendar/brainstorm", json={**body, "verify_with_mcp": False}).json()
        assert rec["radar_signals_used"] == 1 and rec["candidates"][-1]["workbench_query"]["kw"] == "珪藻土 水切りマット"
        assert auth.call_count == 3
        counter.assert_not_called()


@check("雷达增强按站点过滤且同一能力最多请求一次")
def _radar_mcp_budget():
    import asyncio
    from unittest.mock import patch
    from app.core import connectors as conn
    cap = "radar.potential_products"
    reg = conn.connector_registry
    with (patch.object(reg, "_bound"), patch.object(reg, "_enabled", return_value=True),
          patch.object(conn, "user_routes", return_value={cap: ["sorftime", "xydc"]}),
          patch.object(conn._BY_ID["sorftime"], "server_id", "sorftime"),
          patch.object(conn._BY_ID["xydc"], "server_id", "xydc"),
          patch.object(reg, "_call_tool", side_effect=RuntimeError("offline")) as call):
        for site, expected in [("CA", "xydc"), ("US", "sorftime")]:
            call.reset_mock()
            result = asyncio.run(reg.call(cap, {"country": site, "keyword": "desk rack"}))
            assert not result.ok and call.await_count == 1 and call.await_args.args[0] == expected


@check("跨 Agent 扫描和同步：隐藏凭据、去重、禁止覆盖及扫描后偷换命令")
def _mcp_import():
    import json
    from unittest.mock import patch
    from app.core import mcp_import as imp
    from app.api.v1.mcp import _mask
    with tempfile.TemporaryDirectory() as tmp:
        source = Path(tmp) / "config.toml"
        source.write_text('[mcp_servers.sif]\nurl="https://mcp.example/SECRET?auth=SECRET"\n'
                          '[mcp_servers.sif.http_headers]\nAuthorization="SECRET"\n'
                          '[mcp_servers.offline]\nenabled=false\ncommand="ignored"\n')
        other = Path(tmp) / "mcp_config.json"
        other.write_text(json.dumps({"mcpServers": {
            "local_test": {"command": "/bin/echo", "args": ["SECRET"], "env": {"key": "SECRET"}},
            "sif-mcp": {"serverUrl": "https://another.example/sif"},
        }}))
        bad = Path(tmp) / "bad.json"
        bad.write_text("{")
        with patch.object(imp, "_locations", return_value=[
            ("Codex", source, "mcp_servers"), ("Antigravity", other, "mcpServers"), ("Cursor", bad, "mcpServers")
        ]):
            preview, choices = imp.scan({}, [])
            assert "SECRET" not in json.dumps(preview) and preview["hosts"][-1]["error"]
            tokens = {r["id"]: r["token"] for r in preview["items"]}
            assert tokens["offline"] not in choices
            selected = imp.select([tokens["sif"], tokens["local_test"]], choices)
            assert selected[0]["headers"]["Authorization"] == "SECRET" and selected[1]["args"] == ["SECRET"]
            assert "SECRET" not in json.dumps([_mask(s) for s in selected])
            for invalid in ([tokens["sif"], tokens["sif-mcp"]], ["unknown"]):
                try:
                    imp.select(invalid, choices)
                except ValueError:
                    continue
                assert False, "不应接受重复或未知条目"
            other.write_text(other.read_text().replace("/bin/echo", "/bin/other"))
            _, now = imp.scan({"sif": selected[0]}, [])
            assert tokens["local_test"] not in now and len(now) == 1


@check("Cockpit Tools 仅按本机启用状态读取，禁止改写目标主机或泄漏密钥")
def _cockpit_local():
    from unittest.mock import patch
    from app.core.llm_gateway import LLMGateway, LLMError
    with tempfile.TemporaryDirectory() as tmp, patch.object(Path, "home", return_value=Path(tmp)):
        gw = LLMGateway()
        assert not gw.is_configured("cockpit")
        config = Path(tmp) / ".cockpit_tools/codex_local_access.json"
        config.parent.mkdir()
        config.write_text('{"enabled":true,"apiKey":"SECRET","port":51541,"host":"remote.invalid"}')
        assert gw.provider_config("cockpit")["base_url"] == "http://127.0.0.1:51541/v1"
        assert "SECRET" not in str(gw.providers_summary())
        try:
            gw.update_provider("cockpit", base_url="https://remote.invalid")
        except LLMError:
            pass
        else:
            assert False
        config.write_text('{"enabled":false,"apiKey":"SECRET","port":51541}')
        assert not gw.is_configured("cockpit")


@check("英国 Wayfair 新闻只保留本站商品，折扣报道不自动填价")
def _wayfair():
    import asyncio, httpx
    from app.core import radar_catalog as catalog, radar_collectors as rc
    from app.service.radar_service import build_workbench_params
    for site in catalog.SUPPORTED_SITES:
        channels = [p for p in catalog.get_site_catalog(site)["platforms"] if p["id"] == "wayfair_uk"]
        assert bool(channels) == (site == "UK")
        if channels:
            plat = channels[0]
    xml = """<rss><channel><item><title>Wayfair outdoor sofa cut from £300 to £140</title>
    <link>https://news.example/sofa</link></item><item><title>Other store sofa</title>
    <link>https://news.example/other</link></item></channel></rss>"""
    async def collect():
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda _: httpx.Response(200, text=xml))) as client:
            return await rc.fetch_public_platform_rss("UK", plat, client)
    items, st = asyncio.run(collect())
    assert len(items) == 1 and st["count"] == 1 and items[0]["keyword_market"] == "outdoor sofa"
    assert "sale" not in build_workbench_params(items[0])


@check("非美站未确认币种的竞品价格不自动作为美元价")
def _market_currency_guard():
    from app.core import facts
    src = {"competition": {"eid": "EV-02", "connector": "sif", "payload": {
        "top_competitors": [{"asin": "B012345678", "price": 16.99}]}}}
    assert facts.build(src)["facts"]["avg_price_usd"] == 16.99
    assert not facts.build({**src, "target_market": "UK"})["facts"].get("avg_price_usd")


@check("真实采集回归：分段小数、材质冲突、相框误命中、优先同档期雷达词")
def _selection_regressions():
    from app.core import facts
    from app.service.calendar_service import _matching_signals
    rows = {"offers": [{"title": "花园水管挂架 "+mat, "price_hint": hint, "card_text": text}
                       for mat, hint, text in [("铁艺", "3", "¥ 3 .28 运费2元"), ("金属", "13", "¥ 13 .8"), ("塑料", "1", "¥ 1 .55")]]}
    args = dict(query="花园水管挂架", product="金属水管挂架")
    result = facts.parse_1688(rows, **args)
    assert result["supply_offers"] == 2 and result["supply_price_cny_median"] == 8.54
    assert sorted(r["price_cny"] for r in facts.supply_offer_cards(rows, **args)) == [3.28, 13.8]
    kw = "garden hose holder wall mount"
    assert not facts.voc_relevant("DIY Picture Frame Holder Wall Mount", kw)
    assert facts.voc_relevant("My garden hose holder is falling off the wall", kw)
    snap = {"product_signals": [{"keyword_market": "toy"}] * 5, "mcp_items": [
        {"keyword_market": "clothing"}] * 6 + [{"keyword_market": "garden tools"}]}
    assert _matching_signals(snap, {"name": "Garden season"}, "") == [{"keyword_market": "garden tools"}]


@check("卖家精灵附加 notice 时竞品仍进入六道门，保留来源证据")
def _peer_notice():
    import asyncio, json
    from types import SimpleNamespace
    from unittest.mock import Mock
    from app.core import facts
    from app.core.mcp_client import _unwrap_content
    from app.service.selection_engine import SelectionEngine
    payload = {"data": {"items": [
        {"asin": f"B00000000{i}", "units": i * 20, "ratings": 40, "price": 18.99} for i in range(1, 7)
    ]}}
    data = _unwrap_content({"content": [{"type": "text", "text": json.dumps(payload)},
                                        {"type": "text", "text": '{"notice":"version"}'}]})
    assert data["notice"] == "version"
    run = SimpleNamespace(sources={"target_market": "UK"}, ledger=Mock())
    run.ledger.add_result.return_value = "EV-03"
    result = SimpleNamespace(ok=True, data=data, connector="sellersprite", tool="competitor_lookup", elapsed_ms=1)
    asyncio.run(SelectionEngine._fetch_step(Mock(), run, "peers", "market.product_search", "竞品", {},
                                           prefetched=result))
    built = facts.build(run.sources)
    assert facts.peer_params(run.sources)["peer_count"] == built["facts"]["peer_sample_n"] == 6
    assert built["evidence_refs"]["peer_sample_n"] == "EV-03"
    assert not built["facts"].get("avg_price_usd")


@check("v4 第一期收尾：雷达每站 20+ 平台且节点去重，6 国日历每国 14 个档期")
def _v4_phase1_gap_close():
    from app.core.radar_catalog import SUPPORTED_SITES, get_site_catalog
    from app.service import calendar_service
    for s in SUPPORTED_SITES:
        cat = get_site_catalog(s)
        plats = cat["platforms"]
        ids = [p["id"] for p in plats]
        assert len(plats) >= 20, (s, len(plats))
        assert len(ids) == len(set(ids)), f"{s} 平台 ID 重复"
        defaults = [p for p in plats if p.get("default_checked")]
        assert 4 <= len(defaults) <= 6, (s, len(defaults))
        cal = calendar_service.load_calendar(s)
        ev = cal["events"]
        assert len(ev) >= 14, (s, len(ev))
        assert len({e["id"] for e in ev}) == len(ev), f"{s} 日历 ID 重复"
        assert {e["month"] for e in ev} == set(range(1, 13)), s


@check("v4 第二期成本引擎：非美站扣 VAT/GST、精细毛利、保本 CPC 与压力测试")
def _v4_cost_engine():
    from app.core import cost_engine
    z = cost_engine.calculate({"site": "US", "sale_price_local": 30, "purchase_cost_cny": 40,
                               "freight_local": 3, "fba_fee_local": 5, "tacos_pct": 10, "cvr_pct": 10})
    assert z["ok"] and z["summary"]["net_sale_local"] == 30
    # 30 - 佣金4.5 - FBA5 - 采购5.59 - 头程3 - 退货1.5 = 10.41；保本 CPC = 10.41 × 10%
    assert abs(z["summary"]["pre_ad_profit_local"] - 10.41) < 0.02, z["summary"]
    assert abs(z["summary"]["breakeven_cpc_local"] - 1.04) < 0.02, z["summary"]
    assert abs(z["summary"]["breakeven_acos_pct"] - 34.7) < 0.3, z["summary"]
    assert len(z["stress_tests"]) == 6 and z["stress_tests"][0]["key"] == "base"

    uk = cost_engine.calculate({"site": "UK", "sale_price_local": 24, "purchase_cost_cny": 40,
                                "freight_local": 2, "fba_fee_local": 3.6})
    assert uk["ok"] and uk["currency"] == "GBP"
    assert abs(uk["summary"]["net_sale_local"] - 20.0) < 0.01, uk["summary"]
    vat_line = next(x for x in uk["line_items"] if x["key"] == "vat")
    assert abs(abs(vat_line["amount_local"]) - 4.0) < 0.01, vat_line
    assert any("VAT" in a or "GST" in a or "税率" in a for a in uk["assumptions"])
    jp = cost_engine.calculate({"site": "JP", "sale_price_local": 3000, "purchase_cost_cny": 40,
                                "freight_local": 100, "fba_fee_local": 600})
    assert jp["currency"] == "JPY" and abs(jp["summary"]["net_sale_local"] - 2727.27) < 0.1, jp["summary"]

    cpc = cost_engine.calculate({"site": "US", "sale_price_local": 30, "purchase_cost_cny": 40,
                                 "freight_local": 3, "fba_fee_local": 5, "cpc_local": 0.5, "cvr_pct": 10})
    ad_line = next(x for x in cpc["line_items"] if x["key"] == "ad_cost")
    assert abs(abs(ad_line["amount_local"]) - 5.0) < 0.01, ad_line
    assert any(s["key"] == "cpc_up" for s in cpc["stress_tests"])

    from fastapi.testclient import TestClient
    from main import app
    client = TestClient(app)
    r = client.post("/api/v1/tools/profit-calc", json={"site": "DE", "sale_price_local": 25, "purchase_cost_cny": 35})
    assert r.status_code == 200 and r.json()["site"] == "DE" and r.json()["currency"] == "EUR"
    assert client.get("/api/v1/tools/fee-tables").json()["sites"][0]["site"] == "US"
    assert client.post("/api/v1/tools/profit-calc", json={"site": "US"}).json()["ok"] is False


@check("v4 第二期合规双清单：命中认证/出口/清关专项、商标陷阱与多国官方检索入口")
def _v4_compliance():
    from app.core import compliance_checklist as cc
    us = cc.evaluate("US", "儿童电动玩具带锂电池", keyword="kids electric toy")
    assert us["ok"] and us["market"] == "US"
    ids = {x["id"] for x in us["listing_items"]}
    assert {"US-FCC", "US-CPC"} <= ids, ids
    assert any(x["id"] == "US-FCC" for x in us["listing_items"]) and any(x["id"] == "US-CPC" for x in us["listing_items"])
    assert any(x["id"] == "CN-EXPORT-BATTERY" for x in us["customs_export_items"])
    assert any(x["id"] == "US-IMPORT-BASE" for x in us["customs_import_baseline"])
    assert any("商标" in x["name"] for x in us["links"]["trademark"])
    assert us["documents"]["export"] and us["documents"]["import"] and us["documents"]["listing"]

    de = cc.evaluate("DE", "木质厨房水杯", keyword="wooden kitchen cup")
    de_ids = {x["id"] for x in de["listing_items"]}
    assert "DE-LFGB" in de_ids and any(x["id"] == "CN-EXPORT-WOOD" for x in de["customs_export_items"])
    assert any("euipo" in x["url"] for x in de["links"]["trademark"])

    trap = cc.evaluate("UK", "velcro strap for cable", keyword="velcro strap")
    assert trap["trademark_traps"] and trap["trademark_traps"][0]["term"].lower() == "velcro"
    md = "\n".join(cc.to_markdown(de))
    assert "上架前审核" in md and "中国海关出口报关" in md and "目的国清关" in md

    from fastapi.testclient import TestClient
    from main import app
    client = TestClient(app)
    r = client.post("/api/v1/tools/compliance-checklist", json={
        "market": "JP", "text": "蓝牙耳机 充电", "keyword": "wireless earbuds"})
    assert r.status_code == 200 and r.json()["market"] == "JP"
    jp_ids = {x["id"] for x in r.json()["listing_items"]}
    assert "JP-RADIO" in jp_ids and "JP-PSE" in jp_ids


@check("v4 第二期工厂七维与 Shopee 比价：评分字段完整、缺失标注待确认、跨站解析与能力路由")
def _v4_factory_shopee():
    from app.core import factory_score as fs
    from app.core import shopee_compare as sc
    payload = {"offers": [
        {"offer_id": "1234567890", "title": "不锈钢 保温杯 定制 logo 跨境 亚马逊 FBA",
         "price_hint": "¥12.5", "card_text": "实力商家 源头工厂 支持定制 打样 48小时发货 跨境出口 ISO9001", "moq": 50},
        {"offer_id": "1234567891", "title": "普通塑料杯", "price_hint": "¥25", "card_text": "", "moq": 1000},
    ]}
    res = fs.score_shortlist(payload, query="保温杯", limit=5, target_batch=300)
    assert res["ok"] and res["count"] == 2 and len(res["shortlist"]) == 2
    top, second = res["shortlist"]
    assert top["overall"] > second["overall"] and top["rank"] == 1, res["shortlist"]
    assert len(top["dimensions"]) == 7 and {d["key"] for d in top["dimensions"]} == {
        "price", "moq", "custom", "sample", "delivery", "crossborder", "quality"}
    assert second["needs_confirmation"] >= 3
    tips = fs.improvement_suggestions(["容易漏水", "底部打滑"], offers=fs.extract_offers(payload))
    assert any("密封" in x or "防漏" in x for x in tips) and any("防滑" in x for x in tips)

    shop = {"data": {"items": [
        {"title": "Stainless Steel Tumbler", "price": "RM 39.90", "sales": 120, "shop_name": "MY Shop",
         "url": "https://shopee.com.my/p/1"},
        {"title": "Insulated Cup", "price": "RM 25.00", "sales": 80, "shop_name": "Other"},
    ]}}
    cmp = sc.compare(shop, keyword="tumbler", shopee_site="MY", target_price_usd=25)
    assert cmp["ok"] and cmp["count"] == 2 and cmp["median_price_usd"] > 0
    assert cmp["items"][0]["currency"] == "MYR" and cmp["price_gap_pct"] is not None
    assert "Shopee 同款比价" in "\n".join(sc.to_markdown(cmp))

    from app.core import connectors as conn
    sorftime = conn._BY_ID["sorftime"]
    args = conn._adapt_args(sorftime, "supply.shopee_search", {"keyword": "lamp", "site": "MY"})
    assert args == {"name": "lamp", "site": "MY"}, args
    assert "supply.shopee_search" in conn.CAPABILITY_ROUTES and conn.CAPABILITY_ROUTES["supply.shopee_search"] == ["sorftime"]

    from unittest.mock import patch
    from fastapi.testclient import TestClient
    from main import app
    from app.core.connectors import CapabilityResult
    client = TestClient(app)
    def fake_call(cap, args, **kwargs):
        if cap == "supply.1688_search":
            return CapabilityResult(cap, True, connector="1688_scraper", tool="search_offers", data=payload)
        if cap == "supply.shopee_search":
            return CapabilityResult(cap, True, connector="sorftime", tool="shopee_product_search_from_name", data=shop)
        return CapabilityResult(cap, False, error="offline")
    with patch.object(conn.connector_registry, "call", side_effect=fake_call), \
         patch.object(conn.connector_registry, "available_capabilities",
                      return_value={"supply.shopee_search": ["sorftime"], "supply.1688_offer": []}):
        r = client.post("/api/v1/supply/factory-score", json={"keyword": "保温杯", "enrich_top": False})
        assert r.status_code == 200 and r.json()["ok"] and len(r.json()["shortlist"]) == 2, r.text
        r2 = client.post("/api/v1/supply/shopee-compare", json={"keyword": "tumbler", "shopee_site": "MY"})
        assert r2.status_code == 200 and r2.json()["ok"] and r2.json()["count"] == 2, r2.text


@check("v4 第二期报告整合：结论先行 1-2-3-4-5、精细成本、工厂评分与合规双清单（Shopee 不进入报告）")
def _v4_report_sections():
    from types import SimpleNamespace
    from app.core import cost_engine, factory_score as fs, compliance_checklist as cc, shopee_compare as sc
    from app.service.selection_engine import SelectionEngine
    supply_payload = {"offers": [
        {"offer_id": "1234567890", "title": "不锈钢保温杯 定制 跨境", "price_hint": "¥12", "card_text": "支持定制 48小时发货 实力商家", "moq": 50},
        {"offer_id": "1234567891", "title": "塑料杯", "price_hint": "¥18", "card_text": "", "moq": 500},
    ]}
    cost_model = cost_engine.calculate({"site": "UK", "sale_price_local": 24, "purchase_cost_cny": 40,
                                        "freight_local": 2, "fba_fee_local": 3.6})
    sm = cost_model["summary"]
    fact_score = fs.score_shortlist(supply_payload, query="保温杯")
    comp = cc.evaluate("UK", "儿童保温杯 带锂电池", keyword="kids bottle")
    shop = sc.compare({"items": [{"title": "Tumbler", "price": "RM 39.9"}]}, keyword="tumbler", shopee_site="MY")
    facts = {
        "keyword": "kids water bottle", "keyword_zh": "儿童保温杯",
        "search_volume_weekly": 1200, "search_volume_trend_pct": 8.5, "top3_click_share": 0.42,
        "avg_price_usd": 24.0, "visible_asin_count": 180, "median_reviews": 260,
        "young_listing_share": 0.18, "review_band_difficulty_pct": 35, "unsaturation_ratio": 0.22,
        "gross_margin_pct": sm["pre_ad_margin_pct"], "net_margin_after_ad_pct": sm["net_margin_after_ad_pct"],
        "breakeven_acos_pct": sm["breakeven_acos_pct"], "breakeven_cpc_local": sm["breakeven_cpc_local"],
        "target_cpc_local": sm["target_cpc_local"], "currency": "GBP", "sale_price_local": 24,
        "vat_rate_pct": 20.0, "economics_estimated": cost_model["estimated_items"],
        "supply_offers": 2, "supply_price_cny_median": 15, "supply_moq_min": 50,
        "supply_samples": ["不锈钢保温杯 定制", "塑料杯"], "cost_model": cost_model,
        "factory_score": fact_score, "compliance_checklist": comp, "ip_findings_count": 0,
        "evidence_refs": {}, "top_competitors_sample": [],
        "voc_lead": {"ok": True, "mentions": 20, "subreddits": ["BuyItForLife"], "pain_rate": 0.2},
        "voc_lead_detail": {"annotation": {"pain_points": [{"name": "容易漏水", "pct": 40, "detail": ""}]}},
        "voc_samples": ["leaks after a week"], "voc_samples_zh": ["一周后就漏"],
    }
    class Ledger:
        items = []
        def summary_line(self): return "证据 3 条"
    run = SimpleNamespace(
        task=SimpleNamespace(task_id="SEL-TEST", title="儿童保温杯", target_market="UK", method_pack_id=None, llm_provider=None, llm_model=None),
        pack={"name": "测试方法论"}, notes=[], run_dir=Path("/tmp/nonexistent"),
        sources={"supply": {"payload": supply_payload}, "shopee": {"result": shop}, "target_market": "UK"},
        ledger=Ledger(), params={}, steps=[],
    )
    verdict = {
        "verdict": "有条件做", "points": 66, "reason": "利润达标但需补齐合规核验",
        "data_coverage": 0.8, "confidence_level": "中", "confidence": 0.6, "hard_blockers": [],
        "axes": {"market_capacity": {"score": 4, "basis": "x"}}, "gate": {},
    }
    md = SelectionEngine()._report(run, facts, [], verdict, [], ["assumption"], [{"label": "需求", "error": "未获取"}], "narrative", "ok")
    for needle in ("## 结论先行", "1. **市场需求**", "2. **竞争与进入窗口**", "3. **利润与保本 CPC**",
                   "4. **供应链与微改良**", "5. **合规与报关**", "## 精细成本与保本 CPC 压测",
                   "## 推新与广告策略骨架", "冷启动期", "## 工厂配合度七维评分", "## 合规与报关双清单", "VAT"):
        assert needle in md, needle
    assert "## Shopee 同款比价" not in md
    assert "20.0%" in md or "20%" in md


@check("v4 第三期推新骨架：按保本 CPC 生成三阶段策略、护栏、止损线与投喂打法引用")
def _v4_launch_strategy():
    from app.core import cost_engine, launch_strategy as ls
    cm = cost_engine.calculate({"site": "US", "sale_price_local": 30, "purchase_cost_cny": 40,
                                "freight_local": 3, "fba_fee_local": 5, "tacos_pct": 10, "cvr_pct": 10})
    facts = {"cost_model": cm, **cm["summary"], "breakeven_cpc_local": cm["summary"]["breakeven_cpc_local"],
             "target_cpc_local": cm["summary"]["target_cpc_local"],
             "breakeven_acos_pct": cm["summary"]["breakeven_acos_pct"],
             "net_margin_after_ad_pct": cm["summary"]["net_margin_after_ad_pct"],
             "gross_margin_pct": cm["summary"]["pre_ad_margin_pct"],
             "median_reviews": 420, "young_listing_share": 0.2, "review_band_difficulty_pct": 65,
             "natural_share": 0.25, "currency": "USD", "sale_price_local": 30}
    st = ls.build_strategy(facts, {"verdict": "有条件做", "reason": "测试"}, cm,
                           playbooks=[{"title": "投喂打法A", "source": "测试", "notes": ["CPC 先按目标 CPC 的 80% 出价", "7 天无单先换主图"]}])
    assert st["ok"] and len(st["stages"]) == 3
    g = st["guardrails"]
    assert g["breakeven_cpc_local"] > 0 and g["bid_ceiling_local"] <= round(g["breakeven_cpc_local"] * 0.8, 2)
    assert abs(g["acos_target_pct"] - round(g["breakeven_acos_pct"] * 0.6, 1)) < 0.01
    assert st["playbooks_used"] and st["playbooks_used"][0]["title"] == "投喂打法A"
    assert any("评论" in x for x in st["listing_actions"])
    md = "\n".join(ls.to_markdown(st))
    for needle in ("## 推新与广告策略骨架", "冷启动期", "放量期", "稳定期", "保本 CPC", "投喂打法A", "止损线"):
        assert needle in md, needle
    empty = ls.build_strategy({}, {})
    assert empty["warnings"] and empty["guardrails"]["bid_ceiling_local"] is None
    assert "推新与广告策略骨架" in "\n".join(ls.to_markdown(empty))


@check("v4 第三期自进化中心：投喂→蒸馏知识卡、方法论包草稿/安装、推新打法沉淀与删除清理")
def _v4_evolution_center():
    import asyncio
    from unittest.mock import AsyncMock, Mock, patch
    from app.service import evolution_service as evo_mod
    from app.service.evolution_service import EvolutionService
    from app.service.knowledge_service import knowledge_service

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        old_dir = knowledge_service.user_cards_dir
        knowledge_service.user_cards_dir = root / "cards"
        old_cards = dict(knowledge_service._cards_cache)
        try:
            svc = EvolutionService()
            with patch.object(evo_mod, "FEEDS_PATH", root / "feeds.json"), \
                 patch.object(evo_mod, "PLAYBOOKS_PATH", root / "ad_playbooks.json"):
                # 1) 选品方法论：落知识卡 + 模拟模型编译并安装方法包
                feed = svc.add_feed("selection_method", "测试投喂选品法", "某博主",
                                    "- 评论超过 500 条视为红海，优先找 100 条以下的品\n- 毛利率低于 35% 不做\n- 优先轻小件、非玻璃")
                fake_draft = {"id": "evo-test-pack", "name": "测试投喂选品法", "description": "测试",
                              "weights": {"competition": 0.4, "margin_barrier": 0.3},
                              "thresholds": {}, "rules": {"disabled": []}, "defaults": {},
                              "lens": "先看评论区间，再看毛利。", "notes": ""}
                with patch.object(evo_mod.llm_gateway, "complete",
                                  AsyncMock(side_effect=RuntimeError("offline"))), \
                     patch.object(evo_mod.mps, "generate_from_text",
                                  AsyncMock(return_value={"draft": fake_draft, "yaml": "id: evo-test-pack", "warnings": []})), \
                     patch.object(evo_mod.mps, "install_draft",
                                  Mock(return_value={"id": "evo-test-pack", "name": "测试投喂选品法"})) as inst:
                    done = asyncio.run(svc.distill_feed(feed["id"], install_pack=True))
                assert done["status"] in ("done", "partial")
                assert done["artifacts"]["cards"] and done["artifacts"]["method_pack_id"] == "evo-test-pack"
                assert inst.call_count == 1
                cid = done["artifacts"]["cards"][0]
                card = knowledge_service.get_card_detail(cid)
                assert card and card.authority == "C" and "评论超过 500" in (card.conclusion + card.mechanism)
                assert (root / "cards" / f"{cid}.md").is_file()
                assert any("模型" in w or "模型不可用" in w for w in done["warnings"])

                # 2) 推新广告打法：模型蒸馏出 ad_notes，沉淀到 ad_playbooks.json
                feed2 = svc.add_feed("ads_launch", "测试推新 CPC 打法", "某广告课",
                                     "打新先开长尾精准词，CPC 从目标 CPC 的 80% 开始，7 天无单先换主图，再考虑降价或换词。")
                llm_json = ('{"card_title":"冷启动 CPC 控价法","conclusion":"先用长尾精准词控 CPC。",'
                            '"mechanism":"新品无转化时应先验证词与主图。","operation":"7 天无单先换主图。",'
                            '"tags":["CPC"],"ad_notes":["CPC 先按目标 CPC 的 80% 出价","7 天无单先换主图"]}')
                with patch.object(evo_mod.llm_gateway, "complete", AsyncMock(return_value=llm_json)):
                    done2 = asyncio.run(svc.distill_feed(feed2["id"], install_pack=False))
                assert done2["status"] == "done" and done2["artifacts"].get("playbook_id")
                pbs = svc.list_playbooks()
                assert len(pbs) == 1 and pbs[0]["notes"] == ["CPC 先按目标 CPC 的 80% 出价", "7 天无单先换主图"]
                assert svc.stats()["cards"] == 2 and svc.stats()["playbooks"] == 1

                # 3) 删除投喂：同时清理生成的知识卡与打法
                cid2 = done2["artifacts"]["cards"][0]
                assert svc.delete_feed(feed2["id"]) is True
                assert knowledge_service.get_card_detail(cid2) is None
                assert svc.list_playbooks() == []
                # 清理第一张卡并恢复缓存
                assert knowledge_service.delete_user_card(cid) is True
        finally:
            knowledge_service.user_cards_dir = old_dir
            knowledge_service._cards_cache = old_cards


@check("v4 第三期采集插件插拔台：校验 https/公网、增改停启删、试跑与雷达目录联动")
def _v4_radar_skill_console():
    import asyncio
    from unittest.mock import AsyncMock, patch
    from fastapi.testclient import TestClient
    from main import app
    from app.core import radar_collectors as rc
    from app.service import radar_skill_service as ss

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        with patch.object(rc, "USER_SKILLS_DIR", root / "user_skills"), \
             patch.object(rc, "SKILL_STATE_PATH", root / "state.json"):
            # 危险地址/非 https 一律拒绝
            for bad in ("http://example.com/feed.xml", "https://127.0.0.1/x", "https://localhost/x",
                        "https://192.168.1.10/x", "https://foo.local/x", "file:///etc/passwd"):
                try:
                    ss.save_skill({"id": "bad-skill", "name": "bad", "url": bad})
                    raise AssertionError(f"未拦截危险地址: {bad}")
                except ValueError:
                    pass

            created = ss.save_skill({"id": "test-feed", "name": "测试采集源", "description": "测试",
                                     "mode": "rss", "url": "https://example.com/feed.xml", "sites": ["US", "JP"]})
            assert created["source"] == "user" and created["enabled"] is True and created["editable"] is True
            assert (root / "user_skills" / "test-feed.yaml").is_file()
            assert any(x["id"] == "test-feed" for x in rc.load_radar_skills())
            assert any(x["id"] == "test-feed" for x in rc.load_radar_skills(include_disabled=True))

            off = ss.toggle_skill("test-feed", False)
            assert off["enabled"] is False and not any(x["id"] == "test-feed" for x in rc.load_radar_skills())
            assert any(x["id"] == "test-feed" for x in rc.load_radar_skills(include_disabled=True))
            assert ss.toggle_skill("test-feed", True)["enabled"] is True

            try:
                ss.save_skill({"id": "test-feed", "name": "重复", "url": "https://example.com/new.xml"})
                raise AssertionError("同名应拒绝覆盖")
            except ValueError:
                pass
            updated = ss.save_skill({"id": "test-feed", "name": "测试采集源2", "url": "https://example.com/new.xml"}, overwrite=True)
            assert updated["name"] == "测试采集源2" and "new.xml" in updated["url"]

            # 内置插件不可覆盖/删除，但可停用
            builtin = ss.list_skills()[0]
            assert builtin["source"] == "builtin"
            try:
                ss.delete_skill(builtin["id"])
                raise AssertionError("内置插件不应可删除")
            except ValueError:
                pass
            assert ss.toggle_skill(builtin["id"], False)["enabled"] is False
            assert ss.toggle_skill(builtin["id"], True)["enabled"] is True

            # 试跑：用 mock 替代真实网络
            with patch.object(rc, "execute_yaml_skill", AsyncMock(return_value=[{
                "title_zh": "硅胶防溅垫", "keyword_market": "silicone splash guard",
                "keyword_zh": "硅胶防溅垫", "source_url": "https://example.com/1"}])):
                res = asyncio.run(ss.test_skill("test-feed", "US"))
            assert res["ok"] and res["count"] == 1 and res["items"][0]["keyword_market"] == "silicone splash guard"

            # HTTP 接口链路
            client = TestClient(app)
            r_list = client.get("/api/v1/radar/skills")
            assert r_list.status_code == 200 and any(x["id"] == "test-feed" for x in r_list.json()["skills"])
            r_bad = client.post("/api/v1/radar/skills", json={"id": "bad2", "name": "bad", "url": "http://x.com/rss"})
            assert r_bad.status_code == 400
            r_del = client.delete("/api/v1/radar/skills/test-feed")
            assert r_del.status_code == 200 and not any(x["id"] == "test-feed" for x in ss.list_skills())
            assert client.get("/api/v1/evolution/feeds").status_code == 200


@check("v4.2 MCP 知情同意：默认不自动读取外部配置；首次弹窗可导入所选或跳过")
def _v4_mcp_consent():
    import json
    from unittest.mock import patch
    from fastapi.testclient import TestClient
    from main import app
    from app.core import mcp_import, mcp_client
    from app.api.v1 import mcp as mcp_api
    from app.core.settings_store import settings_store

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        codex = root / "config.toml"
        codex.write_text('[mcp_servers.sif-test]\nurl = "https://mcp.example/mcp"\n', encoding="utf-8")
        zcode = root / "zcode.json"
        zcode.write_text(json.dumps({"mcp": {"servers": {
            "sorftime-demo": {"url": "https://sorftime.example/mcp"},
            "sif-test-dup": {"url": "https://mcp.example/mcp"},
        }}}), encoding="utf-8")
        # 内存 settings_store，避免改动真实 config/local/settings.json
        mem = {"llm": {"providers": {}}, "connectors": {"custom": []}, "onboarding": {"mcp_consent": ""}}

        def fake_get(*path, default=None):
            node = mem
            for k in path:
                if not isinstance(node, dict) or k not in node:
                    return default
                node = node[k]
            import copy
            return copy.deepcopy(node)

        def fake_set(*path_and_value):
            *path, value = path_and_value
            node = mem
            for k in path[:-1]:
                node = node.setdefault(k, {})
            node[path[-1]] = value

        with (patch.object(mcp_import, "_locations", return_value=[
                  ("Codex", codex, "mcp_servers"), ("ZCode", zcode, "mcp.servers")]),
              patch.object(settings_store, "get", side_effect=fake_get),
              patch.object(settings_store, "set", side_effect=fake_set),
              patch.object(mcp_client, "CLAUDE_CONFIG_PATH", root / "no-claude.json"),
              patch.object(mcp_client, "ZCODE_CONFIG_PATH", root / "no-zcode.json")):
            # 1) 不读外部 Agent 配置：只有用户导入进 connectors.custom 才会进注册表
            assert mcp_client.discover_mcp_servers() == {}
            client = TestClient(app)
            r = client.get("/api/v1/mcp/onboarding")
            assert r.status_code == 200
            d = r.json()
            assert d["decided"] is False and d["ready_count"] == 2, d
            ids = {x["id"] for x in d["items"] if x["status"] == "ready"}
            assert ids == {"sif-test", "sorftime-demo"}, ids  # 重复的 sif-test-dup 被折叠
            # 2) 选“先不配置”：不导入任何外部密钥
            r_skip = client.post("/api/v1/mcp/onboarding", json={"action": "skip"})
            assert r_skip.status_code == 200 and r_skip.json()["added"] == []
            assert mem["onboarding"]["mcp_consent"] == "skipped" and mem["connectors"]["custom"] == []
            # 3) 重新决策：明确导入所选 → 复制到本地 custom，并标记已决策
            mem["onboarding"]["mcp_consent"] = ""
            token = next(x["token"] for x in d["items"] if x["id"] == "sif-test" and x["status"] == "ready")
            r_imp = client.post("/api/v1/mcp/onboarding", json={"action": "import", "tokens": [token]})
            assert r_imp.status_code == 200 and r_imp.json()["added"] == ["sif-test"], r_imp.text
            assert mem["onboarding"]["mcp_consent"] == "imported"
            custom = mem["connectors"]["custom"]
            assert len(custom) == 1 and custom[0]["id"] == "sif-test" and custom[0]["imported_from"] == "Codex"
            assert client.get("/api/v1/mcp/onboarding").json()["decided"] is True


@check("v4.2 内置 1688 本地 MCP：随包源码/安装器登记/发布包清单与模型兼容配置")
def _v4_bundled_1688():
    import importlib.util
    import json as _json
    from unittest.mock import AsyncMock, patch
    root = Path(__file__).resolve().parents[1]
    for rel in ("1688_mcp/server.py", "1688_mcp/install.py", "1688_mcp/requirements.txt",
                "1688_mcp/smoke_test.py"):
        assert (root / rel).is_file(), rel
    wrappers = [name for name in ("安装1688本地MCP.bat", "安装1688本地MCP.command")
                if (root / name).is_file()]
    assert wrappers, "缺少 1688 本地 MCP 安装入口（.bat / .command）"
    for name in wrappers:
        wtext = (root / name).read_text(encoding="utf-8")
        assert "--register" not in wtext, f"{name} 不应传递已废弃的 --register 参数"
    server = (root / "1688_mcp/server.py").read_text(encoding="utf-8")
    for needle in ("def search_offers", "def get_offer", "def login_1688", "cached_ok", "_acquire_launch_lock"):
        assert needle in server, needle
    reqs = (root / "1688_mcp/requirements.txt").read_text(encoding="utf-8")
    assert "mcp" in reqs and "playwright" in reqs

    spec = importlib.util.spec_from_file_location("aixp_1688_install", root / "1688_mcp/install.py")
    ins = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ins)
    with tempfile.TemporaryDirectory() as tmp:
        t = Path(tmp)
        (t / "config/local").mkdir(parents=True)
        (t / "config/local/settings.json").write_text(_json.dumps({
            "llm": {"providers": {"deepseek": {"api_key": "keep"}}},
            "connectors": {"custom": [{"id": "sif", "name": "SIF", "transport": "http", "url": "https://mcp.example/mcp"}]},
        }), encoding="utf-8")
        ins.copy_source(t, log=lambda *_: None)
        assert (t / "data_storage/1688_mcp/server.py").is_file()
        assert (t / "data_storage/1688_mcp/smoke_test.py").is_file()
        entry = ins.register_connector(t)
        assert entry["id"] == "1688_scraper" and entry["connector"] == "1688_scraper"
        assert entry["command"].endswith(("python", "python.exe")) and entry["args"][0].endswith("server.py")
        ins.register_connector(t)  # 幂等：不重复登记，且保留其他配置
        saved = _json.loads((t / "config/local/settings.json").read_text(encoding="utf-8"))
        customs = saved["connectors"]["custom"]
        assert [c["id"] for c in customs].count("1688_scraper") == 1 and any(c["id"] == "sif" for c in customs)
        assert saved["llm"]["providers"]["deepseek"]["api_key"] == "keep"
        st = ins.status(t)
        assert st["source_present"] and st["registered"] and st["runtime_dir"].endswith("1688_mcp")

    # 买家安装包里不带 tools/，发行方源码树才做发布包清单核对。
    pkg_tool = root / "tools/package_release.py"
    if pkg_tool.is_file():
        spec2 = importlib.util.spec_from_file_location("pkg_rel_v42", pkg_tool)
        pkg = importlib.util.module_from_spec(spec2)
        spec2.loader.exec_module(pkg)
        mac = {p.as_posix() for p in pkg.collect("mac")}
        win = {p.as_posix() for p in pkg.collect("windows")}
        assert {"1688_mcp/server.py", "1688_mcp/install.py", "安装1688本地MCP.command"} <= mac, sorted(mac)[:30]
        assert {"1688_mcp/server.py", "1688_mcp/install.py", "安装1688本地MCP.bat"} <= win, sorted(win)[:30]

    # OpenAI 兼容：可保存手动模型 ID；测试未指定模型时按可用列表选第一个，而非固定 gpt-4o
    from app.core.llm_gateway import LLMGateway
    gw = LLMGateway()
    saved_calls = []
    with patch("app.core.llm_gateway.settings_store.get", return_value={}), \
         patch("app.core.llm_gateway.settings_store.set", side_effect=lambda *a: saved_calls.append(a)):
        gw.update_provider("openai", api_key="k", base_url="https://api.moonshot.cn/v1", models=["kimi-k2"])
    assert saved_calls and saved_calls[0][-1]["models"] == ["kimi-k2"]
    with patch.object(gw, "provider_config", return_value={
            "name": "OpenAI 兼容服务", "base_url": "https://api.moonshot.cn/v1", "api_key": "k",
            "needs_key": True, "models": ["gpt-4o", "gpt-4o-mini"]}), \
         patch.object(gw, "list_models", AsyncMock(return_value=[{"id": "kimi-k2"}])), \
         patch.object(gw, "chat", AsyncMock(return_value={"model": "kimi-k2"})) as chat:
        import asyncio as _asyncio
        res = _asyncio.run(gw.test_connection("openai"))
        assert res["status"] == "success" and res["model"] == "kimi-k2", res
        assert chat.await_args.kwargs["model"] == "kimi-k2"


@check("v4.2 启动器端口占用保护：8006 被 Orca 等外部进程占用时拒绝复用")
def _v4_launcher_port_guard():
    import io
    import contextlib
    from unittest.mock import patch
    import desktop_launcher as dl
    buf = io.StringIO()
    with (patch.object(dl, "MANAGER", None),
          patch.object(dl, "is_port_in_use", return_value=True),
          patch.object(dl, "is_healthy", return_value=True),
          patch.object(dl, "_is_our_running_backend", return_value=False),
          patch.object(dl, "_instance_info", return_value=None),
          patch.object(dl, "_listening_pids", return_value=[53412]),
          patch.object(dl, "_process_desc", return_value="pid 53412 Orca.exe (C:\\Orca\\Orca.exe)"),
          patch.object(dl, "ensure_env", side_effect=AssertionError("不应继续启动环境"))):
        with contextlib.redirect_stdout(buf):
            ok = dl.start()
    out = buf.getvalue()
    assert ok is False and "Orca.exe" in out and "拒绝复用" in out, out
    # 本安装目录后端已在跑时才复用
    buf2 = io.StringIO()
    with (patch.object(dl, "MANAGER", None),
          patch.object(dl, "is_port_in_use", return_value=True),
          patch.object(dl, "_is_our_running_backend", return_value=True),
          patch.object(dl, "read_pid", return_value=None),
          patch.object(dl, "_adopt_pid", return_value=12345) as adopt):
        with contextlib.redirect_stdout(buf2):
            ok2 = dl.start()
    assert ok2 is True and adopt.call_count == 1 and "直接复用" in buf2.getvalue(), buf2.getvalue()

    # 另一安装目录的 AI 选品智库在跑时：给出明确目录提示，不误报为外部程序
    buf3 = io.StringIO()
    with (patch.object(dl, "MANAGER", None),
          patch.object(dl, "is_port_in_use", return_value=True),
          patch.object(dl, "_is_our_running_backend", return_value=False),
          patch.object(dl, "_instance_info", return_value={"app": "aixp", "version": "4.3.4", "root_dir": "D:\\旧版\\AI选品智库"})):
        with contextlib.redirect_stdout(buf3):
            ok3 = dl.start()
    out3 = buf3.getvalue()
    assert ok3 is False and "另一个目录的 AI 选品智库" in out3 and "旧版" in out3, out3

    # Windows 下 netstat 偶发为空时，只要 /instance 目录匹配仍视为自家后端
    with (patch.object(dl.os, "name", "nt"),
          patch.object(dl, "is_port_in_use", return_value=True),
          patch.object(dl, "is_healthy", return_value=True),
          patch.object(dl, "_instance_matches", return_value=True),
          patch.object(dl, "_listening_pids", return_value=[])):
        assert dl._is_our_running_backend() is True

    # 桌面端浏览器生命周期：默认禁用；AIXP_AUTO_EXIT=1 且最后一个标签页 bye 才启动退出宽限期
    import asyncio as _asyncio
    import os as _os
    from app.core import lifecycle as _lc
    with patch.dict(_os.environ, {"AIXP_AUTO_EXIT": "0"}):
        bl0 = _lc.BrowserLifecycle(grace_seconds=5)
        bl0.heartbeat("t1")
        r0 = bl0.bye("t1")
        assert r0["scheduled"] is False and r0["auto_exit"] is False

    async def _test_lc():
        with patch.dict(_os.environ, {"AIXP_AUTO_EXIT": "1"}):
            bl = _lc.BrowserLifecycle(grace_seconds=60)
            bl.heartbeat("t1")
            bl.heartbeat("t2")
            assert bl.bye("t1")["scheduled"] is False
            assert bl.bye("t2")["scheduled"] is True
            assert bl._timer_task is not None and not bl._timer_task.done()
            # 模拟 F5 刷新重连：立即取消倒计时
            bl.heartbeat("t2")
            assert bl._timer_task is None or bl._timer_task.cancelled()
    _asyncio.run(_test_lc())


@check("P0 进化 M1：统一状态枚举、参数化线索、VOC 定档修复与观察态不改判主结论")
def _p0_m1_foundation_and_voc_fix():
    import json
    from unittest.mock import patch
    from app.core import evidence_state as ev
    from app.service.selection_engine import SelectionEngine

    # 1) window_falsified 缺 falsified_hypothesis 时自动退回 pending_verification
    rec = ev.build_state_record(ev.WINDOW_FALSIFIED, reason="测试无假设证伪")
    assert rec["state"] == ev.PENDING_VERIFICATION and "falsified_hypothesis" in rec["missing_fields"], rec
    sup = ev.build_state_record(ev.EVIDENCE_SUPPORTED, reason="证据齐全")
    assert sup["can_enter_next_gate"] is True and sup["execution_approved"] is False, sup

    # 2) 参数化线索携带完整口径元数据且 editable=True
    hints = ev.default_parameterized_hints(site="US", category="pet")
    for k in ("monthly_sales_prune_max", "new_180d_listing_share_min", "new_90d_listing_share_min", "amazon_retail_share_max"):
        h = hints[k]
        assert h["editable"] is True and h["denominator_name"] and h["source_ref"] and h["sampled_at"], h

    # 3) XP-37 宽词 vs 精确词双取证拦截
    dual = ev.check_broad_vs_exact_demand(
        broad_term="fridge organizer", broad_volume=160278, broad_trend_pct=8.0,
        exact_term="slim soda can dispenser", exact_volume=2688, exact_trend_pct=-42.0,
    )
    assert dual["state"] == ev.EVIDENCE_CONFLICT and dual["broad_proxy_blocked"] is True, dual

    # 4) VOC _verdict_brief 保留 decision_mode="voc"，不覆盖为 gates
    brief = SelectionEngine._verdict_brief({
        "verdict": "做", "tier": "gates", "points": 78, "reason": "ok",
        "confidence": 80, "confidence_level": "高", "data_coverage": 0.9,
        "hard_blockers": [], "axes": {}, "decision_mode": "voc",
        "gate": {"mode": "voc", "method": "社媒 VOC 前导选品（三重验证）", "conclusion": "做", "reason": "三门全过", "gates": []},
    })
    assert brief["decision_mode"] == "voc" and brief["gate"]["mode"] == "voc", brief

    # 5) rescore() 与 finalize_decision() 正确处理 mode="voc" 且兼容无 shadow_observations 的旧 verdict.json
    with tempfile.TemporaryDirectory() as tmp:
        d = Path(tmp) / "SEL-VOC-1"
        d.mkdir()
        (d / "facts.json").write_text(json.dumps({
            "facts": {
                "voc_lead": {"ok": True, "mentions": 120, "trend_pct": 12.0, "pain_rate": 0.30, "top_pain_pct": 30.0, "top_pain_name": "挑食"},
                "search_volume_weekly": 5000, "search_volume_trend_pct": 20.0, "top3_click_share": 0.25,
                "median_reviews": 100, "young_listing_share": 0.35, "avg_price_usd": 25.0,
                "natural_share": 0.45, "supply_offers": 10, "supply_moq_min": 50,
                "sale_price_usd": 25.0, "purchase_cost_usd": 4.0, "freight_usd": 1.5,
                "fba_fee_usd": 4.5, "referral_fee_usd": 3.75, "gross_margin_pct": 45.0,
                "ip_findings_count": 0,
            },
            "evidence_ratio": 0.9,
        }), encoding="utf-8")
        # 模拟旧版 verdict.json（不含 shadow_observations 键）
        (d / "verdict.json").write_text(json.dumps({"verdict": {"verdict": "暂缓"}, "rules": []}), encoding="utf-8")
        from app.model.domain import SelectionTask, WorkflowType, TaskStatus
        task = SelectionTask(
            task_id="SEL-VOC-1", workflow_type=WorkflowType.BLUE_OCEAN_VOC, title="dog topper",
            target_market="US", status=TaskStatus.COMPLETED, progress=100,
            created_at="2026-12-25T00:00:00", updated_at="2026-12-25T00:00:00",
            run_dir=str(d), method_pack_id="voc-reddit-lead", parameters={},
        )
        eng = SelectionEngine()
        with patch("app.service.selection_engine.task_repository.get_task", return_value=task), \
             patch("app.service.selection_engine.task_repository.save_task"):
            rescored = eng.rescore("SEL-VOC-1", "voc-reddit-lead")
            assert rescored["decision_mode"] == "voc" and rescored["verdict"] == "暂缓" and "历史记录" in rescored["reason"], rescored
            fin = eng.finalize_decision("SEL-VOC-1", {"ip_reviewed": True})
            assert fin["verdict"]["decision_mode"] == "voc" and fin["verdict"]["verdict"] == "暂缓" and "历史记录" in fin["verdict"]["reason"], fin
            saved_v = json.loads((d / "verdict.json").read_text(encoding="utf-8"))
            assert isinstance(saved_v.get("shadow_observations"), list), saved_v

            # 补齐合成精算后，同一套 VOC 证据仍应通过，防止一律暂缓。
            from app.service.selection_engine import _Run
            from app.core import rules as profit_rules
            saved = json.loads((d / "facts.json").read_text())
            sim = _Run(task)
            sim.params.update(sale_price_usd=25, purchase_price_cny=28, cny_usd_rate=7,
                              freight_usd=1.5, fba_fee_usd=4.5)
            saved["facts"].update(eng._economics(sim, {}, profit_rules.thresholds())["facts"])
            (d / "facts.json").write_text(json.dumps(saved))
            assert eng.rescore("SEL-VOC-1", "voc-reddit-lead")["verdict"] == "做"
            assert eng.finalize_decision("SEL-VOC-1", {"ip_reviewed": True})["verdict"]["verdict"] == "做"


@check("P0 进化 M2：新品双份额、热点证伪、人工零额度重算、旧雷达快照兼容与试用次数隔离")
def _p0_m2_hotspot_verify_and_compat():
    import json
    from unittest.mock import patch
    from fastapi.testclient import TestClient
    from main import app
    from app.core import facts as F, hotspot_verify as hv, license as lic
    from app.service import hotspot_verify_service as hvs_mod, radar_service as rs_mod

    # 1) facts.peer_metrics 零额外调用算出 90/180 天双份额 + 自营占比 + 缺上架天数告警
    rows = [
        {"asin": "A1", "price": 25.0, "reviews": 15, "monthly_orders": 20, "listed_age_days": 60, "brand": "NewB1"},
        {"asin": "A2", "price": 25.0, "reviews": 20, "monthly_orders": 30, "listed_age_days": 120, "brand": "NewB2"},
        {"asin": "A3", "price": 30.0, "reviews": 800, "monthly_orders": 500, "listed_age_days": 600, "brand": "Amazon Basics"},
        {"asin": "A4", "price": 28.0, "reviews": 400, "monthly_orders": 450, "listed_age_days": 500, "brand": "OldB"},
    ]
    pm = F.peer_metrics(rows)
    assert pm["new_release_has_age_data"] is True and pm["new_180d_listing_share"] == 0.5 and pm["new_180d_sales_share"] == 0.05, pm
    assert pm["amazon_retail_share"] == 0.5 and pm["amazon_retail_top_revenue_usd"] == 15000.0, pm
    pm_no_age = F.peer_metrics([{"asin": "X1", "monthly_orders": 100, "listed_age_days": None}])
    assert pm_no_age["new_release_age_missing"] is True, pm_no_age

    # 2) 纯传播热度（无购买意图）仅停留在 lead
    media_only = hv.evaluate_hotspot({
        "site": "US", "platform": "tiktok_shop", "title_zh": "网红解压灯",
        "keyword_broad": "desk lamp", "keyword_exact": "aesthetic cloud lamp",
        "offsite": {"posts": [{"post_id": "v1", "creator_id": "c1", "likes": 50000, "views": 1000000, "buyer_intent_comments": 0, "text": "viral unboxing fyp"}]},
        "onsite": {"broad_volume_weekly": 10000, "exact_volume_weekly": 1200, "exact_trend_pct": 10.0, "top3_click_share": 0.30,
                   "curve": {"region": "US", "years_covered": 2, "amazon_direction": "up", "raw_curve_rerun": True}},
    })
    assert media_only["state"] == "lead" and media_only["can_enter_next_gate"] is False, media_only

    # 3) API 端到端：verify + manual-evidence 零额度重算 + 旧快照左连接 + 试用不扣 30 次 + 到期可读
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        old_snap = {
            "snapshot_id": "RAD-OLD", "site": "US", "fetched_at": "2026-12-01T08:00:00",
            "cost_tier": {"tier": "light", "label": "轻量极速", "estimated_seconds": "3-6s"},
            "channel_statuses": [], "aba_keywords": [], "mcp_items": [],
            "product_signals": [{
                "id": "sig_legacy_01", "site": "US", "track": "free_skill",
                "platform_id": "tiktok_shop", "platform_label": "TikTok",
                "title_zh": "旧快照商品", "keyword_market": "old item", "keyword_en": "old item", "keyword_zh": "旧品",
                "summary": "viral video", "metrics": {}, "source_url": "", "published_at": "2026-12-01",
                "recommended_pack_id": "starsky-s1-quick",
            }],
        }
        (root / "radar" / "US").mkdir(parents=True)
        (root / "radar" / "US" / "latest.json").write_text(json.dumps(old_snap), encoding="utf-8")

        client = TestClient(app)
        with patch.object(rs_mod, "RADAR_DIR", root / "radar"), \
             patch.object(hvs_mod, "VERIFY_DIR", root / "verifications"), \
             patch.object(hvs_mod, "INDEX_PATH", root / "verifications" / "index.json"), \
             patch.object(lic, "require_active") as req_act, \
             patch.object(lic, "consume_run") as cons_run:
            r1 = client.post("/api/v1/radar/verify", json={
                "site": "US", "signal_id": "sig_legacy_01", "platform": "tiktok_shop",
                "title_zh": "旧快照商品", "keyword_broad": "organizer", "keyword_exact": "old item organizer",
                "use_mcp": False,
                "onsite": {"broad_volume_weekly": 5000, "exact_volume_weekly": 200, "exact_trend_pct": -25.0},
            })
            assert r1.status_code == 200 and r1.json()["state"] == "window_falsified", r1.text
            vid = r1.json()["id"]
            r2 = client.patch(f"/api/v1/radar/verifications/{vid}/manual-evidence", json={
                "manual_evidence": {"creator_dedup_key": "@maker1", "buyer_intent_comments": 8, "profit_verified": True}
            })
            assert r2.status_code == 200 and r2.json()["offsite_chain"]["buyer_intent_comments"] >= 8, r2.text
            assert req_act.call_count == 2 and cons_run.call_count == 0
            # 旧雷达快照读取自动左连接 verification 且不破坏原文件
            latest = client.get("/api/v1/radar/latest?site=US").json()
            sig0 = latest["product_signals"][0]
            assert sig0["verification"]["id"] == vid and sig0["signal_tag"]["kind"] in ("media_propagation", "buyer_intent"), sig0
            assert "verification" not in json.loads((root / "radar" / "US" / "latest.json").read_text(encoding="utf-8"))["product_signals"][0]
            # 只读列表不受授权到期拦截
            assert client.get("/api/v1/radar/verifications?site=US").status_code == 200


@check("P0 进化 M3/M4：逆向找品4支线、六道门兼容性观察、8/8 离线回放全过与发布包隔离")
def _p0_m3_m4_reverse_replay_and_release():
    import importlib.util
    from unittest.mock import patch
    from fastapi.testclient import TestClient
    from main import app
    from app.core import license as lic, six_gates as hk
    from app.service import reverse_discovery_service as rds_mod

    # 1) 六道门对 compat_pending 生成人工核验待办，不影响无此字段的旧任务
    facts = {"sale_price_usd": 29.99, "fba_fee_usd": 5, "search_volume_trend_pct": 5}
    full = {"ip_reviewed": True, "max_loss_ok": True, "product_reason": "兼容防晃垫圈",
            "purchase_price_cny": 10, "head_sales": 3000, "target_orders": 300, "compat_pending": True}
    g = hk.from_facts(facts, full)
    assert g["compat_pending"] is True and any("物理兼容性" in t for t in g["todo"]), g["todo"]

    # 2) 逆向找品 API 权限与试用不扣次 + PATCH 零额度重算
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        client = TestClient(app)
        with patch.object(rds_mod, "REVERSE_DIR", root / "rev"), \
             patch.object(rds_mod, "INDEX_PATH", root / "rev" / "index.json"), \
             patch.object(lic, "require_active") as req_act, \
             patch.object(lic, "consume_run") as cons_run:
            r1 = client.post("/api/v1/reverse-discovery/run", json={
                "branch": "xp19_accessory", "site": "US", "task": "庭院伞孔位垫圈",
                "anchor_asins": ["B0A1", "B0A2"], "use_mcp": False,
                "related_exposures": {
                    "B0A1": [{"asin": "B0ACC1", "title": "Silicone Ring"}],
                    "B0A2": [{"asin": "B0ACC1", "title": "Silicone Ring"}],
                },
                "compatibility_specs": [{"interface": "孔径", "spec_range": "2 in", "verified": False}],
                "sales_verified": False,
            })
            assert r1.status_code == 200 and r1.json()["state"] == "pending_verification", r1.text
            sid = r1.json()["id"]
            cid = r1.json()["candidates"][0]["id"]
            r2 = client.patch(f"/api/v1/reverse-discovery/sessions/{sid}/items/{cid}", json={
                "compatibility_specs": [{"interface": "孔径", "spec_range": "2 in", "verified": True, "source": "实测"}],
                "sales_verified": True,
            })
            assert r2.status_code == 200 and r2.json()["state"] == "evidence_supported" and r2.json()["execution_approved"] is False, r2.text
            assert req_act.call_count == 2 and cons_run.call_count == 0
            assert client.get("/api/v1/reverse-discovery/sessions").status_code == 200

    # 3) 离线回放（P0-1 + P0-2 + P0-3 全量 11/11）必须全部通过（买家发布包不含开发态 fixtures 时自动跳过）
    root_dir = Path(__file__).resolve().parents[1]
    replay_path = root_dir / "backend" / "scripts" / "replay_eval.py"
    if (root_dir / "backend" / "fixtures" / "replay").is_dir() and replay_path.is_file():
        spec = importlib.util.spec_from_file_location("p0_replay_eval", replay_path)
        rmod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(rmod)
        passed, total, rows = rmod.run_suite("all")
        assert total == 11 and passed == 11, [(r["fixture_id"], r["ok"], r["message"]) for r in rows if not r["ok"]]

    # 4) 发布包隔离校验：backend/fixtures/replay/ 绝不进入 mac/windows 发布包
    pkg_path = root_dir / "tools" / "package_release.py"
    if pkg_path.is_file():
        spec2 = importlib.util.spec_from_file_location("p0_pkg_rel", pkg_path)
        pmod = importlib.util.module_from_spec(spec2)
        spec2.loader.exec_module(pmod)
        for target in ("mac", "windows"):
            packed = [p.as_posix() for p in pmod.collect(target)]
            assert not any("backend/fixtures" in x for x in packed), f"{target} 发布包混入 replay fixtures"


@check("P0 实盘对齐：US MCP 参数适配与 8 项真实返回结构解析回归")
def _p0_live_us_mcp_alignment():
    import asyncio
    from unittest.mock import patch
    from app.core import connectors as conn_mod, facts as facts_mod
    from app.core.connectors import CapabilityResult
    from app.service import hotspot_verify_service as hv_svc_mod

    # 1) 参数适配契约（按真实 MCP Tool Schema 校验，防回归）
    sif_lt = conn_mod._adapt_args(conn_mod._BY_ID["sif"], "market.keyword_longtails", {"keyword": "dog food topper", "country": "US"})
    assert sif_lt["keyword_root"] == "dog food topper" and "keyword" not in sif_lt and sif_lt["country"] == "US", sif_lt

    st_lt = conn_mod._adapt_args(conn_mod._BY_ID["sorftime"], "market.keyword_longtails", {"keyword": "dog food topper", "country": "US"})
    assert st_lt["keyword_support_site"] == "US" and st_lt["page"] == 1, st_lt
    st_rv = conn_mod._adapt_args(conn_mod._BY_ID["sorftime"], "market.asin_reviews", {"asin": "B0DEMO0001", "country": "US"})
    assert st_rv["amz_site"] == "US" and st_rv["page"] == 1 and st_rv["review_type"] == "Negative", st_rv
    st_pt = conn_mod._adapt_args(conn_mod._BY_ID["sorftime"], "market.asin_price_history", {"asin": "B0DEMO0001", "country": "US"})
    assert st_pt["type"] == "Price" and st_pt["period"] == "Monthly", st_pt

    ss_keepa = conn_mod._adapt_args(conn_mod._BY_ID["sellersprite"], "market.asin_price_history", {"asin": "B0DEMO0001", "country": "US"})
    assert "request" not in ss_keepa and ss_keepa["marketplace"] == "US" and ss_keepa["asin"] == "B0DEMO0001" and ss_keepa["dailyLatest"] is True, ss_keepa
    ss_rev = conn_mod._adapt_args(conn_mod._BY_ID["sellersprite"], "market.asin_reviews", {"asin": "B0DEMO0001", "country": "US"})
    assert "request" not in ss_rev and ss_rev["starList"] == [1, 2, 3], ss_rev
    ss_comp = conn_mod._adapt_args(conn_mod._BY_ID["sellersprite"], "market.related_exposure", {"asin": "B0DEMO0001", "country": "US"})
    assert "request" not in ss_comp and ss_comp["asin"] == "B0DEMO0001", ss_comp
    ss_det = conn_mod._adapt_args(conn_mod._BY_ID["sellersprite"], "market.asin_content", {"asin": "B0DEMO0001", "country": "US"})
    assert "request" not in ss_det and ss_det["asin"] == "B0DEMO0001", ss_det
    ss_nr = conn_mod._adapt_args(conn_mod._BY_ID["sellersprite"], "market.category_new_releases", {"node_id_path": "1:2:3", "country": "US"})
    assert ss_nr["request"]["nodeIdPath"] == "1:2:3" and ss_nr["request"]["marketplace"] == "US", ss_nr
    ss_gt = conn_mod._adapt_args(conn_mod._BY_ID["sellersprite"], "market.google_trend", {"keyword": "dog food topper", "country": "US"})
    assert ss_gt["request"]["googleProp"] == "web" and ss_gt["request"]["monthly"] is True, ss_gt
    assert conn_mod.CAPABILITY_ROUTES["market.category_new_releases"][0] == "sellersprite"

    xy_tr = conn_mod._adapt_args(conn_mod._BY_ID["xydc"], "market.asin_price_history", {"asin": "B0DEMO0001", "country": "US"})
    assert xy_tr["asin"] == "B0DEMO0001" and "asins" not in xy_tr and xy_tr.get("start_date") and xy_tr.get("end_date"), xy_tr
    xy_rv = conn_mod._adapt_args(conn_mod._BY_ID["xydc"], "market.asin_reviews", {"asin": "B0DEMO0001", "country": "US"})
    assert xy_rv["asin"] == "B0DEMO0001" and xy_rv["filter_star"] == "critical", xy_rv

    # 2) 卖家精灵 competitor_lookup 真实结构（fulfillment=AMZ + sellerName=Amazon + nodeIdPath + HTML 实体）
    ps_rows = facts_mod.screen_rows({"data": {"items": [
        {"asin": "B0DEMO0001", "brand": "Brand &amp; Co", "title": "Pet &amp; Dog Topper", "units": 5000,
         "price": 19.99, "rating": 4.6, "ratings": 1200, "availableDate": 1560902400000,
         "fulfillment": "AMZ", "sellerName": "Amazon", "nodeIdPath": "10:20:30"},
        {"asin": "B0DEMO0002", "brand": "IndiePet", "title": "New Topper", "units": 500,
         "price": 14.99, "rating": 4.4, "ratings": 20, "availableDate": 1790000000000,
         "fulfillment": "FBA", "sellerName": "IndieStore", "nodeIdPath": "10:20:30"},
    ]}}, "sellersprite")
    assert ps_rows[0]["brand"] == "Brand & Co" and ps_rows[0]["is_amazon_retail"] is True and ps_rows[0]["node_id_path"] == "10:20:30", ps_rows[0]
    pm = facts_mod.peer_metrics(ps_rows)
    assert pm["amazon_retail_share"] > 0.8 and pm["amazon_retail_top_revenue_usd"] > 50000, pm

    # 3) SIF market_screen_keyword_opportunities：跳过 not_indexed，保留 90d/点击份额/CVR/CPC
    lt = facts_mod.parse_longtail_keywords({"keywords": [
        {"keyword": "unindexed term", "search_volume": None, "data_status": "not_indexed"},
        {"keyword": "dog food toppers", "search_volume": 8273, "search_volume_90d": 122631,
         "click_share_top3": 0.1795, "conversion_share_top3": 0.102, "cvr": 0.203, "cpc": 1.71, "data_status": "indexed"},
    ]}, "sif", limit=1)
    assert len(lt) == 1 and lt[0]["keyword"] == "dog food toppers" and lt[0]["volume_90d"] == 122631.0 and lt[0]["cpc"] == 1.71, lt

    # 4) 卖家精灵 keepa_info 嵌套时间序列
    ph = facts_mod.parse_price_history({"code": "OK", "data": {
        "buyBox": [{"timePoint": 1785166800000, "value": 7.87}, {"timePoint": 1794228180000, "value": 9.98}, {"timePoint": 1785252000000, "value": 10.99}],
        "priceList": [{"timePoint": 1785166800000, "value": 10.24}],
        "dealPrice": [],
    }}, "sellersprite")
    assert ph["ok"] is True and ph["points"] == 3 and ph["median_price"] == 9.98 and ph["list_price_median"] == 10.24, ph

    # 5) 卖家精灵 market_listing_date_distribution 类目上架分布双份额
    nr = facts_mod.parse_category_new_releases({"code": "OK", "data": [
        {"label": "1个月", "products": 1, "units": 356, "unitsRatio": 0.0011},
        {"label": "3个月", "products": 3, "units": 3135, "unitsRatio": 0.0094},
        {"label": "半年", "products": 6, "units": 10733, "unitsRatio": 0.0323},
        {"label": "3年以上", "products": 90, "units": 318123, "unitsRatio": 0.9572},
    ]}, "sellersprite")
    assert nr["ok"] is True and nr["total_listings"] == 100 and nr["new_90d_listing_share"] == 0.04 and nr["new_180d_listing_share"] == 0.1 and nr["new_180d_sales_share"] == 0.0428, nr

    # 6) 卖家精灵 google_trend 13位毫秒时间戳 → 正确计算覆盖年数（绝不是 61 年）
    gt = facts_mod.parse_google_trend({"code": "OK", "data": {"items": [
        {"time": 1632009600000, "value": 2},   # 2021
        {"time": 1663459200000, "value": 3},   # 2022
        {"time": 1694908800000, "value": 4},   # 2023
        {"time": 1726963200000, "value": 5},   # 2024
        {"time": 1758412800000, "value": 12},  # 2025
        {"time": 1789862400000, "value": 20},  # 2026
    ]}})
    assert gt["ok"] is True and gt["years_covered"] == 6 and gt["direction"] == "up" and gt["year_range"] == "2021-2026", gt

    # 7) Sorftime product_reviews (variant_asin)、related_product_exposure (organic/ad host_asin)、
    #    product_variations (property + sales_volume=-1)、product_content (HTML description + JSON alternating product_info)
    rvs = facts_mod.parse_asin_reviews({"data": [
        {"variant_asin": "B0CHILD001", "variant_attribute": "Size=7oz", "star_rating": 2.0,
         "title": "Bag leaks", "content": "Zipper seal does not close properly.", "review_date": "20260110", "is_vp": True}
    ]}, "sorftime", fallback_asin="B0ANCHOR01")
    assert len(rvs) == 1 and rvs[0]["asin"] == "B0CHILD001" and rvs[0]["anchor_asin"] == "B0ANCHOR01" and rvs[0]["rating"] == 2.0, rvs

    rels = facts_mod.parse_related_exposure({"data": [
        {"asin": "B0ANCHOR01", "title": "Self Variant 1",
         "organic": [{"host_asin": "B0HOST0001", "page_position": "Top"}],
         "ad": [{"host_asin": "B0HOST0002", "page_position": "Middle"}]},
        {"asin": "B0CHILD001", "title": "Self Variant 2",
         "organic": [], "ad": [{"host_asin": "B0HOST0002", "page_position": "Top"}, {"host_asin": "B0ANCHOR01", "page_position": "Top"}]},
    ]}, "sorftime")
    assert [x["asin"] for x in rels] == ["B0HOST0001", "B0HOST0002"] and rels[0]["exposure_types"] == ["organic"] and rels[1]["exposure_hits"] == 2, rels

    vars_out = facts_mod.parse_asin_variations({"data": [
        {"asin": "B0CHILD001", "property": "Flavor Name:Beef,Set name:7 Ounce,Size:7 Ounce (Pack of 1)", "sales_volume": 10000},
        {"asin": "B0CHILD002", "property": "Flavor Name:Lamb,Size:3.5 Ounce", "sales_volume": -1},
    ]}, "sorftime")
    assert vars_out[0]["size"] == "7 Ounce (Pack of 1)" and vars_out[0]["color"] == "Beef" and vars_out[0]["monthly_orders"] == 10000.0, vars_out[0]
    assert vars_out[1]["monthly_orders"] is None, vars_out[1]

    ac = facts_mod.parse_asin_content({"data": {
        "asin": "B0ANCHOR01",
        "description": "Bullet one text.<br>Bullet two <b>bold</b> text.",
        "property": "[\"Brand\",\"Demo &amp; Co\",\"Item Form\",\"Powder\"]",
        "product_info": "[\"Brand Name\",\"Demo & Co\",\"Item Weight\",\"7 ounces\",\"Product Dimensions\",\"2.4 x 8.9 x 9.8 inches; 7 ounces\"]",
        "save_label": "Save 10%",
    }}, "sorftime")
    assert ac["ok"] is True and ac["brand"] == "Demo & Co" and len(ac["bullets"]) == 2 and "2.4 x 8.9 x 9.8 inches" in ac["labeled_dimensions"] and ac["weight"] == "7 ounces", ac

    # 8) Google Trends 报错/无权限时优雅降级为 pending_verification 不崩溃
    async def _fail_gt(cap, args, **kwargs):
        if cap == "market.google_trend":
            return CapabilityResult(capability=cap, ok=False, connector="sellersprite", error="permission denied")
        return CapabilityResult(capability=cap, ok=False, error="offline")

    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp)
        with patch.object(hv_svc_mod, "VERIFY_DIR", p / "v"), \
             patch.object(hv_svc_mod, "INDEX_PATH", p / "v" / "index.json"), \
             patch.object(hv_svc_mod.connector_registry, "call", side_effect=_fail_gt):
            rec = asyncio.run(hv_svc_mod.hotspot_verify_service.verify({
                "site": "US", "platform": "tiktok", "title_zh": "测试降级热点",
                "keyword_exact": "dog food topper", "use_mcp": True,
            }))
            assert rec["state"] == "pending_verification" and any(t["capability"] == "market.google_trend" and not t["ok"] for t in rec["mcp_trace"]), rec


def _p0_3_prd_sampling_full_regression():
    import importlib.util
    import json as _json
    import yaml as _yaml
    from unittest.mock import patch
    from fastapi.testclient import TestClient
    from main import app
    from app.core import (
        compliance_checklist as cc_mod,
        connectors as conn_mod,
        cost_engine as ce_mod,
        factory_score as fs_mod,
        license as lic,
        micro_innovation as mi_mod,
        report_html as rh_mod,
        sampling_prd as sp_mod,
    )
    from app.core.config import settings as cfg_settings
    from app.model.domain import SelectionTask, TaskStatus, WorkflowType
    from app.service import sampling_prd_service as sps_mod
    from app.service.starsky_export_service import starsky_export_service

    # 1) 评论双分母归因：伪高频(2/7=28.6% vs 2/382=0.52%)、缺原评论ID、跨变体未标归属一律禁晋级
    rev = mi_mod.evaluate_review_dual_denom({
        "site": "US",
        "ontology": {
            "product_identity": "停机坪", "core_task": "起降防尘", "target_user": "飞手",
            "usage_scene": "草地", "structure_slots": ["拉链", "配重圈"], "failure_boundaries": ["掀翻"],
        },
        "all_valid_denominator": 382,
        "neg_denominator": 7,
        "neg_denominator_scope": "1-2星",
        "pain_points": [
            {"pain_id": "P1", "title": "拉链卡齿", "issue_count": 2, "evidence_review_ids": ["R1", "R2"]},
            {"pain_id": "P2", "title": "无原评论ID", "issue_count": 20, "all_valid_denominator": 382, "neg_denominator": 30},
            {"pain_id": "P3", "title": "跨变体未标", "issue_count": 20, "all_valid_denominator": 382, "neg_denominator": 30,
             "evidence_review_ids": ["R3"], "cross_variant_merged": True, "variant_attribution_labeled": False},
        ],
    })
    assert rev["state"] == "pending_verification" and rev["supported_pain_count"] == 0, rev
    assert rev["pseudo_high_freq_count"] == 1 and rev["pain_points"][0]["pseudo_high_freq_intercepted"] is True, rev["pain_points"][0]
    assert all(not p["can_promote"] for p in rev["pain_points"]), rev["pain_points"]

    # 2) 伪空位拦截（4类）+ 功能叠加 0 项复核 + 四维空泛词拦截 + 32/24/24/10/10 可编辑线索 + 跨表冲突
    gap = mi_mod.evaluate_gap_matrix({
        "direct_competitor_count": 50,
        "gap_candidates": [
            {"gap_id": "G1", "title": "堆容量加大一倍", "demand_strength": "strong", "supply_coverage_ratio": 0.1},
            {"gap_id": "G2", "title": "孔板墙跨使用面照搬", "demand_strength": "medium", "supply_coverage_ratio": 0.1, "cross_surface": True},
            {"gap_id": "G3", "title": "纯换色新配色", "demand_strength": "medium", "supply_coverage_ratio": 0.1, "color_only": True},
            {"gap_id": "G4", "title": "盲目堆配件送一堆赠品", "demand_strength": "medium", "supply_coverage_ratio": 0.1},
            {"gap_id": "G5", "title": "叠加蓝牙音箱功能", "demand_strength": "medium", "supply_coverage_ratio": 0.05,
             "is_feature_stacking": True, "independent_review_evidence_count": 0},
        ],
    }, rev)
    assert len(gap["true_gaps"]) == 0 and len(gap["pseudo_gap_interceptions"]) == 4, gap
    assert len(gap["expand_product_observations"]) == 1 and len(gap["cmf_merged_items"]) == 1, gap
    assert gap["feature_stacking_zero_review"]["passed"] is False and gap["feature_stacking_zero_review"]["flagged_count"] == 1, gap

    acts = mi_mod.evaluate_sampling_actions({
        "sampling_actions": [
            {"action_id": "A1", "title": "更耐用更高品质升级版", "part_role": "外壳", "form_action": "升级版"},
        ],
    }, rev, gap)
    assert len(acts["vague_intercepted"]) == 1 and not acts["ready_actions"], acts
    assert sum(int(h["value"]) for h in acts["weight_hints"]) == 100 and all(h["editable"] for h in acts["weight_hints"]), acts["weight_hints"]

    trace_conflict = mi_mod.evaluate_traceability_prd({
        "version_lock": {
            "config_version": "v1",
            "cross_table_configs": {
                "spec": {"config_version": "v1", "target_price_usd": 29.99},
                "profit": {"config_version": "v2", "target_price_usd": 34.99},
            },
        },
    }, rev, acts)
    assert trace_conflict["state"] == "evidence_conflict" and trace_conflict["version_lock"]["cross_table_mismatch"] is True, trace_conflict

    # 3) 独立双闸口与 83.3% 总表通过率一票否决反例（严禁冲抵）
    ga_veto = sp_mod.evaluate_gate_a_sample_experience({
        "sample_received": True,
        "total_check_items": 6,
        "passed_check_items": 5,
        "defects": [
            {"defect_id": "D1", "category": "功能", "severity": "unacceptable", "status": "open", "description": "满载侧板下垂 5mm"},
        ],
        "pain_ab_tests": [{"pain_id": "P01", "passed": True}],
        "high_star_retention_checks": [{"value": "快装", "preserved": True}],
    })
    assert ga_veto["overall_pass_rate_pct"] == 83.3 and ga_veto["status"] == "FAIL" and ga_veto["state"] == "hard_gate_paused" and ga_veto["veto_triggered"] is True, ga_veto

    # 闸口全过才解锁 bulk_po_unblocked
    full_pass = sp_mod.evaluate_sampling_prd({
        "site": "US",
        "gate_a": {
            "sample_received": True,
            "defects": [{"defect_id": "D1", "category": "外观", "severity": "unacceptable", "status": "closed", "description": "毛刺已修"}],
            "pain_ab_tests": [{"pain_id": "P01", "passed": True}],
            "high_star_retention_checks": [{"value": "快装", "preserved": True}],
            "key_claim_test_reports": [{"claim": "承重 150lb", "has_report": True, "passed": True}],
        },
        "gate_b": {
            "factory_audit_passed": True, "supplier_grade": 2, "mold_type": "public", "mold_ownership_clear": True,
            "tax_included_tiered_quote_cny": 45.0, "target_ex_factory_cny": 50.0,
            "inspection_defect_rate_pct": 0.8, "lead_time_days": 25, "payment_terms": "30/70", "iqc_qc_ready": True,
        },
        "product_ct": {
            "is_what": ["工具架"], "is_not_what": ["非推车"],
            "expanded_dims_cm": {"length": 40, "width": 20, "height": 25},
            "folded_package_dims_cm": {"length": 41, "width": 21, "height": 10},
            "target_sku_tiered_quotes": [{"moq": 300, "ex_factory_cny": 45.0}],
        },
        "cost_p75": {"same_form_p75_price_usd": 49.99, "target_price_for_margin_usd": 42.99},
        "compliance_5d": {
            "dimensions": {
                "trademark": {"light": "green", "summary": "USPTO 清白"},
                "design_patent": {"light": "green", "image_reverse_search_done": True, "summary": "已反搜清白"},
                "utility_patent": {"light": "green", "summary": "已排查清白"},
                "image_ownership": {"light": "green", "image_reverse_search_done": True, "image_reuse_forbidden": False, "summary": "全套自拍"},
                "compliance_claims_access": {"light": "green", "summary": "普货无准入障碍"},
            },
        },
    })
    assert full_pass["bulk_po_unblocked"] is True, full_pass["gates"]

    # 4) 产品 CT 0 值清洗不补零 + 7 维缺证禁打总分 + P75 红灯 + 五维官方库报错禁标绿灯
    ct_zero = sp_mod.evaluate_product_ct({
        "is_what": ["收纳箱"], "is_not_what": ["非硬塑料柜"],
        "attributes": [{"field": "布料克重", "value": None, "source_tier": "unknown"}],
        "expanded_dims_cm": {"length": 0, "width": 15, "height": 30},
        "folded_package_dims_cm": {"length": 45, "width": 17, "height": 5},
        "dimension_sources": [{"length_cm": 43}, {"length_cm": 45}],
    })
    assert ct_zero["zero_dims_sanitized"] is True and ct_zero["expanded_dims_cm"]["length"] is None, ct_zero
    assert ct_zero["dims_conflict"] is True and ct_zero["state"] == "evidence_conflict", ct_zero
    assert "布料克重" in ct_zero["unknown_fields_blocked_from_copy"], ct_zero

    s7 = sp_mod.evaluate_supplier_7d([
        {"supplier_id": "S1", "name": "工厂甲", "proofs": {"business_license": True}, "dimension_scores": {"price": 5, "moq": 5}},
    ])
    assert s7["suppliers"][0]["scores_complete"] is False and s7["suppliers"][0]["composite_score"] is None and len(s7["factory_confirmation_checklist"]) >= 4, s7
    fs_one = fs_mod.score_offer({"title": "收纳箱", "price_cny": 20, "moq": 100}, median_price=20)
    assert fs_one["scores_complete"] is False and fs_one["composite_score"] is None and len(fs_one["confirmation_checklist"]) >= 5, fs_one

    p75 = ce_mod.solve_packaging_p75_envelope({
        "site": "US", "target_margin_pct": 40.0,
        "same_form_p75_price_usd": 27.94, "target_price_for_margin_usd": 28.38,
        "duty_rate": 0.0, "input_sources": {"duty_rate": "scenario"},
        "cpc_sources": [{"source": "sif", "cpc_usd": 1.1, "click_90d": 0, "cpo": -1}, {"source": "ss", "cpc_usd": 1.6}],
        "packaging_scenarios": [{"name": "贴边箱", "dims_cm": {"length": 45.0, "width": 17.0, "height": 5.2}, "fba_fee_usd": 5.68, "freight_usd": 2.1, "target_prices_usd": [27.94]}],
    })
    assert p75["p75_red_light"] is True and p75["state"] == "hard_gate_paused", p75
    assert p75["conservative_cpc_usd"] == 1.6 and len(p75["cpc_anomalies"]) == 2 and p75["zero_assumption_warnings"] and p75["boundary_warnings"], p75

    c5_err = sp_mod.evaluate_compliance_5d({
        "dimensions": {
            "trademark": {"light": "green", "official_db_error": True},
            "design_patent": {"light": "green", "image_reverse_search_done": False},
            "utility_patent": {"light": "green"},
            "image_ownership": {"light": "orange", "image_reuse_forbidden": True},
            "compliance_claims_access": {"light": "green"},
        },
    })
    assert c5_err["dimensions"]["trademark"]["light"] == "white", c5_err["dimensions"]["trademark"]
    assert c5_err["dimensions"]["design_patent"]["light"] == "yellow", c5_err["dimensions"]["design_patent"]
    assert c5_err["ip_decision"] == "fix_required", c5_err
    assert cc_mod.evaluate_five_dim_ruler("US", "bamboo box velcro")["ip_decision"] in ("fix_required", "veto")

    # 5) connectors.py review_scope 默认 negative 零破坏 + all 全星级
    assert conn_mod._sorftime_reviews({"asin": "B0X", "country": "US"})["review_type"] == "Negative"
    assert conn_mod._sorftime_reviews({"asin": "B0X", "country": "US", "review_scope": "all"})["review_type"] == "Both"
    assert conn_mod._ss_reviews({"asin": "B0X", "country": "US"})["starList"] == [1, 2, 3]
    assert conn_mod._ss_reviews({"asin": "B0X", "country": "US", "review_scope": "all"})["starList"] == [1, 2, 3, 4, 5]
    assert conn_mod._xydc_asin_reviews({"asin": "B0X", "country": "US"})["filter_star"] == "critical"
    assert conn_mod._xydc_asin_reviews({"asin": "B0X", "country": "US", "review_scope": "all"})["filter_star"] == "all_stars"

    # 6) API 端到端（不扣30次、到期只读、verdict.shadow_observations隔离不改主结论）+ 星空 S1 增量导出不破 02_方向初筛.yaml
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        runs_dir = root / "runs"
        task_id = "TASK-P03-DEMO"
        rdir = runs_dir / task_id
        rdir.mkdir(parents=True)
        facts_payload = {
            "facts": {
                "site": "US", "keyword": "power tool organizer", "keyword_zh": "车库电动工具架",
                "search_volume_weekly": 12000, "search_volume_trend_pct": 18.0, "top3_click_share": 0.25,
                "median_reviews": 260, "young_listing_share": 0.28, "gross_margin_pct": 38.0,
                "sale_price_usd": 42.99, "avg_price_usd": 41.5, "supply_price_cny_median": 56.0,
                "fba_fee_usd": 7.65, "freight_usd": 3.4,
                "top_competitors_sample": [
                    {"asin": "B0T1", "title": "Drill Rack 1", "price": 39.99},
                    {"asin": "B0T2", "title": "Drill Rack 2", "price": 44.99},
                    {"asin": "B0T3", "title": "Drill Rack 3", "price": 49.99},
                ],
                "evidence_refs": {"search_volume_weekly": "EV-1"},
            },
            "assumptions": [],
            "evidence_ratio": 1.0,
        }
        verdict_payload = {
            "verdict": {
                "verdict": "做", "tier": "A", "points": 82, "total_score": 4.1,
                "confidence": 88, "confidence_level": "高", "data_coverage": 1.0,
                "reason": "原主结论", "hard_blockers": [],
                "axes": {
                    "market_capacity": {"score": 4.2, "basis": "R01"},
                    "competition": {"score": 4.0, "basis": "R04"},
                    "trend": {"score": 4.1, "basis": "R08"},
                    "differentiation": {"score": 4.0, "basis": "R10"},
                    "margin_barrier": {"score": 4.2, "basis": "R11"},
                },
                "weights": {"market_capacity": 0.25, "competition": 0.25, "trend": 0.15, "differentiation": 0.15, "margin_barrier": 0.20},
            },
            "rules": [{"id": "R01", "name": "周搜", "axis": "market_capacity", "status": "PASS", "value": 12000, "evidence_id": "EV-1", "unit": "次/周"}],
            "actions": [],
            "method_pack": "starsky-s1-quick",
            "weights": {"market_capacity": 0.25, "competition": 0.25, "trend": 0.15, "differentiation": 0.15, "margin_barrier": 0.20},
            "shadow_observations": [{"rule_id": "OBS-XP37-DUAL-DEMAND", "module": "dual_demand", "title": "双取证", "state": "evidence_supported", "summary": "OK", "observe_only": True}],
        }
        (rdir / "facts.json").write_text(_json.dumps(facts_payload, ensure_ascii=False), encoding="utf-8")
        (rdir / "verdict.json").write_text(_json.dumps(verdict_payload, ensure_ascii=False), encoding="utf-8")
        (rdir / "evidence.jsonl").write_text(_json.dumps({"id": "EV-1", "connector": "xydc", "tool": "kw", "ok": True}) + "\n", encoding="utf-8")
        (rdir / "report.md").write_text("# 车库电动工具架\n> 结论：**做**\n\n## 核心结论\n\n原主结论\n", encoding="utf-8")

        fake_task = SelectionTask(
            task_id=task_id, workflow_type=WorkflowType.ZERO_TO_ONE, title="车库电动工具架",
            target_market="US", status=TaskStatus.COMPLETED, progress=100,
            created_at="2026-12-26T00:00:00", updated_at="2026-12-26T00:00:00",
            run_dir=str(rdir), parameters={},
        )

        # 6a) 历史运行不含 prd_sampling.json 时：GET 404，导出不含 03_微创新PRD，HTML 不含新折叠节
        client = TestClient(app)
        with patch.object(cfg_settings, "RUNS_DIR", runs_dir), \
             patch.object(cfg_settings, "STARSKY_ROOT_DIR", str(root / "starsky_out")), \
             patch.object(sps_mod.task_repository, "get_task", return_value=fake_task):
            assert client.get(f"/api/v1/runs/{task_id}/prd-sampling").status_code == 404
            exp_legacy = starsky_export_service.export(fake_task, candidate_names=["备选A", "备选B"])
            assert "S1_选品板块/jingpu-product-selection/03_微创新PRD与打样规格.yaml" not in exp_legacy["files"]
            legacy_02 = _yaml.safe_load((Path(exp_legacy["product_dir"]) / "S1_选品板块/jingpu-product-selection/02_方向初筛.yaml").read_text(encoding="utf-8"))

        # 6b) POST build + PATCH 零额度不扣 30 次 + 到期只读 GET + 写 verdict.shadow_observations 不改主结论
        old_trial_override = lic._STATE_ROOT_OVERRIDE
        lic._STATE_ROOT_OVERRIDE = root / "lic_state"
        try:
            _seed_trial(lic, lic._today().isoformat() + "T00:00:00", runs_used=5)
            with patch.object(cfg_settings, "RUNS_DIR", runs_dir), \
                 patch.object(cfg_settings, "STARSKY_ROOT_DIR", str(root / "starsky_out2")), \
                 patch.object(sps_mod.task_repository, "get_task", return_value=fake_task), \
                 patch.object(lic, "consume_run") as cons_mock:
                rb = client.post(f"/api/v1/runs/{task_id}/prd-sampling/build", json={
                    "compliance_5d": {
                        "dimensions": {
                            "image_ownership": {"light": "orange", "image_reuse_forbidden": True, "summary": "禁止复用1688图"},
                        },
                        "compliance_blacklist_terms": ["velcro", "antibacterial"],
                    },
                })
                assert rb.status_code == 200 and rb.json()["bulk_po_unblocked"] is False, rb.text
                rp = client.patch(f"/api/v1/runs/{task_id}/prd-sampling", json={
                    "gate_a": {
                        "sample_received": True, "total_check_items": 6, "passed_check_items": 5,
                        "defects": [{"category": "功能", "severity": "unacceptable", "status": "open", "description": "结构开裂"}],
                    },
                })
                assert rp.status_code == 200 and rp.json()["state"] == "hard_gate_paused" and rp.json()["gates"]["gate_a_sample_experience"]["status"] == "FAIL", rp.text
                assert cons_mock.call_count == 0, "PRD build/patch 严禁扣 30 次选品额度"

                # 校验 verdict.json 主结论/规则/权重零污染，仅追加 observe_only=True 的 OBS-P03-*
                v_after = _json.loads((rdir / "verdict.json").read_text(encoding="utf-8"))
                assert v_after["verdict"] == verdict_payload["verdict"] and v_after["rules"] == verdict_payload["rules"], "shadow_observations 污染了主结论或规则"
                obs_ids = [o["rule_id"] for o in v_after["shadow_observations"]]
                assert "OBS-XP37-DUAL-DEMAND" in obs_ids and any(x.startswith("OBS-P03-") for x in obs_ids), obs_ids
                assert all(o.get("observe_only") is True for o in v_after["shadow_observations"])

                # 试用到期后：POST/PATCH 402 拦截，但 GET 只读仍 200 可看
                _seed_trial(lic, "2020-01-01T00:00:00", runs_used=0)
                assert client.post(f"/api/v1/runs/{task_id}/prd-sampling/build", json={}).status_code == 402
                assert client.patch(f"/api/v1/runs/{task_id}/prd-sampling", json={}).status_code == 402
                assert client.get(f"/api/v1/runs/{task_id}/prd-sampling").status_code == 200

                # 星空 S1 增量导出：产出 03_微创新PRD(yaml/md) + 04_compliance_blacklist.yaml，且 02_方向初筛.yaml 原五轴结构零破坏
                exp_prd = starsky_export_service.export(fake_task, candidate_names=["备选A", "备选B"], include_prd_sampling=True)
                pdir = Path(exp_prd["product_dir"])
                assert (pdir / "S1_选品板块/jingpu-product-selection/03_微创新PRD与打样规格.yaml").is_file()
                assert (pdir / "S1_选品板块/jingpu-product-selection/03_微创新PRD与打样规格.md").is_file()
                assert (pdir / "S1_选品板块/jingpu-product-selection/04_compliance_blacklist.yaml").is_file()
                new_02 = _yaml.safe_load((pdir / "S1_选品板块/jingpu-product-selection/02_方向初筛.yaml").read_text(encoding="utf-8"))
                assert set(new_02.keys()) == set(legacy_02.keys()), (new_02.keys(), legacy_02.keys())
                assert new_02["scoring_weights"] == legacy_02["scoring_weights"]
                assert new_02["candidates"] == legacy_02["candidates"]
                ws = _yaml.safe_load((pdir / "workflow_state.yaml").read_text(encoding="utf-8"))
                assert "micro_innovation_prd_yaml" in ws["artifacts"] and "compliance_blacklist_yaml" in ws["artifacts"], ws["artifacts"]
                marker = _json.loads((pdir / "00_总控/starsky-fullchain-workflow/来源_AI选品智库.json").read_text(encoding="utf-8"))
                assert marker.get("prd_sampling_summary", {}).get("bulk_po_unblocked") is False, marker

                # HTML 报告渲染支持折叠 PRD 与观察区，历史调用不传时保持纯净
                html_plain = rh_mod.render("# 测试\n> 结论：**做**\n\n## 核心结论\n\n通过\n")
                assert "进化规则观察区" not in html_plain and "微创新PRD与打样双闸口" not in html_plain
                html_rich = rh_mod.render(
                    "# 测试\n> 结论：**做**\n\n## 核心结论\n\n通过\n",
                    shadow_observations=v_after["shadow_observations"],
                    prd_sampling=rp.json(),
                )
                assert "进化规则观察区" in html_rich and "微创新PRD与打样双闸口" in html_rich and "details class=\"sec fold\"" in html_rich
        finally:
            lic._STATE_ROOT_OVERRIDE = old_trial_override

    # 7) p0_3 3/3 与全量 11/11 离线回放（买家发布包不含开发态 fixtures 时自动跳过）
    root_dir = Path(__file__).resolve().parents[1]
    replay_path = root_dir / "backend" / "scripts" / "replay_eval.py"
    if (root_dir / "backend" / "fixtures" / "replay").is_dir() and replay_path.is_file():
        spec = importlib.util.spec_from_file_location("p0_3_replay_eval", replay_path)
        rmod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(rmod)
        p3, t3, r3 = rmod.run_suite("p0_3")
        assert t3 == 3 and p3 == 3, r3
        pa, ta, ra = rmod.run_suite("all")
        assert ta == 11 and pa == 11, [x for x in ra if not x["ok"]]


CHECKS.append(("P0-3 第2批方法论进化：双分母/伪空位/83.3%一票否决/7维缺证/P75红灯/五维合规/星空增量导出与11/11回放", _p0_3_prd_sampling_full_regression))


@check("利润贯通：四类输入、异常、广告单/混合、终审与换法、报告和 S1 封印输入")
def _profit_parity():
    import asyncio
    from decimal import Decimal, ROUND_FLOOR
    import json
    import yaml
    from unittest.mock import patch
    from app.api.v1.tools import profit_calc
    from app.service import selection_engine as se, starsky_export_service as sx

    engine = se.SelectionEngine()
    pack = se.method_pack_service.resolve("starsky-s1-quick", {})
    t = pack["thresholds"]
    target = t["margin"]["gross_margin_pass_min"]

    def expected_cap(pct):
        # 未含采购及对应关税的剩余收入 15.4 美元，采购含税系数 1.1。
        cap = (Decimal("15.4") - Decimal("0.30") * Decimal(str(pct))) * 7 / Decimal("1.1")
        return float(cap.quantize(Decimal(".01"), rounding=ROUND_FLOOR))

    cap = expected_cap(target)
    cap_usd, headroom = round(cap / 7, 2), round(cap / 42, 3)
    params = dict(sale_price_usd=30, purchase_price_cny=42, cny_usd_rate=7, freight_usd=2,
                  fba_fee_usd=5, return_rate=8, storage_local=.5, duty_rate=10, cvr_pct=10)

    def sample(inputs, logistics=None):
        task = se.SelectionTask(task_id="SEL-SIM", title="Synthetic", workflow_type="zero_to_one",
                                created_at="2026-01-01", updated_at="2026-01-01",
                                parameters=inputs, method_pack_id="starsky-s1-quick")
        run = se._Run(task)
        run.pack, run.weights, run.rule_ids = pack["pack"], pack["weights"], pack["rule_ids"]
        run.sources["economics"] = engine._economics(run, {}, t, logistics)
        built = se.facts_mod.build(run.sources)
        facts = built["facts"]
        facts.update(keyword="synthetic", search_volume_weekly=30000, search_volume_trend_pct=30,
                     top3_click_share=.14, visible_asin_count=120, median_reviews=80,
                     review_band_difficulty_pct=10, young_listing_share=.45, avg_price_usd=30,
                     natural_share=.8, supply_offers=50, supply_moq_min=20, ip_findings_count=0,
                     price_iqr_ratio=.6, has_voc=True, evidence_refs=built["evidence_refs"])
        outcomes = se.rules_mod.evaluate(facts, rule_ids=run.rule_ids, t=t)
        axes = se.scoring.score_axes(outcomes, facts, run.weights)
        v = se.scoring.decide(facts, outcomes, axes, evidence_ratio=run.ledger.coverage()["ratio"],
                              weights=run.weights, t=t)
        return run, built, outcomes, v

    for inputs, logistics, rate in [(params, {}, .15), (params, {"referral_pct": 12}, .12),
                                    (dict(params, referral_pct=13), {"referral_pct": 12}, .13)]:
        run, built, _, _ = sample(inputs, logistics)
        assert built["facts"]["cost_model"]["inputs"]["referral_pct"] == rate
        assert run.ledger.items[0]["ok"]
    _, built, _, result = sample({})
    assert built["facts"]["economics_status"] == "missing" and result["verdict"] != "做"
    with patch.object(se.cost_engine, "calc_from_selection", side_effect=RuntimeError("synthetic")):
        failed, built, _, result = sample(params)
        assert not failed.ledger.items[0]["ok"] and result["verdict"] != "做"
        assert "gross_margin_pct" not in built["facts"] and built["facts"]["economics_status"] == "failed"
        assert se.scoring.review_profit({"verdict": "做", "gate": {"conclusion": "做"}},
                                        built["facts"])["gate"]["conclusion"] == "暂缓"
    assert not asyncio.run(profit_calc({"sale_price_local": 30}))["ok"]
    _, blended, _, _ = sample(dict(params, ad_mode="tacos", cpc_local=1.2, tacos_pct=10))
    assert blended["facts"]["net_profit_after_ad_usd"] == 5.8
    assert blended["facts"]["contribution_scope"] == "混合"
    _, _, _, ad_loss = sample(dict(params, purchase_price_cny=14, cpc_local=2))
    assert ad_loss["verdict"] == "有条件做" and "复核" in ad_loss["reason"], ad_loss
    for cpc, contribution in [(1.20, -3.20), (.60, 2.80)]:
        inputs = dict(params, cpc_local=cpc)
        run, built, outcomes, v = sample(inputs)
        facts = built["facts"]
        tool = asyncio.run(profit_calc(dict(site="US", sale_price_local=30, purchase_cost_cny=42,
                                             cny_per_usd=7, freight_local=2, fba_fee_local=5, return_rate=8,
                                             duty_rate=10, cvr_pct=10, cpc_local=cpc, storage_local=.5,
                                             target_margin_pct=target)))
        assert tool["summary"]["cost_ceiling_cny"] == cap
        assert facts["cost_model"]["summary"] == tool["summary"]
        assert facts["contribution_scope"] == "广告单" and facts["net_profit_after_ad_usd"] == contribution
        assert facts["gross_margin_pct"] == 29.3 and facts["net_profit_usd"] == 8.8
        assert facts["cost_ceiling_usd"] == cap_usd and facts["ceiling_headroom"] == headroom
        assert facts["breakeven_cpc_local"] == .88 and v["verdict"] == "不做", v
        assert {o.id: o.status for o in outcomes if o.id in ("R11", "R12")} == {"R11": "WARN", "R12": "FAIL"}
        actions = se.scoring.actions_from(outcomes)
        summary = engine._summary(run, facts, outcomes, v, actions, [], "fallback", run.ledger.coverage())
        assert summary["net_profit_after_ad_usd"] == contribution and summary["cost_ceiling_usd"] == cap_usd
        report = engine._report(run, facts, outcomes, v, actions, built["assumptions"], [], "synthetic", "fallback")
        with tempfile.TemporaryDirectory() as tmp, patch.object(se.task_repository, "save_report_markdown"), \
                patch.object(se.task_repository, "get_task", return_value=run.task), \
                patch.object(se.task_repository, "save_task"), patch.object(sx, "_plugin_root", return_value=None), \
                patch.object(sx.settings, "STARSKY_ROOT_DIR", Path(tmp) / "export"):
            d = run.run_dir = Path(tmp) / "sim"
            d.mkdir()
            run.task.run_dir = str(d)
            engine._persist(run, facts, outcomes, v, actions, built, report)
            before = (d / "facts.json").read_bytes()
            rescored = engine.rescore(run.task_id, "starsky-s1-quick")
            assert next(o["value"] for o in rescored["rules"] if o["id"] == "R12") == headroom
            higher = engine.rescore(run.task_id, "kc-quant02-high-ticket")
            assert next(o["value"] for o in higher["rules"] if o["id"] == "R12") == round(expected_cap(45) / 42, 3)
            assert (d / "facts.json").read_bytes() == before
            (d / "report.md").write_text(report + "\n## 产品与货源\n\n模拟原始凭证\n\n")
            fin = engine.finalize_decision(run.task_id, {"ip_reviewed": True})
            assert "模拟原始凭证" in (d / "report.md").read_text()
            assert fin["summary"]["cost_ceiling_usd"] == cap_usd and fin["verdict"]["verdict"] == "不做"
            export = sx.starsky_export_service.export(run.task)
            root = Path(export["product_dir"])
            doc = yaml.safe_load((root / sx.SELECTION_YAML).read_text())
            assert doc["product"]["verdict"] == "不做"
            scores = doc["candidates"][0]["scores"]
            assert len(scores) == 5 and scores["margin_barrier"]["evidence"]["value"] == 29.3, scores["margin_barrier"]
            assert str(contribution) in (root / sx.SELECTION_MD).read_text()
            assert f"广告前目标 {target:g}%" in (root / sx.SELECTION_MD).read_text()
            assert f"广告前目标毛利：{target:g}%" in (root / sx.INTAKE_MD).read_text()
            for name in ("report.md", "report.html"):
                content = (d / name).read_text()
                assert "29.3%" in content and "广告单" in content and str(contribution) in content
                assert "毛利未扣广告/退货" not in content and "精细成本引擎失败" not in content
                assert (root / sx.RUN_COPY_DIR / run.task_id / name).read_text() == content
            (d / "report.html").unlink()
            (d / "facts.json").write_text('{"facts":{"gross_margin_pct":41.7}}')
            old = json.loads((d / "verdict.json").read_text())
            old["verdict"].update(verdict="做", tier="go")
            (d / "verdict.json").write_text(json.dumps(old))
            historical = {p.name: p.read_bytes() for p in d.iterdir() if p.is_file()}
            legacy = sx.starsky_export_service.export(run.task)
            assert legacy["verdict"] == "暂缓" and any("历史记录" in w for w in legacy["warnings"])
            assert historical == {p.name: p.read_bytes() for p in d.iterdir() if p.is_file()}


def main() -> int:
    failed = 0
    for name, fn in CHECKS:
        try:
            fn()
            print(f"  ✓ {name}")
        except Exception as exc:  # noqa: BLE001
            failed += 1
            print(f"  ✗ {name}：{type(exc).__name__} {exc}")
    print(f"\n{len(CHECKS) - failed}/{len(CHECKS)} 项通过")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
