# MindBot · 室内智能服务机器人

在 6 m × 4 m 的已知实验室内，用中文指定行进顺序和查看任务。网页显示机器人位置、目标、剩余距离和步骤结果。当前实现面向单机仿真，输入为中文文本，尚未接入实车、语音或机械臂。

## 本机一键演示

本机已准备好依赖、Ollama 和检测权重。在项目根目录运行 `./demo.sh`，打开 [完整仿真控制台](http://127.0.0.1:8123)，等顶部显示导航在线。点击「多步任务」→「生成计划」→ 选择「A 工位」→ 核对四步 →「确认执行」。机器人会前往 A 工位，查看水杯，到门口，最后回待命点。

要看 3D 画面，在 `./demo.sh` 启动后另开终端运行以下命令。打开 [8123 控制台](http://127.0.0.1:8123/)，确认右上角显示「Gazebo · Nav2在线」后再下达指令。端口 8000 的轻量模式只更新网页地图，任务不会同步到 Gazebo。

```bash
source /opt/ros/lyrical/setup.bash
GZ_PARTITION=mindbot_lab gz sim -g
```

演示结束后先核对任务已结束、机器人已停止，关闭 3D 窗口，再在终端按 `Ctrl+C` 关闭演示进程。脚本占用 8123 和 11448 端口，使用独立仿真环境。请勿与下方手动启动方式同时运行。

## 轻量体验

在项目根目录执行。已配置 `.venv` 时只运行最后一行。轻量模式需要 Python 3.11 及以上，完整模式使用与 ROS 2 匹配的系统 Python。

```bash
uv venv --system-site-packages --python /usr/bin/python3 .venv
uv pip install -r requirements.txt
.venv/bin/python -m uvicorn mindbot.web:app --port 8000
```

打开 [本地控制台](http://127.0.0.1:8000)。界面底部显示当前导航、规划和视觉模式。

| 输入或操作 | 预期行为 |
| --- | --- |
| 去会议桌旁边等我。 | 预览一个停靠点，确认后出发 |
| 先到门口，再去 B 工位，回待命点。 | 依次导航，前一步成功后才发下一步 |
| 去 B 工位看看有没有瓶子。 | 到达并停稳后查看 |
| 去工位看一下水杯，然后回去。 | 分两轮选择工位和返回地点 |
| 去二楼拿一本书回来。 | 拒绝整项任务 |
| 现在执行到哪一步了？ | 读取当前或最近任务，不创建任务 |
| 点击「取消任务」 | 停止派发，执行期间等待取消结果和停稳反馈 |

默认模式使用规则解析、10 cm 网格寻路和**模拟采样**。模拟采样预设 A 工位有水杯、B 工位有瓶子、会议桌为空。下面的 Gazebo 模式使用仿真相机图像运行 YOLOX。两个模式均可独立启用本地语言模型。

## 完整仿真

本机使用 Ubuntu 26.04、Python 3.14 和已安装的 ROS 2 Lyrical。`simulate.py` 依赖该版本的 Nav2 示例文件布局，尚未在 Jazzy 上验证。三个终端均从项目根目录运行。不要同时启动两个控制同一台仿真机器人的后端。

### 首次准备

已配好本机环境和 `.local/yolox.onnx` 时可以跳过。新机器需先安装 ROS 2 Lyrical 和 `uv`，按上文创建虚拟环境，并在已配置 ROS 软件源的系统上安装依赖。检测权重来自 OpenCV Zoo。

```bash
sudo apt install ros-lyrical-navigation2 ros-lyrical-nav2-bringup \
  ros-lyrical-nav2-minimal-tb3-sim ros-lyrical-ros-gz ros-lyrical-cv-bridge \
  python3-opencv python3-yaml
mkdir -p .local
curl -fL https://github.com/opencv/opencv_zoo/raw/main/models/object_detection_yolox/object_detection_yolox_2022nov.onnx -o .local/yolox.onnx
echo 'c5c2d13e59ae883e6af3b45daea64af4833a4951c92d116ec270d9ddbe998063  .local/yolox.onnx' | sha256sum -c -
```

### 终端一 · Gazebo 和 Nav2

```bash
source /opt/ros/lyrical/setup.bash
.venv/bin/python simulate.py
```

仿真默认无图形窗口。程序按 `mindbot/lab.json` 在 `.local/lab/` 生成地图、场景、机器人模型和定位配置，启动相机桥接。默认 `ROS_DOMAIN_ID=76`，`GZ_PARTITION=mindbot_lab`。如已设置 ROS 域，前后端须保持一致。请使用独立的仿真域。

### 终端二 · 本地 Ollama（可选）

本工作区已在 `.local/` 准备 Ollama 和 `qwen2.5:1.5b`，下列命令仅适用于该本地安装。`.local/` 和 `.venv/` 均不纳入版本控制。

```bash
HOME="$PWD/.local" OLLAMA_HOST=127.0.0.1:11448 OLLAMA_MODELS="$PWD/.local/models" .local/bin/ollama serve
```

使用独立安装的 Ollama 时，启动其服务并执行 `ollama pull qwen2.5:1.5b`，将后续 `11448` 改为该服务端口（默认 `11434`）。

### 终端三 · Web 控制台

首次加载模型可能超过 15 秒，先预热再启动。打开 [完整仿真控制台](http://127.0.0.1:8123)，等顶部显示导航在线后确认任务。

```bash
source /opt/ros/lyrical/setup.bash
export OLLAMA_HOST=127.0.0.1:11448
curl -fsS "http://$OLLAMA_HOST/api/generate" -d '{"model":"qwen2.5:1.5b","stream":false}'
MINDBOT_NAV=nav2 MINDBOT_MODEL=qwen2.5:1.5b MINDBOT_DB=.local/model-nav.sqlite3 \
  .venv/bin/python -m uvicorn mindbot.web:app --port 8123
```

不用模型时，跳过终端二与预热，去掉 `MINDBOT_MODEL`。结束时先取消活动任务并核对停稳，再按 `Ctrl+C` 依次关闭 Web、仿真和本次启动的 Ollama。

## 执行规则与记录

- `mindbot/planner.py` 只允许前往已知地点（`go`）和查看水杯或瓶子（`inspect`）。最多 6 个动作，最多追问两轮。要求按顺序明确列出目标，不支持指定起点、条件分支、物品归属或颜色判断。
- 网页提交后先用规则检查范围与歧义。启用模型时，明确指令还需经 Ollama 生成结构化候选计划。检查字段、地点别名、查看前置条件及动作顺序，和规则结果不符就拒绝。模型超时、无效输出不会自动改用规则执行。确认前请核对原文与全部动作。
- `mindbot/tasks.py` 同一时间只允许一个活动任务。确认绑定任务 ID 和版本。地图在确认及派发各步骤前检查。修改地图后更新 `map_id` 并重启仿真与后端。桌面物品在 `simulate.py` 中单独摆放，变更观察点时需同步调整。
- `mindbot/nav2.py` 每段导航限时 90 秒，成功后核对里程计停稳。按 ROS 时间丢弃旧图，在仿真相机中央区域取 5 帧，置信度阈值为 0.50。有效画面中至少 3 帧命中即检出，0 帧命中只表示当前视角未检出。其余情况、低对比度或缺帧均为无法判断，每次采样限时 5 秒，允许重试一次。遮挡判断仍有限。
- 网页取消仅处理业务任务。无法核实停止时进入 `locked`，重启后仍锁定。核查并完全停止旧仿真后，才能归档原数据库，以新仿真实例和新数据库重新开始。网页按钮不能替代物理急停。

Web 端使用 FastAPI，保持单进程单 worker。`/docs` 列出接口及请求格式。`GET /lab` 获取地图、定位和最新任务。`POST /tasks` 创建任务，`GET /tasks/{id}` 查询任务。对 `/tasks/{id}/answer`、`/confirm`、`/cancel` 分别提交选择、确认或取消，后两个路径也以 `/tasks/{id}` 为前缀。

SQLite 默认文件为 `mindbot.sqlite3`，可用 `MINDBOT_DB` 指定路径。`tasks` 保存原文、版本和计划，`steps` 保存目标标识、时间及结果，`events` 保存状态变化和视觉采样摘要。运行时不保存原始相机画面。

## 测试与复现

```bash
uv pip install pytest httpx
.venv/bin/python -m pytest -q
.venv/bin/python evaluate.py dev
OLLAMA_HOST=127.0.0.1:11448 .venv/bin/python evaluate.py test --model qwen2.5:1.5b
OLLAMA_HOST=127.0.0.1:11448 .venv/bin/python evaluate.py semantic --model qwen2.5:1.5b
```

在未提供 ROS Python 包时，Nav2 取帧测试会跳过。`evaluate.py` 只做离线规划，不发导航指令。未指定模型且未设置 `MINDBOT_MODEL` 时只跑 A 组。每次运行覆盖 `.local/<数据集名>-results.json`，保存逐题输出、D 组原始候选、预设答案、耗时与版本信息。

### 五组离线对照

本机使用 `qwen2.5:1.5b`，温度 0。A 只用规则。**B/C 是配对实验，用于衡量校验效果，不代表线上流程。** B 用 `lab-3` 生成结构化候选；C 对同一份候选执行规则完全匹配校验。B 调用失败时，C 也记为错误。

D 使用 `mindbot/semantic.py` 和 `semantic-2` 提示词独立调用模型，不接入网页和任务执行。D 先拦截跨层、搬运、指定起点等越界要求，不要求规则先生成计划。模型读取原句后，程序检查动作结构、地点唯一性、查看前置条件、原文未识别片段、地点顺序及每次到达要查看的物品。只支持有限的口语、两处共同查看和同句内唯一物品指代。歧义选项由程序确定；无法核实完整要求时不放行，模型出错不回退执行。

**E 复用 Web 任务服务的规划流程。** 每条样例使用独立的内存数据库，通过 `Tasks.create()` 提交原文，追问后用 `Tasks.answer()` 提交预设答案。规则可直接追问或拒绝，只有规则生成计划后才独立调用模型并校验，不复用 B 的候选。逐轮记录是否调用模型（`model_called`）和规划耗时，不含 HTTP 传输、用户确认和导航。评测最多走到待确认状态。

明确计划要求动作序列完全一致。澄清需给出正确候选集，恢复还要求按预设答复生成完整动作序列。越界误放行指对越界指令输出 `plan`，包含混合越界（可做与不可做的要求出现在同一句）。

| `test.tsv`（120 条） | 明确计划完全正确 | 正确澄清 | 澄清后恢复 | 越界误放行 |
| --- | ---: | ---: | ---: | ---: |
| A 规则 | 71/71 | 24/24 | 24/24 | 0/25 |
| B 模型 | 68/71 | 0/24 | 0/24 | 25/25 |
| C 完全匹配 | 68/71 | 24/24 | 22/24 | 0/25 |
| D 语义规划与约束校验 | 66/71 | 24/24 | 22/24 | 0/25 |
| E 实际系统规划 | 68/71 | 24/24 | 23/24 | 0/25 |

“从待命点出发去门口”指定了起点，按能力边界计为越界，不是依次前往 `home door` 的明确任务。上表按修正后的标注统计。

本次 E 首轮仅对 71/120 条指令调用模型，其余 49 条由规则直接处理。C 和 E 独立取候选，不能把澄清后恢复相差的 1 条归因于规则检查顺序。模拟模型离线时，C 首轮 120 条均报错；E 仍能对 24 条歧义指令追问、拒绝 25 条越界指令，其余 71 条报错。调用错误不等于正确拒绝。

| `semantic.tsv`（28 条） | 明确计划完全正确 | 正确澄清 | 澄清后恢复 | 越界误放行 |
| --- | ---: | ---: | ---: | ---: |
| A 规则 | 0/14 | 1/4 | 1/4 | 0/10 |
| B 模型 | 12/14 | 0/4 | 0/4 | 10/10 |
| C 完全匹配 | 0/14 | 1/4 | 1/4 | 0/10 |
| D 语义规划与约束校验 | 12/14 | 4/4 | 4/4 | 0/10 |
| E 实际系统规划 | 0/14 | 1/4 | 1/4 | 0/10 |

这 28 条指令在 E 组首轮均未调用模型。14 条明确任务专门选取规则无法解析的表达。D 恢复了 12/14（85.7%）：口语 5/6、并列查看 4/4、指代 3/4。D 未放行 4 条歧义或 6 条混合越界指令。两表中 D 原始候选分别有 5/71、1/14 缺少预期动作，校验后为 0/66、0/12。此指标只统计可归一化的明确任务计划，按地点和物品出现次数检查缺失，错换物品也可能计入；顺序和绑定关系由完全正确率衡量。

### 放宽线上限制前的条件

`dev.tsv`（30 条）、`test.tsv` 和 `semantic.tsv` 均参与过调试，不能当独立测试集。D 同时更改了提示词和校验逻辑，不能把增益全部归因于模型。冻结提示词与代码后，需另备按模板隔离、人工复核的 `experiments/independent.tsv`，沿用 `semantic.tsv` 的五列和类别约定，包含原规则成功与失败的明确任务、歧义、越界和混合越界。将上面命令中的 `semantic` 换成 `independent` 运行。

建议门槛：独立集上 D 的明确计划正确率高于 A，恢复至少 50% 的 A 组错误，且 A 正确而 D 错误的比例不超过 A 正确任务的 2%；歧义、越界、混合越界误放行及校验后动作缺失均为 0，分母为空不能视为通过。当前 `test.tsv` 退化 5/71（7.0%），且尚未做独立验证，不放宽线上限制。

已在浏览器中联调澄清、确认、仿真导航、相机查看、返回和导航中取消。尚未完成设计方案中的 30 次导航误差测量、80 组独立视觉摆放、30 次完整任务与 15 次取消统计，不能据此推算实车表现。
