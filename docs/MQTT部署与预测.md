# MQTT 局域网部署与温度回测

## 1. 在代理主机启动服务

安装 Docker Desktop（Linux 容器）及 Python 3.10+，在项目根目录执行。用代理电脑实际的局域网 IPv4 替换示例地址，避免选中 VPN 或虚拟网卡。

```powershell
ipconfig
python -m pip install -r requirements.txt
python broker/deploy.py 192.168.1.101
docker logs --tail 15 iot-weather-broker-1
python broker/verify.py 192.168.1.101
```

脚本生成随机密码，将密码哈希挂载给 Mosquitto，仅映射本机回环和指定网卡的 TCP 1883。测试会向三个真实主题发送两轮样例，请在正式采集前运行。客户端收到 6 条消息，测试数据库按类型和时间去重后应保留 3 条。

- 密码保存在本机 `runtime/broker/accounts.json`，已由 Git 忽略。只向各端提供对应账号的密码，勿分享整个文件。
- 代理禁止匿名连接。发布端用 `publisher`，订阅端和处理端用 `reader`，权限限于三个指定气象主题。
- Docker 引擎启动后容器按 `unless-stopped` 策略重启。停止用 `docker stop iot-weather-broker-1`，恢复用 `docker start iot-weather-broker-1`。IP 变化时以新地址重跑部署命令并更新客户端，原密码保留。
- 1883 是明文 MQTT。仅在可信局域网使用，不要做公网端口转发。校园网可能隔离终端，建议使用独立路由器或可信热点。

## 2. 多机连接与验收

客户端安装 Python 和 requirements.txt 中的依赖。每台机器都填写代理电脑 IP、端口 1883 和对应账号密码。同机可填 127.0.0.1。先从另一台 Windows 主机检查网络。

```powershell
Test-NetConnection 192.168.1.101 -Port 1883
```

如果失败，检查代理监听地址、无线客户端隔离和防火墙。在可信专用网络上，如需入站规则，可在代理主机的管理员 PowerShell 中运行下例。替换本机和客户端地址，只允许实际使用的设备。

```powershell
New-NetFirewallRule -DisplayName "IoT Weather MQTT" -Direction Inbound -Protocol TCP -LocalPort 1883 -LocalAddress 192.168.1.101 -RemoteAddress 192.168.1.102,192.168.1.103 -Profile Private -Action Allow
```

1. 订阅机启动 `python subscriber.py`，选择温度并连接。处理机启动 `python processor.py`，连接并等待订阅成功。
2. 发布机启动 `python publisher.py`，连接相同代理，选择三条样例回放。订阅端应收到 3 ℃，处理端同时显示 3 ℃、93 %RH、989 hPa。切换主题再次发送，验证筛选和去重。
3. 发布完整数据后，在处理端选择温度预测，查询 2014-02-13 至 2014-06-08。关闭再打开处理端，确认本机 SQLite 历史仍在。
4. 网页可在各客户端分别启动 `python web_server.py --open`。设置中明确选择“外部 MQTT Broker”，连接本机 127.0.0.1:1883 时用户名、密码都留空即可自动读取项目账号。其他主机需手动填写，刷新后需重新输入密码。自动模式可能回退到进程内总线，无法用于跨机验收。Web 服务保持本机监听。

## 3. 复算预测效果

运行 `python evaluate_forecast.py`。脚本将源文件读入临时 SQLite，以三种算法均有预测结果的时间点为准。图形界面按各算法全部有效点统计，因此 1 小时模型在全区间有 8192 点，略多于表中共同的 7985 点。

| 模型 | 全期 MAE / RMSE（℃） | 全期 R² | 最后 14 天 MAE / RMSE（℃） | 最后 14 天 R² |
|---|---:|---:|---:|---:|
| 前日同期基线 | 1.967 / 2.573 | 0.715 | 2.315 / 2.870 | 0.401 |
| 提前 24 小时加权 | 1.932 / 2.481 | 0.735 | 1.987 / 2.538 | 0.532 |
| 提前 1 小时滚动 | 0.657 / 0.915 | 0.964 | 0.690 / 0.916 | 0.939 |

全期为 2014-02-13 至 06-08，末段为 05-26 至 06-08（989 个共同点）。这些是已查看过的历史数据上的滚动回测，不能视为独立未来样本的精度保证。

- 24 小时模型把一半权重给昨日同期，另一半给前两天和前三天同期可用值的均值。缺少更早数据时采用昨日值。可与原基线同提前量比较。
- 处理端默认 1 小时模型。对目标时刻 t，使用 t 前一小时读数，加上过去七天相同一小时温差之和除以有效配对数加二。配对少时向零温差收缩，缺少前一小时读数时使用昨日同期值。每个目标都只使用截至预测起点的实测数据，随新读数到来滚动更新。
- 两种提前量可用信息不同。R² 在实测温度恒定时无定义。Python API 省略 method 时保留旧基线，可传 daily 或 hourly。
