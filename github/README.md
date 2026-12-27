# 把源码放到 GitHub

机主 2026-12-27 要求：更新全部源码，让 GitHub 自动构建，发布刷系统工具，重写 README。

| 文件 | 用途 |
|---|---|
| `export.py` | 挑出可以公开的文件，把私人内容换成占位符，写进一份仓库副本。发现私人内容就一个文件都不写 |
| `left_out.py` | 哪些留在本机，以及原因 |
| `repo/` | 只属于仓库的文件：README、自动构建、发布说明 |
| `ci/programs.py` | 在 GitHub 上编译 x86run 和设备管理软件 |

`build/private-words.txt` 是另外要查的私人词，一行一个，只留在本机，没有它脚本不运行。

更新的步骤：

1. 克隆派生仓库，从原仓库的 `main` 建一个新分支。
2. `python3 -B github/export.py 仓库副本`
3. 提交前再看一遍 `git diff --cached`，推送，等自动构建通过，再开合并请求。
4. 发布：推送 `v` 开头的标签。哪个仓库收到标签，就发布在哪个仓库。

2026-12-27 的结果：合并请求 https://github.com/XiaoMeow-1145/Mocha-UEFI/pull/4 ，版本 `v0.1.0` 发布在派生仓库。
