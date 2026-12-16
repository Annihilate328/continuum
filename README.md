# 实验项目工作流 · experiment-workflow

一个中文 Codex Skill，用于算法竞赛、科研实验与工程优化。它围绕一次具体选择组织工作，帮助你判断下一轮实验是否值得跑、哪些结果足以采纳、接手时该从哪里继续。

[Skill 入口](skills/experiment-workflow/SKILL.md) · [工作流手册](skills/experiment-workflow/references/WORKFLOW.md) · [一页任务单](skills/experiment-workflow/assets/TASK.md) · [模拟场景](tests/cases/requests.md)

## 直接开始

将仓库克隆到本机即可按路径使用，无需全局安装。在目标项目里打开 Codex，把下面的路径换成实际路径。如果已经把便携包解压到项目旁，直接指向解压目录里的 `SKILL.md`。

> 请按 `E:/experiment-workflow/skills/experiment-workflow/SKILL.md` 处理当前项目。先读现有需求、代码和最近结果，复用已有记录。用一张任务单写明待决问题、主指标、必过条件及来源、对照和停止条件。没有基线就先跑通最简对照。先做授权范围内最能改变决定的低成本验证，核对改动是否实际生效，再给出保留版本、证据入口、结论边界和下一步。未授权的付费、外发和清理先不执行。

如果只需判断，直接在对话里填任务单。多轮协作时再用[项目主页](skills/experiment-workflow/assets/PROJECT.md)维护共用约定和当前状态。发布或验收时用[交付单](skills/experiment-workflow/assets/DELIVERY.md)区分实测、发送、接收、回读与复现。

## 选对第一步

| 眼下的难题 | 先判断什么 | 可能的决定 |
|---|---|---|
| 竞赛云机快到期，结果还差一轮 | 查原作业，扣除回收、释放和风险余量后还能否补齐 | 最迟启动点已过就保全已有结果，保留已验收版 |
| 科研候选在验证集上更好 | 独立样本是否跨集合，验证集是否参与调参 | 只报告探索结果，冻结方案后用独立数据复核 |
| 局部更快，端到端更慢 | 真实请求是否命中，正式结果是否触发预先约定的否决条件 | 关闭这版候选，保留诊断发现，写明重开依据 |

## 本地工具

模板可以手填。需要自动创建记录或校验制品时，在仓库根目录使用 Python 3.9 及以上版本，只需标准库。将 `../my-project` 换成已有项目目录。

```sh
python -B skills/experiment-workflow/scripts/workflow.py task ../my-project T01 "是否值得替换当前方案"
```

这条命令只创建 `records/T01.md`，已有同名文件会保留。其他命令见[手册第八节](skills/experiment-workflow/references/WORKFLOW.md)。

## 维护与打包

修改 `skills/experiment-workflow/` 后，在仓库根目录执行以下命令。

```sh
python -B -m unittest discover -s tests
python -B tools/package.py
```

第一条在临时目录验证脚本和打包行为。第二条生成 `dist/experiment-workflow.zip`，输出字节数和 SHA-256。压缩包只包含 Skill 入口、界面元数据、手册、三份模板和本地脚本。新增运行必需的文件时同步检查打包清单。

行为复测时，给新的会话提供 Skill 路径、[一个模拟请求](tests/cases/requests.md)和对应 CSV，保留[判断依据](tests/cases/expected.md)用于事后复核。解压后可用 `python -B tests/test_workflow.py <解压后的技能目录>` 对便携版单独跑命令行测试。
