# -*- coding: utf-8 -*-
"""只读预演：列出转存文件夹内会被 clean_ads 判为广告的文件，不做任何删除"""
import json
import os

from xunlei_transfer import XunleiTransfer, AD_EXTENSIONS

HERE = os.path.dirname(os.path.abspath(__file__))
NAME = "AI短剧入门教程"
OUT = os.path.join(HERE, "xunlei_ads_preview.json")


def files(x, parent_id):
    d = x._api_get("/drive/v1/files", {
        "parent_id": parent_id, "usage": "DISPLAY", "limit": "200",
        "thumbnail_size": "SIZE_SMALL",
        "filters": json.dumps({"phase": {"eq": "PHASE_TYPE_COMPLETE"},
                               "trashed": {"eq": False}}),
    })
    if not isinstance(d, dict):
        return []
    return [{"id": f.get("id"), "name": f.get("name"),
             "kind": f.get("kind"), "size": f.get("size")}
            for f in (d.get("files") or [])]


def main():
    x = XunleiTransfer()
    x.start(headless=True)
    x.check_login(navigate=True)
    root = files(x, "")
    folder = next((f for f in root if f["name"] == NAME), None)
    if not folder:
        print("根目录未找到", NAME)
        x.close()
        return 1

    all_items = []

    def walk(fid, path, depth):
        if depth > 3:
            return
        for f in files(x, fid):
            p = path + "/" + (f["name"] or "")
            is_dir = "folder" in (f["kind"] or "")
            all_items.append({"path": p, "is_dir": is_dir, "size": f["size"]})
            if is_dir:
                walk(f["id"], p, depth + 1)

    walk(folder["id"], NAME, 0)
    ads = [i for i in all_items
           if not i["is_dir"]
           and os.path.splitext(i["path"])[1].lower() in AD_EXTENSIONS]
    rep = {"folder": NAME, "total_items": len(all_items),
           "total_folders": sum(1 for i in all_items if i["is_dir"]),
           "total_files": sum(1 for i in all_items if not i["is_dir"]),
           "would_delete_count": len(ads),
           "would_delete": [a["path"] for a in ads],
           "all_items": [i["path"] for i in all_items]}
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(rep, f, ensure_ascii=False, indent=2)

    print("转存文件夹共 %d 项（文件夹 %d / 文件 %d）" %
          (rep["total_items"], rep["total_folders"], rep["total_files"]))
    print("按当前广告口径会被删除：%d 个" % len(ads))
    for p in ads[:60]:
        print("   -", p)
    print("\n全部条目（前 40）：")
    for p in rep["all_items"][:40]:
        print("   ", p)
    print("\n报告:", OUT)
    x.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
