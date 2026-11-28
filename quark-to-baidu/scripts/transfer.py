#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
夸克 → 百度 传输引擎。

三种传输模式:
  stream  逐步：列目录时拿元信息 → 分批换直链 → 下载到本地暂存 → bdpan upload → 删本地
  stage   先全量下载到本地，再统一上传（适合网速快但想一次跑完、断网可续）
  share   夸克转存到自己网盘再分享 → bdpan transfer 转存（不落地本地，但要求夸克会员+提取码）

所有模式共用 state.json 断点续跑：文件粒度记录 done 与否，失败可重跑同一命令补齐。
"""
import json
import os
import re
import shutil
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime

from bdpan_client import BdpanClient, BdpanError
from quark_client import QuarkClient, QuarkError, human

TMP_ROOT = os.path.join(os.path.expanduser("~"), ".quark2bdpan", "tmp")

_ILLEGAL = re.compile(r'[<>:"|?*\x00-\x1f]')


class State:
    """断点续跑状态，一个任务一个 json 文件。"""

    def __init__(self, path):
        self.path = path
        self.data = {"created": datetime.now().isoformat(timespec="seconds"),
                     "files": {}, "failed": {}, "skipped": {}}
        if os.path.exists(path):
            try:
                with open(path, encoding="utf-8") as f:
                    self.data = json.load(f)
            except Exception:
                pass
        self.data.setdefault("files", {})
        self.data.setdefault("failed", {})
        self.data.setdefault("skipped", {})
        self._lock = threading.Lock()

    def is_done(self, key):
        return key in self.data["files"] and self.data["files"][key].get("status") == "done"

    def mark(self, key, status, **kw):
        with self._lock:
            rec = self.data["files"].setdefault(key, {})
            rec.update(kw)
            rec["status"] = status
            rec["at"] = datetime.now().isoformat(timespec="seconds")
            if status == "done":
                self.data["failed"].pop(key, None)
            else:
                self.data["failed"][key] = rec.get("error", status)
            self.save()

    def note_skip(self, key, reason):
        with self._lock:
            self.data["skipped"][key] = reason
            self.save()

    def save(self):
        os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.data, f, ensure_ascii=False, indent=1)
        os.replace(tmp, self.path)

    def summary(self):
        f = self.data["files"]
        done = [k for k, v in f.items() if v.get("status") == "done"]
        skipped = self.data["skipped"]
        failed = self.data["failed"]
        return {"done": len(done), "failed": len(failed), "skipped": len(skipped),
                "done_bytes": sum(int(f[k].get("size") or 0) for k in done),
                "failed_items": list(failed.items())[:20],
                "skipped_items": list(skipped.items())[:20]}


def safe_name(name, maxlen=180):
    """清洗文件名中百度侧可能不接受的字符，保留中文。"""
    n = _ILLEGAL.sub("_", name or "").strip().strip(".")
    if len(n) > maxlen:
        base, ext = os.path.splitext(n)
        n = base[:maxlen - len(ext)] + ext
    return n or "unnamed"


def safe_rel(rel):
    """逐段清洗相对路径（保留 / 层级与中文）。"""
    parts = [safe_name(p) for p in (rel or "").replace("\\", "/").split("/") if p not in ("", ".", "..")]
    return "/".join(parts) or "unnamed"


def norm(s):
    """用于比对的归一化：去空白、小写、全角括号转半角。"""
    s = (s or "").strip().lower()
    s = s.replace("（", "(").replace("）", ")").replace("　", " ")
    return re.sub(r"\s+", "", s)


class Transfer:
    def __init__(self, q: QuarkClient, b: BdpanClient, state: State,
                 workers=2, stage_dir=None, overwrite=False, exists_policy="skip",
                 log=None):
        self.q = q
        self.b = b
        self.s = state
        self.workers = max(1, workers)
        self.stage_dir = stage_dir or TMP_ROOT
        self.overwrite = overwrite
        self.exists_policy = exists_policy
        self._log = log or (lambda m: print(m, flush=True))
        self._lock = threading.Lock()
        self._exist_cache = {}
        self.counter = {"ok": 0, "fail": 0, "skip": 0, "bytes": 0}

    def log(self, msg):
        with self._lock:
            self._log(msg)

    # ------------------------------------------------------------------
    # 规划：把夸克目录展开成任务清单
    # ------------------------------------------------------------------
    def plan(self, src_fid, src_label="", base_prefix=""):
        """返回 [{'key','rel','fid','size'}]，rel 是相对夸克源的路径。"""
        self.log(f"扫描夸克目录: {src_label or src_fid} ...")
        items = self.q.walk(src_fid)
        for it in items:
            it["key"] = base_prefix.rstrip("/") + "/" + it["rel"] if base_prefix else it["rel"]
        total = sum(i["size"] for i in items)
        self.log(f"共 {len(items)} 个文件，总计 {human(total)}")
        return items

    def bd_existing(self, remote_dir):
        """取百度远端目录已有文件名集合（用于 exists 策略快速跳过）。"""
        names = set()
        try:
            start = 0
            while True:
                page = self.b.ls(remote_dir, limit=1000, start=start)
                if not page:
                    break
                for it in page:
                    nm = it.get("name") or it.get("server_filename") or it.get("filename")
                    if nm:
                        names.add(norm(nm))
                if len(page) < 1000:
                    break
                start += len(page)
        except BdpanError as e:
            self.log(f"  （读远端目录失败，跳过去重检查: {e}）")
        return names

    def remote_has(self, remote_path, exists_policy="skip"):
        """按目录缓存的远端同名检查，返回 True 表示已存在。"""
        if exists_policy != "skip":
            return False
        rdir = os.path.dirname(remote_path)
        fname = os.path.basename(remote_path)
        with self._lock:
            cached = self._exist_cache.get(rdir)
        if cached is None:
            cached = self.bd_existing(rdir)
            with self._lock:
                self._exist_cache[rdir] = cached
        return norm(fname) in cached

    # ------------------------------------------------------------------
    # 单文件：下载 → 上传
    # ------------------------------------------------------------------
    def _local_path(self, key, fid):
        h = re.sub(r"[^0-9a-zA-Z]", "", key)[-12:] or fid[-8:]
        return os.path.join(self.stage_dir, f"{fid}_{h}", safe_name(os.path.basename(key)))

    def transfer_one(self, item, remote_base, keep=False):
        """下载单个文件并上传。返回 (status, detail)。"""
        key, fid, size = item["key"], item["fid"], item.get("size") or 0
        if self.s.is_done(key):
            self.counter["skip"] += 1
            return "done", "已在上次完成，跳过"

        rel = safe_rel(key)
        # 相对夸克源的 path 转成远端 path（保留目录层级）
        remote_path = f"{remote_base.rstrip('/')}/{rel}" if remote_base else rel
        remote_dir = os.path.dirname(remote_path)

        local = self._local_path(key, fid)
        os.makedirs(os.path.dirname(local), exist_ok=True)

        t0 = time.time()
        try:
            if self.exists_policy == "skip" and self.remote_has(remote_path):
                self.counter["skip"] += 1
                self.s.note_skip(key, "百度端已存在同名文件")
                self.log(f"  = {rel} 百度端已存在，跳过")
                return "skipped", "远端已存在"
            self.log(f"  ↓ {rel} ({human(size)})")
            if remote_dir:
                self.b.ensure_dir(remote_dir)
            got = self.q.download_file(fid, local, size_hint=size)
            self.log(f"  ↑ {rel} → bdpan:{remote_path} ({human(got)})")
            res = self.b.upload(local, remote_path, overwrite=self.overwrite)
            if not res["ok"]:
                raise BdpanError(res.get("error") or "上传失败")
            if not keep:
                shutil.rmtree(os.path.dirname(local), ignore_errors=True)
            self.s.mark(key, "done", fid=fid, size=got, remote=res.get("saved_path") or remote_path)
            with self._lock:
                self._exist_cache.setdefault(remote_dir, set()).add(norm(os.path.basename(remote_path)))
            self.counter["ok"] += 1
            self.counter["bytes"] += got
            self.log(f"  ✓ {rel} 完成 {human(got)} / {time.time()-t0:.0f}s")
            return "done", res.get("saved_path") or remote_path
        except Exception as e:  # 任何异常都记为失败，不中断整批
            msg = str(e) or e.__class__.__name__
            self.s.mark(key, "failed", fid=fid, size=size, error=msg)
            self.counter["fail"] += 1
            self.log(f"  ✗ {rel} 失败: {msg}")
            return "failed", msg
        finally:
            part = local + ".part"
            if os.path.exists(part):
                try:
                    os.remove(part)
                except OSError:
                    pass
            # 失败后清理本地残留（成功的已在上面清过）
            if not keep and self.s.data["files"].get(key, {}).get("status") != "done":
                shutil.rmtree(os.path.dirname(local), ignore_errors=True)

    # ------------------------------------------------------------------
    # 批量：并发搬运
    # ------------------------------------------------------------------
    def run_batch(self, items, remote_base, keep=False, start_at=1, stop_at=0):
        todo = [it for it in items]
        if stop_at:
            todo = todo[:stop_at]
        if start_at > 1:
            todo = todo[start_at - 1:]
        total = len(todo)
        self.log(f"开始搬运 {total} 个文件 → 百度网盘 /apps/bdpan/{remote_base}  "
                 f"(并发 {self.workers})")
        t0 = time.time()
        try:
            with ThreadPoolExecutor(max_workers=self.workers) as ex:
                futs = {ex.submit(self.transfer_one, it, remote_base, keep): it for it in todo}
                for n, fut in enumerate(as_completed(futs), 1):
                    try:
                        fut.result()
                    except Exception as e:  # 兜底，不让单点异常中断整批
                        it = futs[fut]
                        self.s.mark(it["key"], "failed", error=f"未捕获异常: {e}")
                        self.counter["fail"] += 1
                        self.log(f"  ✗ {it['key']} 未捕获异常: {e}")
                    if n % 10 == 0 or n == total:
                        el = time.time() - t0
                        rate = self.counter["bytes"] / el if el else 0
                        self.log(f"[进度 {n}/{total}] 成功{self.counter['ok']} "
                                 f"失败{self.counter['fail']} 跳过{self.counter['skip']} "
                                 f"均速{human(rate)}/s")
        except KeyboardInterrupt:
            self.log("\n已中断，进度已保存。重跑同一命令可续传。")
            raise
        return self.counter

    # ------------------------------------------------------------------
    # 纯下载阶段（stage 模式）
    # ------------------------------------------------------------------
    def stage_all(self, items):
        ok = 0
        for n, it in enumerate(items, 1):
            local = self._local_path(it["key"], it["fid"])
            if os.path.exists(local) and os.path.getsize(local) == it.get("size"):
                self.log(f"  = {it['key']} 已在本地，跳过下载")
                ok += 1
                continue
            try:
                self.log(f"  ↓ [{n}/{len(items)}] {it['key']} ({human(it.get('size'))})")
                self.q.download_file(it["fid"], local, size_hint=it.get("size") or 0)
                ok += 1
            except (QuarkError, OSError) as e:
                self.log(f"  ✗ {it['key']} 下载失败: {e}")
        return ok
