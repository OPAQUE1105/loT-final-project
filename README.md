# 物联网气象数据发布、订阅与分析系统

发布端从文件回放温度、湿度和气压，Mosquitto 按主题转发。订阅端实时显示所选主题，数据处理端独立订阅三个主题，写入 SQLite 并绘制温度、湿度和气压的历史曲线及预测对比图。

完整的需求说明、系统设计、软件使用说明和限制见 [项目文档](docs/项目文档.md)。

[构建 Windows 可执行文件](#构建-windows-可执行文件) · [日常启动](#日常启动) · [首次安装与部署](#首次安装与部署) · [连接与账号](#连接与账号) · [局域网多机](#局域网多机) · [启动参数](#启动参数) · [数据与分析](#数据与分析) · [测试与停机](#测试与停机) · [故障排查](#故障排查) · [原始分工与验收](#原始分工与验收)

## Windows 自动部署

在项目根目录运行，需 Python 3.10+（含 Tk）、已启动的 Docker Desktop 和 Docker Compose。首次运行需联网安装依赖。以下命令按场景任选一条。

| 场景 | 命令 |
|---|---|
| 仅本机部署 | `python deploy.py` |
| 本机部署后打开发布、订阅和数据处理窗口 | `python deploy.py --start` |
| 局域网部署并启动界面 | `python deploy.py --lan-ip 192.168.43.84 --start` |

局域网示例 IP 请替换为代理主机当前的 Wi-Fi 或以太网 IPv4。脚本检查 Docker、创建或复用 `.venv`、安装依赖、重建 Mosquitto，并通过回环地址验证两个账号的 MQTT 登录。未指定 IP 时只监听本机。脚本不修改防火墙，其他设备仍需单独验证网络可达性。

请在原部署目录运行以复用 `runtime/broker/accounts.json`。换到全新目录会生成新账号，并替换同名 Compose 项目的容器。重建时已有连接会短暂断开。日常使用按下节启动即可。使用 `--start` 时保持终端开启，关闭三个窗口后脚本退出，容器继续运行。

## 构建 Windows 可执行文件

在 Windows 上安装带 Tcl/Tk 的 Python 3.10 或更高版本，在项目根目录打开 PowerShell。首次安装依赖需要联网。打包无需启动 Docker，MQTT 代理仍按[首次安装与部署](#首次安装与部署)单独部署。

### 构建三个客户端

先创建打包环境。以下命令直接调用虚拟环境中的 Python，无需激活环境。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt "pyinstaller>=6,<7"
```

关闭正在运行的旧版 EXE，再按需执行下面的命令。构建全部客户端时依次执行三个部分。

```powershell
# 发布端及默认回放数据
.\.venv\Scripts\python.exe -m PyInstaller --onefile --windowed --noupx --paths . --specpath build --name IoT-Publisher src/publisher/__main__.py
New-Item -ItemType Directory -Force .\dist\data | Out-Null
Copy-Item .\data\*.txt .\dist\data\

# 订阅端（脚本自行管理打包环境）
python build_subscriber.py

# 数据处理端
.\.venv\Scripts\python.exe -m PyInstaller --onefile --windowed --noupx --paths . --specpath build --name IoT-Processor src/processor/__main__.py
```

执行 `Get-ChildItem .\dist\*.exe` 查看产物。目标 Windows 电脑无需安装 Python，双击对应的 EXE 即可打开窗口。

| 客户端 | 构建产物 | 复制到其他电脑时的注意事项 |
| --- | --- | --- |
| 发布端 | `dist/IoT-Publisher.exe` | 将 `dist/data/` 一起复制到 EXE 旁边，保留三个传感器的 TXT 文件 |
| 订阅端 | `dist/IoT-Subscriber.exe` | 只需复制 EXE |
| 数据处理端 | `dist/IoT-Processor.exe` | 放在可写目录，程序会在 EXE 旁创建 `runtime/readings.db`，每次启动都会清空采样记录 |

跨电脑运行时，在各端设置中填写代理电脑的局域网 IP、端口和[对应账号](#连接与账号)。先让订阅端和数据处理端连接成功，再用发布端回放样例，确认两端都收到数据。

### 仅构建订阅端

在 Windows 项目根目录执行 `python build_subscriber.py`。脚本创建独立环境 `build/venv`，安装 PyInstaller 和 Paho MQTT，将桌面订阅端 `src/subscriber/__main__.py` 打包成 `dist/IoT-Subscriber.exe`，随后自动初始化并关闭测试窗口。看到 `Verified` 表示启动检查通过。此过程无需 Docker。

在代理主机的项目 `dist` 目录中运行 EXE，连接 `127.0.0.1:1883` 时可留空账号和密码。程序优先读取 EXE 旁的 `runtime/broker/accounts.json`，文件不存在时再读取项目目录中的账号。代理启动后，可运行 `Start-Process .\dist\IoT-Subscriber.exe -ArgumentList '--check-mqtt' -Wait -PassThru`，退出码 0 表示已收到温度主题的订阅确认。

将 EXE 复制到其他 Windows 电脑即可使用，无需安装 Python。打开设置，填写代理主机 IP、端口 1883、用户名 `reader` 和对应密码。EXE 不内置账号文件，不要把包含发布端密码的整个账号文件发给订阅端。

## 日常启动

适用于已部署本项目 Docker 容器的 Windows 电脑。新电脑先完成[首次安装与部署](#首次安装与部署)。下文命令使用 PowerShell，每个终端都从项目根目录运行，使用安装了依赖的同一个 Python 环境。

### 1. 启动 MQTT 代理

先打开 Docker Desktop，等引擎就绪。将路径替换为实际项目目录。若容器已在运行，可跳过 `docker start`。

```powershell
Set-Location 'E:\resource\code\loT-final-project'
docker start iot-weather-broker-1
docker ps --filter name=iot-weather-broker-1
```

### 2. 启动三个桌面窗口

确认容器状态为 `Up` 后，分别在项目根目录的三个终端中各执行一条命令。

```powershell
python -m src.publisher
python -m src.subscriber
python -m src.processor --connect
```

### 3. 先订阅，再回放

1. 在三个窗口的「设置」中，地址填 `127.0.0.1`，端口填 `1883`。在部署代理的项目目录运行时，用户名和密码都留空，保存设置。之前填过错误账号时先清空。
2. 在订阅端选择温度并连接，等窗口显示已订阅 `iot/temperature`。确认数据处理窗口也已连接并订阅三个主题。
3. 发布端选择「联调样例（三条）」，点击「开始回放」。发布端应发送 3 条，温度订阅端应收到 1 条，处理端应显示 **3 ℃、93 %RH、989 hPa**。回放结束后发布端主动断开，两个接收端继续监听。
4. 需要分析曲线时再回放「完整数据」。默认每条间隔 0.5 秒，整批约需 3 小时 25 分钟以上。快速导入可在单独的终端执行下方命令，期间不要再从发布窗口重复启动回放。

```powershell
python -m src.publisher --cli --mode all --interval 0.005
```

## 首次安装与部署

### Python 环境

所有运行 Python 客户端的电脑都需要 Python 3.10 或更高版本。桌面端需要 Tcl/Tk。代理主机使用 Docker Desktop 的 Linux 容器和 Docker Compose，纯客户端无需 Docker。项目依赖见 [requirements.txt](requirements.txt)，包含 Paho MQTT、pandas 和 Matplotlib。SQLite 随 Python 提供。

在包含 `src/publisher/`、`src/broker/` 和 `compose.yaml` 的项目目录运行。若已有可用环境，可以略过虚拟环境创建和激活步骤。

```powershell
python --version
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python -c "import tkinter, sqlite3, paho.mqtt.client, pandas, matplotlib; print('OK')"
```

新开终端后重新运行 `.\.venv\Scripts\Activate.ps1`。若 PowerShell 限制脚本执行，直接把命令中的 `python` 换成 `.\.venv\Scripts\python.exe` 即可。

### 在一台电脑部署 Mosquitto

```powershell
docker version
docker compose version
Get-NetIPAddress -AddressFamily IPv4 | Format-Table InterfaceAlias,IPAddress
```

选择代理主机实际使用的 Wi-Fi 或以太网 IPv4。下面的 `192.168.1.101` 只是示例，必须替换。仅本机演示时运行 `python src/broker/deploy.py`，省略 IP。不要填 `127.0.0.1`、`0.0.0.0`、VPN 或虚拟网卡地址。

```powershell
python src/broker/deploy.py 192.168.1.101
docker ps --filter name=iot-weather-broker-1
docker logs --tail 20 iot-weather-broker-1
```

首次运行会拉取镜像、生成随机账号密码、生成密码哈希并创建容器。日志出现 `mosquitto version 2.0.23 running` 后，回到[日常启动](#日常启动)。不需要再安装或启动另一个占用 1883 的 Mosquitto。

| 配置位置 | 实际作用 |
| --- | --- |
| [compose.yaml](compose.yaml) | 项目名 `iot-weather`，镜像 `eclipse-mosquitto:2.0.23`，只映射 `127.0.0.1` 和 `LAN_IP` 的 TCP 1883，重启策略 `unless-stopped`，日志每份 5 MB、最多 3 份 |
| [src/broker/deploy.py](src/broker/deploy.py) | 传入本机 IPv4，脚本为 Compose 设置 `LAN_IP`。再次执行会重建容器并短暂中断连接，保留已有账号。首次部署直接用此脚本 |
| [src/broker/mosquitto.conf](src/broker/mosquitto.conf) | 监听 1883，禁止匿名，读取密码文件和主题权限表，连接日志写入容器标准输出 |
| [src/broker/acl](src/broker/acl) | `publisher` 仅可写，`reader` 仅可读，权限限于下表中的三个主题 |
| `runtime/broker/accounts.json` | 首次部署生成的本机明文密码，供项目自动认证。仅在本机查看，禁止提交、截图或分享整个文件 |
| `runtime/broker/passwd` | 挂载给代理的密码哈希文件，由部署脚本生成 |
| `runtime/readings.db` | 处理端第一次运行时创建的 SQLite 数据库，保存在处理端电脑上。`runtime/` 已被 Git 忽略 |

## 连接与账号

| 设置 | 同机运行 | 其他电脑连接 |
| --- | --- | --- |
| Broker 地址 | `127.0.0.1` | 代理电脑的局域网 IPv4 |
| MQTT 端口 | `1883` | `1883` |
| 发布端 | 两栏留空，自动使用 `publisher` | 填 `publisher` 和对应密码 |
| 订阅端、数据处理端 | 两栏留空，自动使用 `reader` | 填 `reader` 和对应密码 |

**本机自动认证条件**见 [src/shared/mqtt_auth.py](src/shared/mqtt_auth.py)。目标必须恰好是 `127.0.0.1:1883`，本机项目目录中有账号文件，密码为空，用户名为空或与该端角色一致。改用 `localhost` 作为 MQTT 地址、其他 IP 或端口时需要手动提供账号。手填密码优先，错误密码不会被自动替换。

只在代理电脑本地查看所需角色的密码，分别执行对应的一行。不要把输出贴到聊天或日志里。

```powershell
(Get-Content .\runtime\broker\accounts.json -Raw | ConvertFrom-Json).publisher
(Get-Content .\runtime\broker\accounts.json -Raw | ConvertFrom-Json).reader
```

桌面端和命令行发布端可从 `MQTT_USERNAME`、`MQTT_PASSWORD` 读取初始凭据。切换角色时不要沿用另一个角色的环境变量。需要恢复本机自动认证时，在启动客户端的同一终端执行：

```powershell
Remove-Item Env:MQTT_USERNAME, Env:MQTT_PASSWORD -ErrorAction SilentlyContinue
```

## 局域网多机

示例中代理在 `192.168.1.101`，发布机在 `192.168.1.102`，订阅与处理机在 `192.168.1.103`。只在代理机部署容器。在其他电脑先执行：

```powershell
Test-NetConnection 192.168.1.101 -Port 1883
```

确认 `TcpTestSucceeded` 为 `True` 后，在各端「设置」填写代理 IP 和对应角色的密码。远程处理端先执行 `python -m src.processor`，完成设置后再点连接。发布文件放在运行发布程序的电脑上。

- **网络限制**。1883 传输明文 MQTT，仅用于可信网络。不要将其转发到公网。校园网可能启用终端隔离，可使用可信热点或独立路由器。
- **防火墙**。若专用网络阻止入站，在代理主机管理员 PowerShell 中按实际地址添加下方规则。只允许参与联调的客户端，不要关闭防火墙。
- **更换网络**。代理 IP 改变后重新运行 `python src/broker/deploy.py 新IPv4`，同步更新各客户端和防火墙规则。旧地址不能继续使用。

```powershell
New-NetFirewallRule -DisplayName "IoT Weather MQTT" -Direction Inbound -Protocol TCP -LocalPort 1883 -LocalAddress 192.168.1.101 -RemoteAddress 192.168.1.102,192.168.1.103 -Profile Private -Action Allow
```

## 启动参数

| 入口 | 参数与默认值 |
| --- | --- |
| `python -m src.publisher` | 默认打开桌面窗口。加 `--cli` 使用命令行回放 |
| 发布端 MQTT | `--host 127.0.0.1 --port 1883` 指定 MQTT 代理。远端命令行认证使用当前终端的 `MQTT_USERNAME` 和 `MQTT_PASSWORD` |
| 发布端回放 | `--data-dir .\data` 指定数据目录，默认读取程序旁的 `data`。`--mode sample` 发三条，`temperature` 仅发一条温度，`all` 完整回放。`--interval 0.5` 单位为秒，设为 0 时不额外等待 |
| `python -m src.subscriber` | 桌面订阅，默认温度，可同时勾选温度、湿度和气压，至少保留一个主题，连接参数在「设置」修改 |
| `python -m src.processor` | 桌面分析窗口，默认手动连接。加 `--connect` 启动时尝试连接。查看本地历史无需在线 |
| `python -m src.processor.processing.receiver` | 无界面接收器，支持 `--host`、`--port`、`--db`、`--username`、`--password`。默认 `127.0.0.1:1883`、`runtime/readings.db`、空账号。该入口不自动读取本机密码，参数可能在进程列表中可见，日常使用建议启动处理窗口 |

```powershell
# 只发送一条温度
python -m src.publisher --cli --mode temperature

# 从指定目录发送三条样例
python -m src.publisher --cli --data-dir .\data --mode sample --interval 0.5
```

## 数据与分析

| 输入文件 | MQTT 主题 | 样例值 | 完整有效读数 |
| --- | --- | ---: | ---: |
| `data/temperature.txt` | `iot/temperature` | 3 ℃ | 8,207 |
| `data/humidity.txt` | `iot/humidity` | 93 %RH | 8,207 |
| `data/pressure.txt` | `iot/pressure` | 989 hPa | 8,203 |

数据处理端的「相关性」视图用条形图显示温度与湿度、温度与气压、湿度与气压的 Pearson 相关系数。原始读数按测量时间精确配对，小时、天、月按各自周期均值配对。每组独立跳过缺失时间，n 为有效配对数。少于两对显示“样本不足”，任一序列恒定显示“无变化”。可用完整回放并切换至原始读数观察变化。

输入文件使用 UTF-8，每个非空行是一个 JSON 对象，键为无时区的 ISO 测量时间，值为数字字符串。完整回放按时间排序，跳过 49 条空值，共 24,617 条。发布端使用 QoS 1，每条消息包含一个读数。样例模式查找固定时间 `2014-02-13T06:20:00`，自定义文件没有该时间时请选择完整回放。

```json
{"2014-02-13T06:20:00":"3.0"}
```

处理端按传感器类型和时间戳去重。重复回放同一段数据时，接收计数可继续增加，数据库唯一记录数保持不变。可从项目根目录查看当前入库情况：

```powershell
python -c "from src.processor.processing.storage import ReadingStore; s=ReadingStore(); print(s.count(), s.latest_by_type())"
```

**每次打开数据处理桌面应用都会清空该实例 SQLite 库中的测量记录。** 如需保留旧数据，请在启动前备份。断线重连、切换视图或更改时间单位不会清空读数。

- **自动更新**默认跟随本次接收的测量日期，约每 0.5 秒合并刷新。取消「跟随本次接收」后可输入起止日期，包含结束日，所选范围内的新数据仍会自动更新。
- **横坐标单位**可选小时、天、月或原始读数。前三项按测量时间分组，显示各周期内已收到读数的算术平均值。未结束的周期会继续更新，缺失周期不补零。
- **预测**与「历史数据」共用右上角的温度、湿度、气压选择框。切换页面保留当前选择，默认预测下一小时的平均值。天和月视图按最近最多六个连续周期拟合线性趋势，将斜率减半后加到最新均值上，也可选上一周期均值。只有一期时沿用该期均值。蓝线是实测均值，橙色虚线是回测，菱形是下一期预测，不计入回测误差。原始读数模式保留原有算法。
- **复算回测**使用 `python evaluate_forecast.py`。脚本默认查询源码版订阅数据库的温度，可加 `--sensor humidity` 或 `--sensor pressure`。要查询 EXE 版，运行 `python evaluate_forecast.py --db dist/runtime/readings.db`，无需启动 MQTT，也不会写入日常数据库。详见[预测方法和回测结果](docs/MQTT部署与预测.md)。

## 测试与停机

```powershell
# 默认测试使用临时数据库和临时 HTTP 端口，默认跳过真实 MQTT 集成测试
python -X utf8 -m unittest discover -v

# 在部署代理的电脑上运行含真实 MQTT 的测试
python src/broker/verify.py

# 通过代理机实际的局域网地址测试，替换示例 IP
python src/broker/verify.py 192.168.1.101
```

`src/broker/verify.py` 读取本机账号并开启集成测试，会向真实主题发送两轮样例。在线客户端也会收到这些消息。测试脚本使用临时数据库，运行中的处理窗口仍会写入自己的数据库。通过本机 WLAN 地址测试不能代替另一台主机的现场验收。

手动运行集成测试时，`IOT_TEST_MQTT=1` 启用该测试，`IOT_TEST_MQTT_HOST` 和 `IOT_TEST_MQTT_PORT` 默认为 `127.0.0.1` 和 `1883`。接收端使用 `IOT_TEST_READER`、`IOT_TEST_READER_PASSWORD`，发布端使用 `MQTT_USERNAME`、`MQTT_PASSWORD`。使用验证脚本时无需手动设置。

停机时先停止回放，断开订阅并关闭桌面窗口。确认没有其他人使用代理后，可按需停止容器：

```powershell
docker stop iot-weather-broker-1
```

下次用 `docker start iot-weather-broker-1` 恢复。手动停止的容器需要手动启动。更新 Python 代码后需要重启相关进程。

## 故障排查

| 现象 | 检查与处理 |
| --- | --- |
| `No such container` 或 Docker 连接失败 | 打开 Docker Desktop，检查 `docker version` 和 `docker ps -a`。从未创建容器时执行首次部署 |
| `Not authorized` 或 `not authorised` | 查看 `docker logs --tail 30 iot-weather-broker-1`。同机确认使用 `127.0.0.1:1883`、本地账号文件存在、两栏留空、无错误环境变量。跨机核对账号角色和密码。若已修改代码，检查旧服务是否仍在监听 |
| 订阅端有消息，处理端无数据 | 确认三个窗口的代理地址和端口一致，处理端在发布前已连接并完成订阅 |
| 三条样例只收到一条 | 订阅端默认只勾选温度。勾选三个主题并等待订阅确认后重新回放。处理端同时订阅三个主题，检查三张数据卡片 |
| 发布端显示「回放完成，MQTT 连接已断开」 | 正常结束。核对发送条数和接收结果即可 |
| 预测提示样本不足或图表为空 | 三条样例只有一个时刻。选择完整回放并等待连续两个周期的数据 |
| 找不到模块、窗口打不开 | 核对 `python -c "import sys; print(sys.executable)"`，在相同环境安装依赖，用 `python -m tkinter` 检查图形支持 |

```powershell
# 检查重复监听。同一端口出现多个不同 PID 时逐一核对
netstat -ano -p tcp | Select-String ':1883\s+.*LISTENING'
Get-Process -Name python,pythonw -ErrorAction SilentlyContinue |
    Select-Object Id,StartTime,MainWindowTitle,Path
```

## 原始分工与验收

下面保留课程分工、接口约定和验收清单。当前源码启动和认证以上文为准。旧版[部署与演示记录](docs/部署与演示.md)包含 Windows 打包步骤，早期匿名代理示例不适用于当前认证配置。另见[项目说明](docs/项目说明.md)、[处理模块说明](docs/C模块说明.md)和[历史验收记录](docs/验收记录.md)。

<details>
<summary>展开三人分工、开发计划及提交要求</summary>

在下表填写 A、B、C 对应的姓名和学号。每位组员先看自己的任务，再看「共同约定与交接接口」和「联调验收标准」。

本文件按三人小组安排开发。课程原说明写的是每组 4 名，三人组的正式提交资格和计分规则由组长向老师确认。

| 成员 | 姓名／学号 | 主责 | 第一件事 |
| --- | --- | --- | --- |
| A（组长） | 待填写 | 发布端、Broker 部署与交付 | 启动 Broker，用命令行完成一发一收，把地址和启动步骤发给 B、C。 |
| B | 待填写 | 订阅端界面、数据处理端界面 | 接上 A 的 Broker 验证订阅，同时用 C 的样例搭历史图。 |
| C | 待填写 | 数据处理端的 MQTT 接收、存储、查询与分析 | 把一条 MQTT 消息写入 SQLite，再把查询样例交给 B。 |

## 1. 系统怎么连

```mermaid
flowchart LR
    Files["温度、湿度、气压文件"] --> Pub["A 发布端"]
    Pub -->|"按主题发布"| Broker["A Mosquitto Broker"]
    Broker -->|"转发"| Sub["B 订阅端：实时显示"]
    Broker -->|"转发"| Processing["C 数据处理：接收、入库、分析"]
    Processing -->|"查询和分析结果"| Display["B 数据处理界面"]
```

全组使用同一个 Broker。**订阅端和数据处理端分别连接 Broker，各自订阅所需主题。** C 的处理逻辑和 B 的数据处理界面组成一个数据处理端。现场有三个程序界面和一个后台 Broker。

建议用 Python + Paho MQTT 实现通信、Tkinter 做窗口、SQLite 存数据、pandas 和 Matplotlib 做分析与图表，最后用 PyInstaller 生成 Windows 可执行程序。先在一台电脑上跑通，现场如需多台电脑，再由 A 统一配置局域网连接。

## 2. 每个人具体做什么

### A（组长）· Broker 部署、发布端与交付

1. 安装并启动 Mosquitto。开发时提供同机连接地址 `127.0.0.1:1883`，用 `mosquitto_sub` 先订阅，再用 `mosquitto_pub` 发送。把安装位置、启动方式、地址、端口和验证命令写进部署说明。多机演示时配置监听和认证，并从客户端电脑验证。
2. 读 `temperature.txt`、`humidity.txt`、`pressure.txt`。每行是一个 JSON 对象，一行可能有多条记录。逐行解析后取出读数，按**原始测量时间**排序，再按「共同约定」的主题和格式发布。
3. 做发布端界面，至少有文件或数据目录选择、开始、停止、连接状态及最近一条发送记录。演示时控制回放间隔，保留原始测量时间。文件读错或 Broker 连不上时，界面给出可读提示。
4. 联调时先发送一条温度，等 B 和 C 都确认收到，再回放少量三类记录。把实际发送的主题、时间和值发给 B、C 核对。
5. 组织联调和彩排，汇总三人的模块说明和分工记录。在 Windows 打包三个程序并归档。换机时由 B 验证窗口和图表，由 C 核对保存和分析结果。

**交付**发布端源代码、Broker 部署说明、联调记录、三个端的可执行程序和项目提交包。若用了自定义 Broker 配置，一并提供示例配置。

**个人验收时**，Broker 能用命令行完成一发一收。三个文件都能成功读取，抽查三类消息的主题、时间和值与源文件一致。同类记录按时间递增发送，点击停止后停止发送。项目包从解压开始可以按说明启动。

### B · 订阅端界面与数据处理界面

1. 做独立的订阅端界面，至少有地址、端口、连接状态、主题选择和消息列表。在线勾选时只增删变化的主题，取消勾选会移除该主题的列表记录和趋势，其他主题不受影响。新收到的记录显示主题、时间、数值和单位。
2. 与 C 测试两个客户端同时订阅。订阅端和数据处理端各用自己的 MQTT 客户端 ID，也要与 A 的发布端区分。
3. 做数据处理端界面，显示连接状态和最近收到的读数，支持按数据类型和日期范围查历史。
4. 用 C 的样例先做历史折线图、真实值与预测值对比图，标明坐标、单位和图例。正式联调时换用 C 的接口。
5. 接入 C 的接收和查询模块，与 C 定好启动、关闭和状态更新的方式。网络回调和后台计算通过队列或主线程调度更新 Tkinter 界面。

**交付**两个界面的源代码、启动入口、操作说明和验收记录。

**个人验收时**，订阅端能分别接收三个主题。切换到湿度后，新收到的列表只显示对应主题的记录。数据处理端能查到真正通过 MQTT 收到的记录，三类图表能按所选时段展示，预测图显示真实值、预测值和误差。

### C · 数据接收、存储、查询与分析

1. 用独立的 MQTT 客户端连接 Broker，订阅三类数据。根据主题识别类型，解析测量时间和数值，向 B 提供连接状态和错误信息。
2. 在 SQLite 保存测量时间、数据类型和数值。按「数据类型＋测量时间」去重，方便重复回放。数据库文件放在可写的位置，把实际路径告诉 B。
3. 实现按数据类型和起止时间查询，按时间升序返回。先给 B 一份可运行或可替换的查询样例，让 B 并行做界面，再交付正式查询。
4. 先做**温度预测**。按时间划分早期数据和后续检验段。可以先用前一天同一时刻的温度作为基线。返回同一时间轴上的真实值和预测值，并计算平均绝对误差（MAE），单位为 ℃。在说明中记录用到的数据区间、算法、有效比较点数和实际误差。
5. 用相同方法分别回测湿度和气压。

**交付** MQTT 接收与本地存储代码、历史查询和分析代码、接口样例，以及分析方法和结果说明。

**个人验收时**，收到三类数据后均可查询。重复回放同一小段数据，唯一记录数不增加。断开重连保留本次数据，重启处理端清空记录。预测有真实值对照和误差。

## 3. 共同约定与交接接口

### MQTT 消息

以下是小组建议采用的默认约定。联调开始前由 A 确认，三人按同一份约定实现。

| 数据 | 源文件 | 主题 | 单位 |
| --- | --- | --- | --- |
| 温度 | `temperature.txt` | `iot/temperature` | ℃ |
| 湿度 | `humidity.txt` | `iot/humidity` | %RH |
| 气压 | `pressure.txt` | `iot/pressure` | hPa |

**一条 MQTT 消息放一条读数**。主题表示数据类型，正文采用 UTF-8 JSON，键是测量时间，值沿用源文件中的数字字符串。C 入库时转成数值类型。下面这条温度记录可以直接用于首轮联调。

```text
主题：iot/temperature
正文：{"2014-02-13T06:20:00":"3.0"}
```

同一时刻的源文件读数还包括湿度 `93%` 和气压 `989 hPa`。联调时可以用这三个数核对主题、时间和单位。测试新消息时先启动两个接收端并确认订阅，再点开始回放。

### C 和 B 的数据交接

字段名为建议约定，C 和 B 在写界面前一起确认。B 根据返回值展示，C 负责计算、排序和时间对齐。

| 界面功能 | 输入或触发 | C 提供给 B 的数据 |
| --- | --- | --- |
| 实时读数 | 接收端收到并保存一条有效消息 | `timestamp`、`type`、`value`。连接状态单独提供。 |
| 历史曲线 | 数据类型、起止时间 | 按时间升序排列的 `timestamp`、`value`。建议起始时间包含、结束时间不包含。 |
| 预测对比 | 约定的预测类型和检验日期范围 | 每个时间点的 `timestamp`、`actual`、`predicted`，另带 MAE、有效点数和分析区间。 |

没有数据时，B 的界面显示「该时间范围内暂无数据」。预测样本不足时，C 返回明确的状态，B 显示相应提示。

## 4. 文件结构

三个桌面端分别维护自己的入口和窗口。数据文件和本地运行状态保留在项目根目录。

| 目录 | 职责 |
|---|---|
| `src/publisher/` | `ui.py` 控制回放，`replay.py` 读取数据并发布 |
| `src/subscriber/` | `ui.py` 按主题分别展示最近 60 条趋势，合并显示最近 1000 条消息。`client.py` 负责多主题订阅和重连 |
| `src/processor/` | `ui.py` 提供分析侧栏，`charts.py` 绘图，`processing/` 负责接收、入库、三类读数预测 |
| `src/broker/` | Mosquitto 配置、权限表、部署和验证脚本 |
| `src/shared/` | 传感器协议、MQTT 认证与连接检查、桌面端通用组件 |

```text
物联网期末项目/
├── src/
├── data/
│   ├── temperature.txt
│   ├── humidity.txt
│   └── pressure.txt
├── runtime/
│   └── readings.db           # 数据处理端运行后生成，目录须可写
├── docs/
│   ├── 项目说明.md            # 三人分别写需求、设计和软件说明，A 汇总
│   └── 部署与演示.md          # A：Broker 启动、程序运行和答辩步骤
├── requirements.txt          # Python 依赖，供组员复现运行环境
├── readme.md                 # 组内分工、接口和验收标准
└── Readme.txt                # A：正式提交用，填写姓名、学号和实际分工
```

提交包同时包含三个程序的 Windows 可执行文件、运行所需的配套文件和演示数据。A 在部署说明中写明 Broker 的安装方式、三个程序的实际启动路径，以及如何指定数据目录。

## 5. 开发顺序

以下是小组内部建议进度，以 **12 月 21 日前具备答辩条件**为目标。

| 时间 | 阶段 | 当阶段要完成的事 |
| --- | --- | --- |
| 12 月 9 日 | 定接口、发通一条 | A 启动 Broker 并发送示例温度，B 和 C 各收到一份。C 将它入库并交给 B 一份查询样例。 |
| 12 月 10–12 日 | 接入三类真实数据 | A 完成三文件解析和回放，B 验证三个主题并用样例做图表，C 完成入库、去重和历史查询。 |
| 12 月 13–16 日 | 完成功能和界面 | A 完成发布端界面，B 完成订阅端并给数据处理界面接入真实结果，C 完成三类读数预测。 |
| 12 月 17–19 日 | 全链路联调 | 三人一起走验收清单，修复问题。每人写本模块说明，A 汇总。 |
| 12 月 20 日 | 换机、打包和彩排 | 在另一台电脑解压并启动。用短数据回放演示实时链路，用已保存的较长时段数据展示分析。三人依次讲自己的部分。 |

## 6. 联调验收标准

先做一次端到端测试。B 在订阅端依次选择三个主题，A 配合分次回放 `2014-02-13 06:20:00` 的三条真实读数，分别是温度 `3.0 ℃`、湿度 `93%`、气压 `989 hPa`。C 确认三条记录均入库，B 再在数据处理端按该时间查出三个值。

逐项测试，通过后勾选。由负责人记录验证日期、使用的数据时段和实际结果。

- [ ] **发布端（A）**。选择三个原始文件，回放一小段后点击「停止」。抽查三类消息的主题、测量时间和数值与源文件一致，同类记录按时间顺序发送，停止后不再发送后续记录。
- [ ] **Broker 转发（A 主测，B、C 配合）**。让订阅端只订阅温度，让数据处理端订阅三类数据。发送温度时两端各收到一份相同的温度消息。发送湿度时，数据处理端收到湿度，订阅端的新消息列表没有这条湿度。
- [ ] **订阅界面（B）**。分别选择温度、湿度和气压主题并发送测试消息。界面显示连接状态、测量时间、数值和单位。切换主题后，新到记录属于所选主题。
- [ ] **入库、历史查询和曲线（C 负责数据，B 负责界面）**。回放一小段后暂停发布，断开重连并按时间查询。本次记录仍能查到，重复回放同一段不会增加同类同时间的记录。切换数据类型或日期范围，历史曲线随查询更新，并能用源文件核对一个点。
- [ ] **温度预测（C 负责计算，B 负责图表）**。用较早的数据预测后续检验时段的温度，在同一时间轴上展示真实值和预测值，并显示平均绝对误差（MAE）。C 说明预测使用的数据、检验时段和实际误差。老师要求拟合良好，原说明未规定具体误差门槛。
- [ ] **换机与提交（A 组织，全组验证）**。在另一台 Windows 电脑解压提交包，按说明启动 Broker 和三个程序，从真实数据回放一直演示到分析图。核实源码、可执行文件及配套文件、数据、说明文档和 `Readme.txt` 齐全，无文件遗漏和乱码。

**现场演示时**，A 先启动 Broker。B 确认两个接收端都已订阅后，A 再开始回放。B 展示订阅端的实时消息和数据处理端的历史图，C 讲解入库、查询、三类读数预测，B 配合展示对应图表。

## 7. 提交材料与责任

| 材料 | 谁负责 |
| --- | --- |
| 需求、设计与软件说明 | 每个人撰写本模块的功能、用法和验收结果，A 汇总。 |
| 源代码、运行依赖及演示数据 | 各模块负责人交付已联调版本，A 统一归档。 |
| 项目部署演示和可执行文件 | A 写 Broker 部署和程序启动步骤，打包三个端。B、C 根据各自模块完成换机验证。 |
| 老师要求的 `Readme.txt` | A 汇总三人的姓名、学号和实际分工。若要填写个人贡献分，先向老师确认三人组适用的计分规则。 |
| 每人所需的课程考核材料 | 每个人核对并准备小组项目讨论、个人实验总结和小组期末项目。 |

本文件供组内开发协作用。提交时另附老师要求的 `Readme.txt`。项目文件夹用组长的 `学号_姓名_项目名称` 命名，压缩包用 `学号_姓名_项目名称.rar` 命名，压缩包可使用组内任一成员的学号和姓名。

老师列出的答辩与提交日期为 **2026 年 12 月 21 日、28 日，第 5–6 节课**，地点为**嘉定校区安楼 A210**。以本组实际安排为准。各组自备演示环境，现场提交、签字和演示。

</details>
