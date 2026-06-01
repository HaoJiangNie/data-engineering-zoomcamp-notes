# v2rayN 代理无法被 Docker bridge 容器访问

日期：2026-06-01

## 场景

在 Data Engineering Zoomcamp 的 pipeline 练习中，需要同时运行三个容器：

- PostgreSQL 容器：`pgdatabase`
- pgAdmin 容器
- 数据导入容器：`taxi_ingest`

这些容器需要放在同一个 Docker 网络中，例如：

```bash
--network=pg-network
```

这样数据导入容器可以通过 Docker DNS 访问数据库：

```bash
--pg-host=pgdatabase
```

但是数据导入容器还需要从 GitHub 下载 NYC taxi 数据：

```text
https://github.com/DataTalksClub/nyc-tlc-data/releases/download/yellow/yellow_tripdata_2021-01.csv.gz
```

默认 Docker bridge 网络下，容器直连 GitHub 不稳定，出现：

```text
http.client.RemoteDisconnected: Remote end closed connection without response
```

## 关键矛盾

这两个需求冲突：

```text
--network=pg-network
  优点：可以通过 pgdatabase 访问 PostgreSQL
  缺点：容器不能访问 WSL/Windows localhost 上的代理

--network=host
  优点：可以访问 127.0.0.1:10808 / 127.0.0.1:10809 代理
  缺点：不适合作为三容器项目的最终网络结构，pgdatabase 这个 Docker 网络名也不再是主路径
```

所以 `--network host` 可以验证代理有效，但不适合作为这个课程项目的最终三容器架构。

## 已验证现象

WSL 中使用 v2rayN 的 localhost SOCKS 代理可以访问 GitHub：

```bash
curl -I --socks5-hostname 127.0.0.1:10808 https://github.com
```

结果：

```text
HTTP/2 200
```

说明：

```text
WSL -> 127.0.0.1:10808
```

这条路径可用。

但是 WSL 通过网关 IP 访问同一个端口失败：

```bash
curl -I --socks5-hostname 10.18.0.1:10808 https://github.com
```

结果：

```text
curl: (7) Failed to connect to 10.18.0.1 port 10808: Couldn't connect to server
```

说明：

```text
WSL -> 10.18.0.1:10808
```

这条路径不可用。

在 Windows PowerShell 中检查监听地址：

```powershell
netstat -ano | findstr 10808
```

结果：

```text
TCP    127.0.0.1:10808        0.0.0.0:0              LISTENING
UDP    127.0.0.1:10808        *:*
```

这说明 v2rayN 实际只监听 Windows 本机 localhost：

```text
127.0.0.1:10808
```

没有监听：

```text
0.0.0.0:10808
```

即使界面里勾选了：

```text
允许来自局域网的连接
```

当前实际监听结果仍然没有对 WSL 网关 / Docker bridge 网络开放。

## 为什么容器里的代理配置失败

在 `pg-network` bridge 网络里运行：

```bash
docker run -it --rm \
  --network=pg-network \
  -e HTTP_PROXY=http://127.0.0.1:10809 \
  -e HTTPS_PROXY=http://127.0.0.1:10809 \
  taxi_ingest:v001 ...
```

会失败，因为容器里的：

```text
127.0.0.1
```

指的是容器自己，不是 WSL，也不是 Windows。

后来尝试：

```bash
HTTP_PROXY=http://10.18.0.1:10808
HTTPS_PROXY=http://10.18.0.1:10808
```

也不可行，因为 Windows 侧 v2rayN 没有监听 `10.18.0.1:10808` 可访问的地址。

另外，当前 v2rayN 端口 `10808` 是 SOCKS 协议。Python 标准库 `urllib`，也就是 `pandas.read_csv(url)` 底层使用的网络栈，对 SOCKS 代理支持不友好。即使端口开放，最好也使用 HTTP 代理端口给 Python 容器。

## 根因

根因不是 Dockerfile，也不是 PostgreSQL，也不是 pgAdmin。

根因是：

```text
v2rayN 代理只监听 Windows localhost 127.0.0.1:10808；
WSL 可以通过 localhost 转发访问它；
Docker bridge 容器不能访问这个 localhost；
v2rayN 没有实际监听到 0.0.0.0 或 WSL/Docker 可访问的网关地址；
因此 pg-network 中的容器无法使用该代理下载 GitHub 数据。
```

## 当前决定

不继续在 v2rayN LAN/TUN/监听地址上耗时间。

推荐在课程项目里采用更稳定的数据工程流程：

1. 在 WSL 宿主机下载数据文件。
2. 通过 Docker volume 把数据文件挂载进 `taxi_ingest` 容器。
3. `taxi_ingest` 容器继续留在 `pg-network` 中，只负责读取本地文件并写入 PostgreSQL。

这样三容器架构仍然保持：

```text
pg-network
├── pgdatabase
├── pgadmin
└── taxi_ingest
```

但数据下载不再依赖容器内访问 GitHub。

## 推荐后续方案

宿主机下载数据：

```bash
mkdir -p ~/learning_projects/data

curl -L -o ~/learning_projects/data/yellow_tripdata_2021-01.csv.gz \
  https://github.com/DataTalksClub/nyc-tlc-data/releases/download/yellow/yellow_tripdata_2021-01.csv.gz
```

修改 `ingest_data.py`，支持本地输入文件参数，例如：

```bash
--input-file=/data/yellow_tripdata_2021-01.csv.gz
```

运行导入容器：

```bash
docker run -it --rm \
  --network=pg-network \
  -v ~/learning_projects/data:/data \
  taxi_ingest:v001 \
    --pg-user=root \
    --pg-pass=root \
    --pg-host=pgdatabase \
    --pg-port=5432 \
    --pg-db=ny_taxi \
    --target-table=yellow_taxi_trips \
    --input-file=/data/yellow_tripdata_2021-01.csv.gz
```

## 判断表

| 检查 | 结果 | 含义 |
| --- | --- | --- |
| `curl --socks5-hostname 127.0.0.1:10808 https://github.com` | 成功 | WSL localhost 能访问 v2rayN |
| `curl --socks5-hostname 10.18.0.1:10808 https://github.com` | 失败 | WSL 网关 IP 不能访问 v2rayN |
| `netstat -ano \| findstr 10808` | 只显示 `127.0.0.1:10808` | v2rayN 没有对 Docker bridge 可访问地址开放 |
| `docker --network=pg-network -e HTTP_PROXY=127.0.0.1:...` | 失败 | 容器里的 localhost 是容器自己 |
| `--network host` | 可访问代理 | 只适合诊断，不适合作为三容器最终网络结构 |

