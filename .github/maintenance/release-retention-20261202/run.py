"""One-time, explicitly approved Release cleanup; never changes Git refs."""
import hashlib
import json
import os
from pathlib import Path
import sys
import urllib.request

REPOSITORY = "Fovercon/sdd-workbench"
BRANCH = "refs/heads/codex/release-retention-20261202"
MESSAGE = "admin: apply approved release retention (2026-12-02)"
DELETE = {
    "v0.6.2": 456541298,
    "v0.6.1": 455205965,
    "v0.4.0": 423659839,
    "v0.3.0": 423476606,
    "v0.2.1": 423376128,
    "v0.2.0": 423339088,
    "v0.1.1": 423306956,
    "v0.1.0": 423273226,
}
KEEP = {"v0.6.4", "v0.6.3", "v0.6.0", "v0.5.0"}
LATEST_ID = 464788818
NOTE = """## 版本保留说明（2026-12-02）

本次整理后，发布区保留当前版本 **v0.6.4**，以及三个核心旧版：

- **v0.6.3**：最近回滚点，也是当前下载与来源验证示例使用的版本。
- **v0.6.0**：0.6 系列功能里程碑。
- **v0.5.0**：上一条次版本线及评测基点。

已清理 v0.6.2、v0.6.1、v0.4.0、v0.3.0、v0.2.1、v0.2.0、v0.1.1、v0.1.0 的 Release 及其预构建附件；原发布说明与全部 27 个附件已离线归档并核验校验和。

全部 Git 标签、提交历史和 CHANGELOG 保留，可继续从 Tags 获取历史源码并复现依赖标签的测试。已清理版本的旧安装包、校验和与构建证明附件下载链接将失效；请优先使用当前版本或以上保留版本。
"""


def shape(release):
    return {
        "id": release["id"],
        "tag_name": release["tag_name"],
        "name": release["name"],
        "draft": release["draft"],
        "prerelease": release["prerelease"],
        "immutable": release.get("immutable", False),
        "body_sha256": hashlib.sha256((release["body"] or "").encode()).hexdigest(),
        "assets": sorted(
            [{"id": a["id"], "name": a["name"], "size": a["size"], "digest": a.get("digest")}
             for a in release["assets"]],
            key=lambda a: a["id"],
        ),
    }


def api(path, method="GET", data=None):
    # Restrict every write to the approved Release endpoints and body field.
    if method == "DELETE":
        assert path in {f"/releases/{rid}" for rid in DELETE.values()}
        assert data is None
    elif method == "PATCH":
        assert path == f"/releases/{LATEST_ID}" and set(data) == {"body"}
    else:
        assert method == "GET" and data is None
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "sdd-release-retention",
               "X-GitHub-Api-Version": "2022-11-28"}
    token = os.environ.get("GH_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if data is not None:
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(
        f"https://api.github.com/repos/{REPOSITORY}{path}", headers=headers,
        data=None if data is None else json.dumps(data).encode(), method=method,
    )
    with urllib.request.urlopen(request, timeout=45) as response:
        if method == "DELETE":
            assert response.status == 204
            return None
        return json.load(response)


def tag_refs():
    return {x["ref"]: x["object"]["sha"] for x in api("/git/matching-refs/tags/")}


def inventory():
    releases = api("/releases?per_page=100")
    result = {x["tag_name"]: shape(x) for x in releases}
    assert len(result) == len(releases), "Duplicate Release tag names"
    return result


def main():
    assert sys.argv[1:] in (["--check"], ["--execute"])
    expected = json.loads(Path(__file__).with_name("expected.json").read_text())
    assert expected["repository"] == REPOSITORY
    assert set(expected["releases"]) == KEEP | DELETE.keys()
    assert {tag: expected["releases"][tag]["id"] for tag in DELETE} == DELETE
    assert expected["releases"]["v0.6.4"]["id"] == LATEST_ID
    assert len(expected["tag_refs"]) == 12
    assert all(not x["immutable"] for x in expected["releases"].values())

    if sys.argv[1] == "--execute":
        assert os.environ.get("GITHUB_REPOSITORY") == REPOSITORY
        assert os.environ.get("GITHUB_REF") == BRANCH
        assert os.environ.get("GITHUB_EVENT_NAME") == "push"
        assert os.environ.get("GITHUB_ACTOR") == "Fovercon"
        assert os.environ.get("GH_TOKEN")
        event = json.loads(Path(os.environ["GITHUB_EVENT_PATH"]).read_text())
        assert event["head_commit"]["message"] == MESSAGE

    # No mutation until the entire approved snapshot is confirmed unchanged.
    assert inventory() == expected["releases"], "Release metadata or assets changed; stop"
    assert tag_refs() == expected["tag_refs"], "Git tags changed; stop"
    assert api("/releases/latest")["id"] == LATEST_ID
    latest = api(f"/releases/{LATEST_ID}")
    assert latest["body"] == expected["latest_body"]
    print("Preflight passed: 12 Releases, 12 exact Git tag refs, retained assets unchanged", flush=True)
    if sys.argv[1] == "--check":
        return

    for tag, rid in DELETE.items():
        assert shape(api(f"/releases/{rid}")) == expected["releases"][tag]
        api(f"/releases/{rid}", method="DELETE")
        print(f"::notice title=Release cleanup::Deleted {tag} Release {rid}; Git tag kept", flush=True)

    assert inventory() == {tag: expected["releases"][tag] for tag in KEEP}
    assert tag_refs() == expected["tag_refs"]
    # Preserve original notes; refuse to overwrite any concurrent edit.
    latest = api(f"/releases/{LATEST_ID}")
    assert shape(latest) == expected["releases"]["v0.6.4"]
    assert latest["body"] == expected["latest_body"]
    body = latest["body"] + "\n" + NOTE
    api(f"/releases/{LATEST_ID}", method="PATCH", data={"body": body})

    final = inventory()
    wanted = {tag: dict(expected["releases"][tag]) for tag in KEEP}
    wanted["v0.6.4"]["body_sha256"] = hashlib.sha256(body.encode()).hexdigest()
    assert final == wanted, "Final retained Release state differs"
    assert tag_refs() == expected["tag_refs"], "Final tag refs differ"
    assert api("/releases/latest")["id"] == LATEST_ID
    assert api(f"/releases/{LATEST_ID}")["body"] == body
    print("::notice title=Retention verified::Exactly 4 Releases remain; all 12 tag refs and retained assets unchanged; latest notes updated", flush=True)
    Path(os.environ["GITHUB_STEP_SUMMARY"]).write_text(
        "Kept v0.6.4, v0.6.3, v0.6.0, v0.5.0. Deleted only the eight approved Release records and their uploaded assets. "
        "All 12 Git tag object identities and retained assets are unchanged. Appended the Chinese retention note to v0.6.4.\n"
    )


if __name__ == "__main__":
    main()
