#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""自测：不联网、不依赖真实账号，用假客户端跑通 规划→下载→上传→断点续跑 链路。"""
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

from transfer import State, Transfer, safe_rel, safe_name, norm, human


class FakeQuark:
    def __init__(self, tree):
        self.tree = tree
        self.downloaded = []
        self.fail_once = set()

    def walk(self, fid="0", prefix=""):
        return list(self.tree)

    def download_file(self, fid, local_path, size_hint=0, **kw):
        if fid in self.fail_once:
            self.fail_once.discard(fid)
            raise RuntimeError("模拟下载失败")
        os.makedirs(os.path.dirname(local_path), exist_ok=True)
        with open(local_path, "wb") as f:
            f.write(b"x" * (size_hint or 10))
        self.downloaded.append(fid)
        return size_hint or 10


class FakeBdpan:
    def __init__(self):
        self.dirs = set()
        self.uploaded = {}
        self.ls_result = {}

    def ensure_dir(self, p):
        self.dirs.add(p)

    def ls(self, path="", **kw):
        return self.ls_result.get(path, [])

    def upload(self, local, remote, overwrite=False):
        assert os.path.isfile(local), f"上传前本地文件不存在: {local}"
        assert not remote.endswith("/")
        self.uploaded[remote] = os.path.getsize(local)
        return {"ok": True, "saved_path": remote, "error": None, "raw": {}}


FAKE_BDPAN = r'''# -*- coding: utf-8 -*-
import json, sys
a = sys.argv[1:]
cmd = a[0] if a else ""
if cmd == "whoami":
    print(json.dumps({"authenticated": True, "has_valid_token": True, "vip_type": 1}))
elif cmd == "version":
    print(json.dumps({"code": 0, "data": {"version": "3.9.0"}}))
elif cmd == "quota":
    print(json.dumps({"code": 0, "data": {"total_display": "2.00 TiB",
                                          "free_display": "768.00 GiB"}}))
elif cmd == "ls":
    print(json.dumps([{"name": "第01集.mkv", "isdir": False},
                      {"name": "花絮", "isdir": True}]))
elif cmd == "mkdir":
    print(json.dumps({"code": 0, "data": {"path": a[1]}}))
elif cmd == "upload":
    if a[1].endswith("/"):
        print(json.dumps({"code": 1, "error": "远端路径不能以 / 结尾"}))
    elif "bad" in a[2]:
        print(json.dumps({"code": 1, "error": "服务端拒绝：文件名非法", "data": None}))
    else:
        print(json.dumps({"code": 0, "error": "",
                          "data": {"saved_path": a[2], "action": "created",
                                   "requested_path": a[2]}}))
else:
    print(json.dumps({"code": 1, "error": "unknown cmd"}))
'''


def test_bdpan_parsing(tmp):
    """用假 bdpan 可执行文件验证 CLI 封装与 JSON 判定契约。"""
    from bdpan_client import BdpanClient, BdpanError
    fake = os.path.join(tmp, "fake_bdpan.py")
    with open(fake, "w", encoding="utf-8") as f:
        f.write(FAKE_BDPAN)

    b = BdpanClient(binary=fake)
    assert b.version() == "3.9.0", b.version()
    assert b.whoami()["ok"] is True
    assert len(b.ls("测试剧")) == 2
    assert b.ensure_dir("测试剧/花絮") is True
    assert b.quota()["free_display"] == "768.00 GiB"

    f1 = os.path.join(tmp, "a.bin")
    with open(f1, "wb") as f:
        f.write(b"hello")
    r = b.upload(f1, "测试剧/a.bin")
    assert r["ok"] and r["saved_path"] == "测试剧/a.bin", r

    # 失败必须被识别（code!=0 且没有 saved_path）
    r2 = b.upload(f1, "测试剧/bad.bin")
    assert not r2["ok"] and "非法" in (r2["error"] or ""), r2

    # 远端路径以 / 结尾必须本地拦截
    try:
        b.upload(f1, "测试剧/")
        raise AssertionError("应以 / 结尾时抛错")
    except BdpanError as e:
        assert "不能以 / 结尾" in str(e)

    # 未登录必须给出明确指引
    with open(fake, "w", encoding="utf-8") as f:
        f.write('import json,sys\nprint(json.dumps({"authenticated":False,"has_valid_token":False}))\n')
    try:
        b.require_login()
        raise AssertionError("未登录应抛错")
    except BdpanError as e:
        assert "login.sh" in str(e)
    print("bdpan 封装测试通过")


def run():
    tmp = tempfile.mkdtemp(prefix="q2bd_test_")
    tree = [
        {"rel": "第01集.mkv", "fid": "F1", "size": 100, "dir": False},
        {"rel": "第02集.mkv", "fid": "F2", "size": 200, "dir": False},
        {"rel": "花絮/预告.mp4", "fid": "F3", "size": 50, "dir": False},
        {"rel": '含 非法:字符?.txt', "fid": "F4", "size": 30, "dir": False},
    ]
    q, b = FakeQuark(tree), FakeBdpan()
    st = State(os.path.join(tmp, "state.json"))
    tr = Transfer(q, b, st, workers=2, stage_dir=os.path.join(tmp, "tmp"))

    items = tr.plan("0", "测试剧")
    assert len(items) == 4
    for it in items:
        it["key"] = it["rel"]

    print("\n--- 第一轮（F2 首次失败）---")
    q.fail_once = {"F2"}
    tr.run_batch(items, "测试剧")
    assert tr.counter["ok"] == 3, tr.counter
    assert tr.counter["fail"] == 1, tr.counter
    assert st.is_done("第01集.mkv")
    assert not st.is_done("第02集.mkv")
    left = [d for d in os.listdir(os.path.join(tmp, "tmp"))] if os.path.isdir(os.path.join(tmp, "tmp")) else []
    assert not left, f"成功后本地暂存应清空，残留 {left}"
    print("本地暂存清理检查通过")

    print("\n--- 第二轮（续跑，只应处理 F2）---")
    before = len(q.downloaded)
    pending = [it for it in items if not st.is_done(it["key"])]
    assert len(pending) == 1, pending
    st2 = State(os.path.join(tmp, "state.json"))  # 重新加载，验证落盘
    tr2 = Transfer(q, b, st2, workers=1, stage_dir=os.path.join(tmp, "tmp"))
    tr2.run_batch(pending, "测试剧")
    assert tr2.counter["ok"] == 1
    assert len(q.downloaded) == before + 1

    print("\n--- 远端已存在时跳过 ---")
    b.ls_result["测试剧"] = [{"name": "第01集.mkv"}]
    st3 = State(os.path.join(tmp, "state.json2"))
    tr3 = Transfer(q, b, st3, workers=1, stage_dir=os.path.join(tmp, "tmp3"),
                   exists_policy="skip")
    tr3.transfer_one({"key": "第01集.mkv", "fid": "F1", "size": 100}, "测试剧")
    assert tr3.counter["skip"] == 1 and tr3.counter["ok"] == 0, tr3.counter

    print("\n上传清单:")
    for k, v in b.uploaded.items():
        print(f"  {k} <- {v}B")
    print("\n远端目录创建:", sorted(b.dirs))
    print("\n文件名清洗:", repr(safe_rel('a/b/含 非法:字符?.txt')))

    print("\n--- bdpan CLI 封装契约 ---")
    test_bdpan_parsing(tmp)

    print("\n汇总:", st.summary())
    print("\n✅ 全部断言通过")
    return 0


if __name__ == "__main__":
    sys.exit(run())
