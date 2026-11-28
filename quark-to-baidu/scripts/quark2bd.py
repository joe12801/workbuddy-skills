#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
quark2bd 命令行：把夸克网盘的资源搬到百度网盘。

常用:
  python quark2bd.py doctor                                  # 检查两侧登录态与 CLI
  python quark2bd.py list <fid|路径名>                        # 列夸克目录
  python quark2bd.py copy <夸克fid或目录名> --to <百度子目录>  # 主命令：搬运
  python quark2bd.py copy <fid> --dry-run                    # 只出计划不下载
  python quark2bd.py copy <fid> --exists skip                # 百度已有同名则跳过
  python quark2bd.py copy <fid> --resume                     # 断点续跑（默认自动读 state）
  python quark2bd.py share-copy <分享链接> [--pwd abcd] --to <子目录>
  python quark2bd.py retry <任务名>                          # 只重跑失败项
  python quark2bd.py status [任务名]                          # 看进度
  python quark2bd.py clean [任务名]                          # 清本地暂存

百度远端根固定为 /apps/bdpan/（CLI 作用域限制），--to 是相对它的子目录。
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

# Windows 控制台默认 GBK，中文/进度会乱码；统一改成 UTF-8
for _s in (sys.stdout, sys.stderr):
    try:
        _s.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

from bdpan_client import BdpanClient, BdpanError
from quark_client import QuarkClient, QuarkError, human, parse_share
from transfer import State, Transfer, TMP_ROOT, norm, safe_name

STATE_DIR = os.path.join(os.path.expanduser("~"), ".quark2bdpan", "state")


def log(m):
    print(m, flush=True)


def state_path(task):
    task = task or "default"
    os.makedirs(STATE_DIR, exist_ok=True)
    return os.path.join(STATE_DIR, f"{safe_name(task)}.json")


def get_clients(args, need_bdpan=True):
    q = QuarkClient(debug=getattr(args, "debug", False))
    b = BdpanClient(binary=getattr(args, "bdpan", None)) if need_bdpan else None
    return q, b


def resolve_quark_dir(q, target):
    """target 可为 fid（32位hex）或根目录下的一层目录名。返回 (fid, name)。"""
    if not target or target in ("0", "/", "root", "根目录"):
        return "0", "根目录"
    t = target.strip()
    if len(t) == 32 and all(c in "0123456789abcdef" for c in t.lower()):
        return t, t
    # 支持 a/b/c 多层路径
    cur, label = "0", ""
    for seg in [s for s in t.split("/") if s]:
        hit = None
        for it in q.iter_dir(cur):
            if it.get("file_name") == seg and it.get("dir"):
                hit = it
                break
        if not hit:
            raise QuarkError(f"夸克网盘里找不到目录: {seg}（在 {label or '根目录'} 下）")
        cur, label = hit["fid"], f"{label}/{seg}".strip("/")
    return cur, label


# ======================================================================
# 命令实现
# ======================================================================

def cmd_doctor(args):
    ok_all = True
    log("=" * 56)
    log("① 夸克网盘登录态")
    try:
        q = QuarkClient(debug=args.debug)
        full, missing = q.cookie_health()
        log(f"   Cookie 完整性: {'完好' if full else '缺字段 ' + ','.join(missing)}")
        cap = q.capacity()
        log(f"   容量: 已用 {human(cap['used'])} / 总 {human(cap['total'])} "
            f"({cap['percent']}%)  今日剩余转存次数: {cap.get('save_remains')}")
        log("   ✅ 夸克可用")
    except Exception as e:
        ok_all = False
        log(f"   ❌ 夸克不可用: {e}")

    log("② 百度网盘 bdpan CLI")
    try:
        b = BdpanClient(binary=args.bdpan)
        log(f"   可执行文件: {b.bin}")
        log(f"   版本: {b.version()}")
        w = b.whoami()
        if not w["ok"]:
            raise BdpanError("未登录，请运行百度网盘 Skill 的 scripts/login.sh")
        log("   ✅ 已登录")
        try:
            qt = b.quota()
            d = qt.get("data") or qt
            log(f"   容量: {json.dumps(d, ensure_ascii=False)[:200]}")
        except Exception as e:
            log(f"   （容量查询失败: {e}）")
    except Exception as e:
        ok_all = False
        log(f"   ❌ 百度不可用: {e}")

    log("③ 暂存目录")
    log(f"   {TMP_ROOT}  可用空间: {human(__import__('shutil').disk_usage(os.path.dirname(TMP_ROOT) if os.path.exists(os.path.dirname(TMP_ROOT)) else os.path.expanduser('~')).free)}")
    log("=" * 56)
    log("结论: " + ("两侧均就绪，可以开始搬运" if ok_all else "存在不可用项，请按上面提示处理"))
    return 0 if ok_all else 1


def cmd_list(args):
    q, _ = get_clients(args, need_bdpan=False)
    fid, label = resolve_quark_dir(q, args.target)
    log(f"# 夸克目录: {label}  (fid={fid})")
    n = 0
    total = 0
    for it in q.iter_dir(fid):
        if it.get("dir"):
            log(f"  [目录] {it['file_name']:<50} fid={it['fid']}")
        else:
            sz = int(it.get("size") or 0)
            total += sz
            n += 1
            log(f"         {it['file_name']:<50} {human(sz):>10}  fid={it['fid']}")
    log(f"# 文件 {n} 个，合计 {human(total)}")
    return 0


def _build_transfer(args, task):
    q = QuarkClient(debug=args.debug)
    b = BdpanClient(binary=args.bdpan)
    b.require_login()
    st = State(state_path(task))
    tr = Transfer(q, b, st, workers=args.workers, stage_dir=args.tmpdir,
                  overwrite=args.overwrite, exists_policy=args.exists)
    return q, b, st, tr


def cmd_copy(args):
    task = args.task or "default"
    q, b, st, tr = _build_transfer(args, task)

    # 1. 源
    single_file = False
    items = []
    if args.fid:
        src_fid, src_label = args.fid, args.fid
        info = q.stat(src_fid)
        # 按 fid 传根目录时，用它自己的名字作为远端子目录
        if info.get("dir") and info.get("file_name"):
            src_label = info["file_name"]
        elif info.get("file_name"):
            # 传的是单个文件：直接当成一个 item，不走目录遍历
            single_file = True
            src_label = info["file_name"]
            items = [{"rel": src_label, "fid": src_fid,
                      "size": int(info.get("size") or 0), "dir": False,
                      "key": src_label}]
    else:
        src_fid, src_label = resolve_quark_dir(q, args.src)
        if src_fid == "0":
            raise QuarkError("不能直接搬夸克根目录，请指定某个文件夹。可用 list 命令查看。")

    remote_base = (args.to or safe_name(src_label)).strip("/")
    log(f"源: {src_label} (fid={src_fid})")
    log(f"目标: 百度网盘 /apps/bdpan/{remote_base}")

    # 2. 计划
    # 单文件（--fid 指向文件）已在上面构造好 items，其余情况都要遍历目录
    if not single_file:
        items = tr.plan(src_fid, src_label)
    if not items:
        log("源目录没有文件，结束。")
        return 0

    # 3. 已有去重（文件粒度，在 transfer 内部按目录缓存远端清单）
    if args.exists == "skip":
        log("同名策略: skip（百度端已有同名文件则跳过）")
    else:
        log("同名策略: overwrite（覆盖百度端同名文件）")

    pending = [it for it in items if not st.is_done(it["key"])]
    already = len(items) - len(pending)
    if already:
        log(f"断点续跑: {already} 个文件此前已完成，本次处理 {len(pending)} 个")
    total_bytes = sum(i["size"] for i in pending)
    log(f"待搬运 {len(pending)} 个文件，{human(total_bytes)}")

    if args.dry_run:
        log("\n--dry-run 计划如下（未产生任何传输）:")
        shown = pending[: args.limit] if args.limit else pending
        for it in shown:
            log(f"  {it['key']}  {human(it['size'])}")
        if args.limit and len(pending) > args.limit:
            log(f"  ...（共 {len(pending)} 个，仅显示前 {args.limit} 个）")
        return 0

    if total_bytes > 2 * 1024**3 and not args.big_ok:
        free = __import__("shutil").disk_usage(
            os.path.expanduser("~")).free
        log(f"\n⚠️ 本次待传 {human(total_bytes)}，本地暂存需要同等空间，当前可用 {human(free)}。")
        log("   确认继续请加 --big-ok。")
        return 2

    # 4. 执行
    stop = args.stop_at or (args.limit or 0)
    tr.run_batch(pending, remote_base, keep=args.keep_local,
                 start_at=args.start_at, stop_at=stop)
    s = st.summary()
    log("\n" + "=" * 56)
    log(f"完成: 成功 {tr.counter['ok']} / 失败 {tr.counter['fail']} / 跳过 {tr.counter['skip']}")
    log(f"累计已搬 {s['done']} 个文件，{human(s['done_bytes'])}")
    if s["failed"]:
        restricted = [(k, v) for k, v in s["failed_items"] if "受限" in v or "23018" in v]
        other = [(k, v) for k, v in s["failed_items"] if (k, v) not in restricted]
        if restricted:
            log(f"\n⚠️  其中 {len(restricted)} 个文件是「夸克非会员下载大小限制」，重试无效：")
            for k, _ in restricted:
                log(f"     - {k}")
            log("   这不是 Cookie 或网络问题，只能开通夸克会员，")
            log("   或改用夸克官方客户端把这几个文件手动下载后再上传。")
        if other:
            log(f"\n其余 {len(other)} 个可重试，执行: python quark2bd.py retry {task}")
            for k, v in other:
                log(f"  - {k}: {v}")
        return 1
    return 0


def cmd_share_copy(args):
    """分享链接 → 夸克转存 → 再搬去百度。"""
    pwd_id, passcode = parse_share(args.link)
    passcode = args.pwd or passcode
    if not pwd_id:
        raise QuarkError(f"无法从「{args.link}」解析出分享 ID")
    task = args.task or f"share_{pwd_id}"
    q, b, st, tr = _build_transfer(args, task)

    log(f"分享: {pwd_id}  提取码: {passcode or '无'}")
    stage_fid = args.stage_fid
    if not stage_fid:
        stage_fid = q.mkdir(f"q2bd_tmp_{pwd_id}", "0")
        log(f"已在夸克建暂存目录 fid={stage_fid}")
    log("转存分享到夸克暂存目录 ...")
    q.save_share_all(pwd_id, passcode, stage_fid)
    log("✅ 夸克转存完成")

    remote_base = (args.to or f"夸克分享/{pwd_id}").strip("/")
    items = tr.plan(stage_fid, f"share/{pwd_id}")
    if not items:
        log("转存后目录为空，结束（分享可能已失效）。")
        return 1
    tr.run_batch(items, remote_base, keep=args.keep_local,
                 start_at=args.start_at, stop_at=args.stop_at)
    s = st.summary()
    log(f"\n完成: 成功 {tr.counter['ok']} 失败 {tr.counter['fail']}，累计 {human(s['done_bytes'])}")
    if not args.keep_stage:
        log(f"提示: 夸克暂存目录 fid={stage_fid} 可自行删除以省空间")
    return 0 if tr.counter["fail"] == 0 else 1


def cmd_retry(args):
    task = args.task or "default"
    st = State(state_path(task))
    failed = [k for k, v in st.data["files"].items() if v.get("status") != "done"]
    if not failed:
        log("没有失败项。")
        return 0
    log(f"重试 {len(failed)} 个失败项（任务 {task}）")
    # retry 需要知道源 fid 与远端基准；从 state 里取
    # 简化：要求用户重新跑 copy（幂等），这里只清失败标记让其重跑
    for k in failed:
        st.data["files"].pop(k, None)
    st.data["failed"] = {}
    st.save()
    log("失败标记已清除。请重跑原 copy 命令，脚本会自动只处理未完成的文件。")
    return 0


def cmd_status(args):
    if args.task:
        tasks = [args.task]
    else:
        tasks = [f[:-5] for f in os.listdir(STATE_DIR)] if os.path.isdir(STATE_DIR) else []
    if not tasks:
        log("暂无任务记录。")
        return 0
    for t in tasks:
        p = state_path(t)
        if not os.path.exists(p):
            log(f"{t}: 无记录")
            continue
        st = State(p)
        s = st.summary()
        log(f"# {t}  (创建于 {st.data.get('created')})")
        log(f"  完成 {s['done']} 个 / {human(s['done_bytes'])}  "
            f"失败 {s['failed']}  跳过 {s['skipped']}")
        for k, v in s["failed_items"]:
            log(f"    ✗ {k}: {v}")
    return 0


def cmd_clean(args):
    import shutil
    freed = 0
    if os.path.isdir(TMP_ROOT):
        for root, dirs, files in os.walk(TMP_ROOT):
            for f in files:
                try:
                    freed += os.path.getsize(os.path.join(root, f))
                except OSError:
                    pass
        if args.yes:
            shutil.rmtree(TMP_ROOT, ignore_errors=True)
            log(f"已清理暂存目录，释放 {human(freed)}")
        else:
            log(f"暂存目录占用 {human(freed)}。确认清理请加 --yes")
    else:
        log("暂存目录为空。")
    if args.reset_state and args.task:
        p = state_path(args.task)
        if os.path.exists(p):
            os.remove(p)
            log(f"已删除任务状态 {args.task}.json（下次将全量重传）")
    return 0


# ======================================================================

def main():
    ap = argparse.ArgumentParser(
        prog="quark2bd", description="夸克网盘 → 百度网盘 搬运工具")
    ap.add_argument("--bdpan", help="bdpan 可执行文件路径（默认自动查找）")
    ap.add_argument("--debug", action="store_true", help="打印接口调试信息")
    sub = ap.add_subparsers(dest="cmd", required=True)

    d = sub.add_parser("doctor", help="检查两侧登录态与依赖")
    d.set_defaults(func=cmd_doctor)

    p = sub.add_parser("list", help="列出夸克目录")
    p.add_argument("target", nargs="?", default="0", help="fid 或目录名/路径，默认根目录")
    p.set_defaults(func=cmd_list)

    def common(sp):
        sp.add_argument("--to", help="百度网盘目标子目录（相对 /apps/bdpan/）")
        sp.add_argument("--task", help="任务名（用于断点续跑，默认 default）")
        sp.add_argument("--workers", type=int, default=2, help="并发数（默认 2，建议 ≤3）")
        sp.add_argument("--tmpdir", default=TMP_ROOT, help="本地暂存目录")
        sp.add_argument("--exists", choices=["skip", "overwrite"], default="skip",
                        help="百度端同名文件策略（默认 skip）")
        sp.add_argument("--overwrite", action="store_true", help="上传时允许覆盖同名单文件")
        sp.add_argument("--keep-local", action="store_true", help="上传后保留本地文件")
        sp.add_argument("--dry-run", action="store_true", help="只输出计划")
        sp.add_argument("--limit", type=int, default=0, help="仅处理前 N 个（调试用）")
        sp.add_argument("--start-at", type=int, default=1, help="从第 N 个开始")
        sp.add_argument("--stop-at", type=int, default=0, help="到第 N 个停止")
        sp.add_argument("--big-ok", action="store_true", help="确认大体积传输")

    c = sub.add_parser("copy", help="主命令：把夸克某个目录/文件搬到百度网盘")
    c.add_argument("src", nargs="?", default="", help="夸克目录名/路径")
    c.add_argument("--fid", help="直接指定 fid（传单个大目录时最可靠）")
    common(c)
    c.set_defaults(func=cmd_copy)

    sc = sub.add_parser("share-copy", help="分享链接 → 夸克转存 → 搬去百度")
    sc.add_argument("link", help="夸克分享链接 / pwd_id")
    sc.add_argument("--pwd", help="提取码")
    sc.add_argument("--stage-fid", help="夸克侧暂存目录 fid（不给则新建）")
    sc.add_argument("--keep-stage", action="store_true", help="保留夸克暂存目录")
    common(sc)
    sc.set_defaults(func=cmd_share_copy)

    r = sub.add_parser("retry", help="清除失败标记以便重跑")
    r.add_argument("task", nargs="?", default="default")
    r.set_defaults(func=cmd_retry)

    s = sub.add_parser("status", help="查看任务进度")
    s.add_argument("task", nargs="?")
    s.set_defaults(func=cmd_status)

    cl = sub.add_parser("clean", help="清理本地暂存")
    cl.add_argument("task", nargs="?")
    cl.add_argument("--yes", action="store_true")
    cl.add_argument("--reset-state", action="store_true")
    cl.set_defaults(func=cmd_clean)

    args = ap.parse_args()
    try:
        return args.func(args)
    except (QuarkError, BdpanError) as e:
        log(f"\n❌ {e}")
        return 1
    except KeyboardInterrupt:
        log("\n已中断。")
        return 130


if __name__ == "__main__":
    sys.exit(main())
