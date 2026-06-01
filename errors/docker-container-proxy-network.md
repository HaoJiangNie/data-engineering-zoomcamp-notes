# Docker 容器访问 WSL/Windows 本机代理失败问题

日期：2026-06-01

## 背景

在 WSL Ubuntu 中测试 Docker 容器访问外网，创建了一个测试镜像：

```bash
docker build -t container-net-probe:local .
```

测试脚本会检查：

- DNS 解析
- TCP 443 连接
- HTTPS GET 请求
- 响应大小、Content-Type、短 SHA-256 摘要

默认容器网络下，`github.com` 和 `api.github.com` 正常，但 `raw.githubusercontent.com` 明显慢。

## 现象

默认 Docker bridge 网络直连：

```bash
docker run --rm container-net-probe:local https://github.com https://api.github.com https://raw.githubusercontent.com
```

结果大致如下：

```text
github.com:
  TCP about 150 ms
  HTTP about 638 ms

api.github.com:
  TCP about 134 ms
  HTTP about 371 ms

raw.githubusercontent.com:
  TCP about 8.1 s
  HTTP about 7.1 s
```

结论：容器不是断网，DNS 也不是主要问题。慢点集中在 `raw.githubusercontent.com` 这条链路。

## 第一次代理设置为什么失败

最开始尝试给默认 bridge 容器传入代理：

```bash
docker run --rm \
  -e HTTPS_PROXY=http://host.docker.internal:10809 \
  -e HTTP_PROXY=http://host.docker.internal:10809 \
  container-net-probe:local https://raw.githubusercontent.com
```

失败结果：

```text
Proxy environment:
  HTTP_PROXY=http://host.docker.internal:10809
  HTTPS_PROXY=http://host.docker.internal:10809

[FAIL] http [Errno 111] Connection refused
```

`Connection refused` 的含义是：容器尝试连接代理地址，但目标端口拒绝连接。也就是说，失败点不是 GitHub，而是容器无法通过 `host.docker.internal:10809` 连到代理服务。

## 三层网络视角

这个问题的关键是：`127.0.0.1` 在不同网络命名空间里含义不同。

### 1. WSL 视角

WSL 中有这些代理环境变量：

```text
HTTP_PROXY=http://127.0.0.1:10809
HTTPS_PROXY=http://127.0.0.1:10809
```

测试 WSL 直接访问代理：

```bash
curl -I -x http://127.0.0.1:10809 https://raw.githubusercontent.com
```

返回：

```text
HTTP/1.1 200 Connection established
HTTP/2 301
```

说明 WSL 里访问 `127.0.0.1:10809` 是可用的。

但是：

```bash
ss -ltnp | grep 10809
```

没有输出。

这说明代理服务大概率不是一个真正跑在 WSL Linux 内部、监听 WSL socket 的进程，而是 Windows 侧代理通过 WSL localhost 转发暴露出来的。

### 2. Docker bridge 容器视角

默认 Docker bridge 网络下，容器有自己的网络命名空间。

在这种模式里：

```text
容器里的 127.0.0.1 = 容器自己
```

不是 WSL，也不是 Windows。

所以如果容器里写：

```text
HTTP_PROXY=http://127.0.0.1:10809
```

它会尝试连接容器自己内部的 `10809` 端口，通常没有服务。

于是改用：

```text
HTTP_PROXY=http://host.docker.internal:10809
```

但这次仍然失败，说明在当前环境里，`host.docker.internal:10809` 并没有映射到那个可用的 WSL localhost 代理入口，或者 Windows 代理没有监听 Docker bridge 能访问的地址。

因此关系是：

```text
WSL -> 127.0.0.1:10809                  能通
Docker bridge -> host.docker.internal:10809   不通
```

这两条不是同一条网络路径。

### 3. Docker host 网络视角

使用 host 网络：

```bash
docker run --rm --network host \
  -e HTTP_PROXY=http://127.0.0.1:10809 \
  -e HTTPS_PROXY=http://127.0.0.1:10809 \
  container-net-probe:local https://raw.githubusercontent.com
```

结果：

```text
DNS about 33 ms
TCP about 149 ms
HTTP about 1102 ms
Overall: PASS
```

使用 `--network host` 后，容器共享宿主侧网络视角。在当前 WSL/Linux Docker Engine 场景下，容器里的 `127.0.0.1:10809` 可以走到 WSL/Windows localhost 代理路径。

所以关系变成：

```text
Docker host network -> 127.0.0.1:10809   能通
```

## 最终结论

刚开始给容器设置代理失败，不是因为 Dockerfile、DNS、GitHub 或代理账号有问题。

根因是：

```text
代理只在 WSL/Windows 的 localhost 路径可用；
默认 Docker bridge 容器访问不到这个 localhost 代理入口；
host.docker.internal:10809 在当前环境里也没有连到可用代理。
```

`--network host` 成功，是因为它改变了容器的网络视角，让容器可以使用：

```text
127.0.0.1:10809
```

这个 WSL/Windows localhost 代理入口。

## 推荐运行方式

对需要访问 GitHub raw 或其他外网资源的临时容器，使用：

```bash
docker run --rm --network host \
  -e HTTP_PROXY=http://127.0.0.1:10809 \
  -e HTTPS_PROXY=http://127.0.0.1:10809 \
  <image> ...
```

对当前测试镜像：

```bash
docker run --rm --network host \
  -e HTTP_PROXY=http://127.0.0.1:10809 \
  -e HTTPS_PROXY=http://127.0.0.1:10809 \
  container-net-probe:local https://raw.githubusercontent.com
```

## Docker Compose 写法

在当前 WSL/Linux Docker Engine 场景，可以写：

```yaml
services:
  app:
    network_mode: host
    environment:
      HTTP_PROXY: http://127.0.0.1:10809
      HTTPS_PROXY: http://127.0.0.1:10809
```

## 不使用 host 网络的替代方案

如果不想使用 `--network host`，需要让代理监听 Docker bridge 容器可访问的地址。

思路：

1. 在 Windows 代理软件里开启 `Allow LAN` / `允许局域网连接`。
2. 确认 WSL 网关：

```bash
ip route | grep default
```

本次环境中看到：

```text
default via 10.18.0.1 dev eth1 proto kernel metric 45
```

3. 测试：

```bash
curl -I -x http://10.18.0.1:10809 https://raw.githubusercontent.com
```

4. 如果能通，再让 bridge 容器使用：

```bash
docker run --rm \
  -e HTTP_PROXY=http://10.18.0.1:10809 \
  -e HTTPS_PROXY=http://10.18.0.1:10809 \
  <image> ...
```

也可以再测试：

```bash
docker run --rm \
  -e HTTP_PROXY=http://host.docker.internal:10809 \
  -e HTTPS_PROXY=http://host.docker.internal:10809 \
  <image> ...
```

如果仍然 `Connection refused`，说明代理还没有监听到 Docker bridge 可访问的地址。

## 快速判断表

| 命令 | 结果含义 |
| --- | --- |
| `curl -I -x http://127.0.0.1:10809 https://raw.githubusercontent.com` 成功 | WSL localhost 代理可用 |
| `ss -ltnp \| grep 10809` 没输出 | 代理可能不在 WSL 内部监听，而是 Windows localhost 转发 |
| bridge 容器使用 `host.docker.internal:10809` 返回 `Connection refused` | 容器访问不到该代理入口 |
| host 网络容器使用 `127.0.0.1:10809` 成功 | 该环境适合用 `--network host` 走本机代理 |

