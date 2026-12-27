# C 模块说明：接收、存储、查询与分析

负责人：C。交接对象：B（数据处理端界面）与 A（联调）。

所有测量时间都是**不带时区**的 ISO 8601 本地时间，例如 `2014-02-13T06:20:00`。查询和分析的时间区间都是**含起始、不含结束**的 `[start, end)`。时间范围没有数据时不会抛出异常，而是由返回值或 `status` 表示。

## 1. 代码与职责

| 文件 | 内容 |
| --- | --- |
| [`src/processor/processing/receiver.py`](../src/processor/processing/receiver.py) | 独立 MQTT client ID、订阅三个主题、解析单条读数、保存到 SQLite、连接状态与错误回调 |
| [`src/processor/processing/storage.py`](../src/processor/processing/storage.py) | SQLite 建表、按「类型＋测量时间」去重、历史与最新读数查询 |
| [`src/processor/processing/forecast.py`](../src/processor/processing/forecast.py) | 温度预测、真实值与预测值对齐、MAE 与有效点数 |
| [`src/processor/processing/correlation.py`](../src/processor/processing/correlation.py) | 同一测量时间的温湿度配对、样本数、Pearson 相关系数 |
| [`tests/`](../tests) | 61 项默认标准库 `unittest` 测试，另有 1 项可选的真实 Mosquitto 整合测试（默认跳过）；默认 MQTT 测试使用替身客户端，不需要实际 Broker |

## 2. 运行与测试

在项目根目录执行：

```powershell
$python = ".\.venv\Scripts\python.exe"
& $python -X utf8 -m unittest discover -s tests

# 先启动 Mosquitto，再启动 C 的接收端；按 Ctrl+C 停止。
& $python -X utf8 -m src.processor.processing.receiver --db .\runtime\readings.db
```

`src.processor.processing.receiver` 还支持 `--host`（默认 `127.0.0.1`）、`--port`（默认 `1883`）、`--username`、`--password`。接收端只保存**实际通过 MQTT 收到的消息**，不会自己读取 `data/` 的历史文件；演示历史查询前，需要先让 A 的发布端回放数据。

另有可选的 **真实 Mosquitto 整合测试**（默认跳过；需要先启动测试用 Broker）：

```powershell
$env:IOT_TEST_MQTT = "1"
& $python -X utf8 -m unittest tests.test_mosquitto_integration -v
```

该测试会调用 A 的 `python -m src.publisher --cli --mode sample` 回放三条样例，检查 C 的 `MQTTReceiver` 实际收到、入库、去重以及重新打开 `ReadingStore` 后仍可查询。请只对测试 Broker 和测试数据库执行。

默认数据库是 `runtime/readings.db`。`ReadingStore()` 会创建可写的父目录；也可以给构造函数传入自定义数据库路径，例如 `ReadingStore(Path("D:/iot/readings.db"))`。`requirements.txt` 中的 `paho-mqtt` 需为 2.x，本项目在 2.2.0 上测试。

## 3. SQLite 存储与查询

表 `readings` 的字段是 `type`、`timestamp`、`value`，其中 `type` 只能是 `temperature`、`humidity`、`pressure`；主键是 `(type, timestamp)`，因此数据库自身也会阻止同类型同时间的重复记录。`value` 存为数字（`REAL`），时间保留为 ISO 8601 字符串。

```python
from src.processor.processing import ReadingStore

store = ReadingStore()  # 或 ReadingStore("D:/iot/readings.db")
added = store.save("2014-02-13T06:20:00", "temperature", "3.0")  # True
again = store.save("2014-02-13T06:20:00", "temperature", "99")   # False
history = store.query(
    "temperature",
    start="2014-05-26T00:00:00",
    end="2014-06-09T00:00:00",
)
```

| 方法 | 输入 | 返回 |
| --- | --- | --- |
| `save(timestamp, type, value)` | 时间、类型、数字或数字字符串 | 新增返回 `True`；同类型同时间已存在返回 `False` |
| `save_reading(Reading)` | `Reading` 对象 | 同上 |
| `save_many(readings)` | `Reading` 可迭代对象，在同一个交易写入 | 实际新增笔数 |
| `query(type, start=None, end=None)` | 类型和可选起止时间 | 按 `timestamp` 升序的列表，每项为 `{"timestamp", "type", "value"}` |
| `latest(type)` / `latest_by_type()` | 类型 / 无 | 最新一读；无数据为 `None`；后者回传三类数据的字典 |
| `count(type=None)` | 可选类型 | 总笔数或该类型笔数 |

- **重复回放**：去重只按 `(type, timestamp)`，不比较数值。已存在的时间点不会更新或覆盖，首次写入的值保留。B 如果需要判断某次回放是否新增，应查看 `save()` 的布尔返回值；MQTT 的 `on_reading` 对每一条有效消息都会触发，包括重复回放。
- **持久化**：每次写入都提交到磁盘，`ReadingStore` 本身不缓存历史；关闭后重新建立实例或重新启动程序仍可查询。每次操作独立开 SQLite 连接并设置 5 秒 busy timeout。
- **错误**：无效的类型、时间或数值抛 `ValueError`；数据库无法打开、写入或查询失败抛 `StorageError`（`RuntimeError` 的子类）。

## 4. MQTT 接收接口

接收器只订阅以下三个主题，使用 QoS 1。每条消息正文是一个 UTF-8 JSON 对象，对象只能有一个键（测量时间），值是该条读数的数字字符串；主题决定数据类型。示例：`iot/temperature` 的正文为 `{"2014-02-13T06:20:00":"3.0"}`。

| 主题 | `type` | 单位 |
| --- | --- | --- |
| `iot/temperature` | `temperature` | ℃ |
| `iot/humidity` | `humidity` | %RH |
| `iot/pressure` | `pressure` | hPa |

```python
from src.processor.processing import MQTTReceiver, ReadingStore

store = ReadingStore()
receiver = MQTTReceiver(
    store,
    host="127.0.0.1",
    port=1883,
    on_reading=lambda reading: print(reading),
    on_status=lambda state, detail: print(state, detail),
    on_error=lambda message: print("错误：", message),
)
receiver.start()   # 在背景线程连接并订阅；已经启动时返回 False
# ... B 的 Tkinter 主循环运行 ...
receiver.stop()    # 断开并停止背景线程；未启动时返回 False
```

`on_reading` 收到的字段是 `timestamp`、`type`、`value`。`on_status(state, detail)` 的 `state` 取值为 `disconnected`、`connecting`、`connected`、`reconnecting`、`error`。`on_error(message)` 收到可读的错误文字；`receiver.last_error`、`receiver.state`、`receiver.state_detail` 也可查询。

**线程约定：** 三个回调都在 MQTT 背景线程触发。B 的界面不能直接在回调里操作 Tkinter 控件，应把内容放进 `queue.Queue`，再用 `root.after(...)` 在主线程取出并更新界面；`on_reading` 回调抛异常不会中断接收。`on_reading` 只在解析和保存成功后触发。

主题不认识、JSON 不合法、UTF-8 无效、对象不是单一读数、时间为空或带时区、数值为空／非数字时，该消息不入库，并通过 `on_error` 报告；接收器会继续运行。连接失败、Broker 拒绝连接或订阅被拒也会通过状态与 `on_error` 反映。可单独使用 `parse_message(topic, payload)` 校验一帧，无效时抛 `MessageError`。

## 5. 交给 B 的两个分析接口

### 5.1 温度预测

```python
from src.processor.processing import forecast_temperature

result = forecast_temperature(
    store,
    start="2014-05-26T00:00:00",
    end="2014-06-09T00:00:00",
)
```

返回字典包含：

| 字段 | 说明 |
| --- | --- |
| `status` | `ok`、`no_data` 或 `insufficient_data` |
| `message` | 可直接显示的中文说明 |
| `points` | 每个有效点：`timestamp`、`actual`、`predicted`、`absolute_error` |
| `mae` | 平均绝对误差，单位 ℃；非 `ok` 时为 `None` |
| `unit` | `℃` |
| `valid_points` / `actual_points` / `missing_reference` | 有效比较点数 / 检验区间真实点数 / 缺少参考值的点数 |
| `method` / `method_label` | `previous_day` / `前一天同一时刻温度` |
| `analysis_start` / `analysis_end` | 检验区间 `[start, end)` |
| `reference_start` / `reference_end` | 参考值所在的前一天区间 `[start-1天, end-1天)` |
| `min_valid_points` | 达到 `ok` 所需的最少有效点数，默认 1 |

算法是**前一天同一时刻的持续性基线**：对检验时刻 `t`，只取实际已观测的 `t - 1 天` 温度作为 `predicted`。不使用 `t` 或之后的温度，也不使用其他数据类型。没有参考值的检验时刻不进入 `points`，但计入 `missing_reference`；有真实数据但有效点少于 `min_valid_points` 时，`status` 为 `insufficient_data`，`mae` 为 `None`，已配对的点仍会返回，供界面展示提示。完全没数据时 `status` 为 `no_data`。

### 5.2 温湿度关联

```python
from src.processor.processing import analyze_correlation

result = analyze_correlation(
    store,
    start="2014-05-26T00:00:00",
    end="2014-06-09T00:00:00",
)
```

返回字典包含 `status`、`message`、`coefficient`（无单位的 Pearson r，范围 -1 到 1）、`sample_count`、`points`、`skipped`、`min_pairs`、`method`（`pearson`）、`start`、`end`。每个 `points` 项为 `{"timestamp", "temperature", "humidity"}`，按时间升序。`skipped` 为 `{"temperature_only": 数量, "humidity_only": 数量}`：分别表示只有温度或只有湿度的时刻，这些时刻不进入配对，也不会用其他时刻填补。相同测量时间用字符串精确匹配。

`status` 为 `ok`、`no_data`、`insufficient_data`（配对数少于 `min_pairs`，默认至少 2）或 `undefined`（配对足够，但温度或湿度完全没有变化，Pearson 系数无定义）。除 `ok` 外 `coefficient` 都为 `None`。传 `start=None` / `end=None` 表示该端不设限；也可以直接查全期间。相关方向与强度由 B 在图中标注：本项目实测为负相关（温度升高时湿度倾向降低）。

## 6. 实际数据验证结果

验证使用仓库自带三份原始文件，直接以 `Reading` 和 `save_many` 汇入一次性 SQLite 数据库，再调用上述正式接口。**这是对存储与分析函数的验证，不是通过真实 Mosquitto 的端到端验收。**

| 项目 | 实测结果 |
| --- | --- |
| 有效读数入库 | 24,617 条：温度 8,207、湿度 8,207、气压 8,203 |
| 源文件空读数字符串 | 49 条（温度 15、湿度 15、气压 19），不作为有效读数组装；与 A 的发布端跳过数一致 |
| 数据时间范围 | 2014-02-13 00:00:00 至 2014-06-08 23:50:00 |
| 重放全部 8,207 条温度 | 新增 0 条 |
| 温度预测检验区间 | `[2014-05-26T00:00:00, 2014-06-09T00:00:00)` |
| 温度预测结果 | 真实点 999；有效比较点 989；缺前一天参考值 10；**MAE = 2.3155 ℃**（2.315470171890799） |
| 预测抽查：2014-05-26 00:00 | 真实 12.0 ℃，预测 13.0 ℃，绝对误差 1.0 ℃ |
| 预测抽查：2014-06-08 23:50 | 真实 17.0 ℃，预测 14.0 ℃，绝对误差 3.0 ℃ |
| 关联分析全期间 | 8,207 对；无缺配；Pearson **r = -0.5327**（-0.5327362523858672） |
| 关联分析检验期间 | 999 对；无缺配；Pearson **r = -0.6609**（-0.6609491063155172） |

上表的 MAE 是基线方法的实际结果，不是拟合后挑选的数值；教师未给出具体误差门槛，后续如需改进应保留同一数据切分并如实记录新结果。Pearson 只说明线性相关，不能单独证明因果关系。

### 6.1 真实 Mosquitto 联调（2026-12-21/22，Windows）

本机使用官方 Mosquitto 2.0.22 Windows x64 安装包（从 `mosquitto.org/files/binary/win64/` 下载，使用 7-Zip 解压到临时工具目录，仅监听 `127.0.0.1:1883`，匿名访问，无持久化）。实际执行：

- `python -m src.publisher --cli --mode sample` → C 的 `MQTTReceiver`：真实收到三条样例（温度 3.0 ℃、湿度 93 %RH、气压 989 hPa），写入 SQLite；重复回放后仍是三条唯一记录，重新打开 `ReadingStore` 仍可查询。**整合测试 `tests.test_mosquitto_integration` 通过。**
- `python -m src.publisher --cli --mode all --interval 0.005`（约 380 秒）→ 同一个 C 接收器：**收到 24,617 条、0 错误**，SQLite 为温度 8,207、湿度 8,207、气压 8,203，与源文件一致。
- 用真实 Tk 窗口启动 B 的 `SubscriberWindow` 和 `ProcessorWindow`，连接同一个 Broker：订阅端切换温度／湿度／气压后只显示当前主题；处理端收到三类读数；历史图显示三类点数 8,207／8,207／8,203；预测图显示 989 个有效点、MAE 2.315 ℃、缺少参考值 10 点；关联图显示 999 对、r = -0.6609。单条样例的预测显示「有效比较点不足」、关联显示「有效配对样本不足」；无效日期显示格式提示。
- **已知限制：** 使用 `--interval 0` 全速回放全部 24,617 条时，本次 C 接收器只收到 1,472 条；改用 `--interval 0.005` 后可完整收到。默认间隔 0.5 秒可正常完整接收。高速回放时可能丢消息，未把全速回放列为通过项；正式演示应使用默认间隔或经验证的速度。

上述验证仅限**同一台 Windows 电脑上的真实 Mosquitto**；尚未在另一台电脑验证，也不等于 B 或 A 的个人验收已签字。

## 7. 验收对照与待联调项

已由单元测试或上述数据验证覆盖：

- [x] 三个主题的 JSON 解析、类型映射、数值转换，以及无效消息的错误回调。
- [x] SQLite 入库、按类型＋时间去重、重复回放不增加唯一记录。
- [x] 按类型和起止时间查询、时间升序、无数据状态。
- [x] 关闭并重新打开 `ReadingStore` 后仍能查到之前的数据。
- [x] 预测有同一时间轴上的真实值、预测值、有效点数和 MAE；缺失参考值有记录。
- [x] 关联分析有配对数据、样本数、跳过的时刻与 Pearson 系数；样本不足时有明确状态。
- [x] 61 项默认单元测试通过；设置 `IOT_TEST_MQTT=1` 后，可选的真实 Mosquitto 整合测试也通过。
- [x] 真实 Mosquitto 同机：A 发布端回放、C 接收器入库、去重与重新打开查询；C 可选整合测试通过。
- [x] 真实 Mosquitto 同机：B 订阅端主题切换、处理端三类历史图、预测图与关联图的实际结果与上面数字一致。

**尚未验证，不能勾选：**

- [ ] 换机打包与多人同时订阅的现场验收。
- [ ] 真正断网后重连、跨电脑的 Broker 连接、现场演示彩排。

Windows 打包的本地验证结果见 [部署与演示](部署与演示.md) 的「三程序 Windows 打包与本机验证」；另一台 Windows 电脑的换机验证仍待完成。
