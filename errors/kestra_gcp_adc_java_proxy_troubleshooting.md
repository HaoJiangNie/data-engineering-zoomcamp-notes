# Kestra 连接 GCP BigQuery 失败：Java 代理未生效

## 问题背景

在 Data Engineering Zoomcamp 的 `02-workflow-orchestration` 部分，我尝试让本地 Docker Compose 里的 Kestra 连接 GCP BigQuery。

因为 GCP 不允许我创建 Service Account JSON key，所以我改用本地 ADC：

```bash
gcloud auth login
gcloud auth application-default login
gcloud config set project mikata-dez
gcloud auth application-default set-quota-project mikata-dez
```

在 WSL 里测试 BigQuery 是成功的：

```bash
bq query --use_legacy_sql=false 'SELECT 1 AS test'
```

输出：

```text
+------+
| test |
+------+
|    1 |
+------+
```

说明 WSL 本机的 GCP CLI、ADC 和 BigQuery 权限都没有问题。

---

## Kestra 容器里的配置

在 `docker-compose.yml` 的 `kestra` service 里挂载 ADC 文件：

```yaml
volumes:
  - kestra_data:/app/storage
  - /var/run/docker.sock:/var/run/docker.sock
  - kestra_tmp:/tmp/kestra-wd
  - ${HOME}/.config/gcloud/application_default_credentials.json:/tmp/gcp-adc.json:ro
```

并设置环境变量：

```yaml
environment:
  GOOGLE_APPLICATION_CREDENTIALS: "/tmp/gcp-adc.json"

  HTTP_PROXY: "http://host.docker.internal:10808"
  HTTPS_PROXY: "http://host.docker.internal:10808"
  http_proxy: "http://host.docker.internal:10808"
  https_proxy: "http://host.docker.internal:10808"
  NO_PROXY: "localhost,127.0.0.1,pgdatabase,pgadmin,kestra,kestra_postgres"
  no_proxy: "localhost,127.0.0.1,pgdatabase,pgadmin,kestra,kestra_postgres"
```

---

## 失败现象

Kestra 里运行 BigQuery test flow：

```yaml
id: test_gcp_adc
namespace: zoomcamp

tasks:
  - id: test_bigquery
    type: io.kestra.plugin.gcp.bigquery.Query
    projectId: mikata-dez
    sql: |
      SELECT "from_kestra_container_20260610_unique" AS source
```

失败日志：

```text
Starting query: SELECT "from_kestra_container_20260610_unique" AS source

WARN Error query on create job with errors:
[
 - 
]

WARN Cancelled retrying, unknown exception type class java.lang.NullPointerException
ERROR Cannot invoke "java.util.List.stream()" because "errors" is null
```

重点是：BigQuery Job History 里没有这条 query 的记录。

这说明 Kestra 并没有成功创建 BigQuery job。

---

## 排查过程

### 1. WSL 本机 BigQuery 测试成功

```bash
bq query --use_legacy_sql=false 'SELECT 1 AS test'
```

结果成功，说明本机 GCP 认证没问题。

---

### 2. 检查 Kestra 容器能否看到 ADC 文件

```bash
docker compose exec kestra sh -lc 'ls -l $GOOGLE_APPLICATION_CREDENTIALS && echo $GOOGLE_APPLICATION_CREDENTIALS'
```

输出类似：

```text
-rw------- 1 kestra kestra 387 Jun  9 08:34 /tmp/gcp-adc.json
/tmp/gcp-adc.json
```

说明 ADC 文件已经成功挂载进 Kestra 容器。

---

### 3. 检查 ADC 文件类型和 quota project

在 Kestra 容器里运行：

```bash
grep -o '"type"[[:space:]]*:[[:space:]]*"[^"]*"' /tmp/gcp-adc.json
grep -o '"quota_project_id"[[:space:]]*:[[:space:]]*"[^"]*"' /tmp/gcp-adc.json
```

输出：

```text
"type": "authorized_user"
"quota_project_id": "mikata-dez"
```

说明 ADC 文件有效，并且 quota project 已经设置好。

---

### 4. 检查容器代理

在 Kestra 容器里运行：

```bash
env | grep -i proxy
getent hosts host.docker.internal
curl -I https://bigquery.googleapis.com
```

结果：

```text
HTTPS_PROXY=http://host.docker.internal:10808
HTTP_PROXY=http://host.docker.internal:10808
...
10.18.27.131    host.docker.internal

HTTP/1.1 200 Connection established
HTTP/2 404
```

`HTTP/2 404` 不是问题，因为直接访问 `https://bigquery.googleapis.com` 的根路径本来就可能返回 404。

关键是：

```text
HTTP/1.1 200 Connection established
```

说明容器通过代理访问 Google API 是通的。

---

## 根本原因

问题不是 GCP 凭证，也不是 Docker 容器网络本身。

真正原因是：

> `curl` 会自动使用 `HTTP_PROXY` / `HTTPS_PROXY` 环境变量，但是 Kestra 是 Java 程序，Java 进程不一定会自动使用这些 proxy 环境变量。

所以虽然容器里 `curl` 可以访问 Google API，但 Kestra 的 Java BigQuery plugin 没有正确走代理，导致 BigQuery job 根本没有创建成功。

---

## 解决方法

在 `docker-compose.yml` 的 `kestra` service 的 `environment:` 里添加 JVM 代理参数：

```yaml
JAVA_TOOL_OPTIONS: "-Djava.net.useSystemProxies=true -Dhttp.proxyHost=host.docker.internal -Dhttp.proxyPort=10808 -Dhttps.proxyHost=host.docker.internal -Dhttps.proxyPort=10808 -Dhttp.nonProxyHosts=localhost|127.0.0.1|pgdatabase|pgadmin|kestra|kestra_postgres"
```

完整示例：

```yaml
environment:
  GOOGLE_APPLICATION_CREDENTIALS: "/tmp/gcp-adc.json"

  HTTP_PROXY: "http://host.docker.internal:10808"
  HTTPS_PROXY: "http://host.docker.internal:10808"
  http_proxy: "http://host.docker.internal:10808"
  https_proxy: "http://host.docker.internal:10808"
  NO_PROXY: "localhost,127.0.0.1,pgdatabase,pgadmin,kestra,kestra_postgres"
  no_proxy: "localhost,127.0.0.1,pgdatabase,pgadmin,kestra,kestra_postgres"

  JAVA_TOOL_OPTIONS: "-Djava.net.useSystemProxies=true -Dhttp.proxyHost=host.docker.internal -Dhttp.proxyPort=10808 -Dhttps.proxyHost=host.docker.internal -Dhttps.proxyPort=10808 -Dhttp.nonProxyHosts=localhost|127.0.0.1|pgdatabase|pgadmin|kestra|kestra_postgres"
```

然后重启 Kestra：

```bash
docker compose down
docker compose up -d
```

确认 Java proxy 参数已经进入容器：

```bash
docker compose exec kestra sh -lc 'echo $JAVA_TOOL_OPTIONS'
```

---

## 为什么不能用 127.0.0.1:10808？

在 WSL 主机里，代理地址是：

```text
127.0.0.1:10808
```

但是在 Docker 容器里面：

```text
127.0.0.1 = 容器自己
```

它不是 WSL 主机，也不是 Windows 主机。

所以 Kestra 容器要访问宿主机上的代理，需要用：

```text
host.docker.internal:10808
```

---

## 最终结果

添加 `JAVA_TOOL_OPTIONS` 后，Kestra BigQuery task 成功运行。

结论：

```text
WSL gcloud / bq 使用 ADC 成功
Kestra 容器成功挂载 ADC
Kestra 容器代理本身可用
但 Java/Kestra 需要额外设置 JVM proxy 参数
```

---

## 最终可用配置总结

### ADC 挂载

```yaml
volumes:
  - ${HOME}/.config/gcloud/application_default_credentials.json:/tmp/gcp-adc.json:ro
```

### GCP 凭证环境变量

```yaml
GOOGLE_APPLICATION_CREDENTIALS: "/tmp/gcp-adc.json"
```

### 普通代理环境变量

```yaml
HTTP_PROXY: "http://host.docker.internal:10808"
HTTPS_PROXY: "http://host.docker.internal:10808"
http_proxy: "http://host.docker.internal:10808"
https_proxy: "http://host.docker.internal:10808"
NO_PROXY: "localhost,127.0.0.1,pgdatabase,pgadmin,kestra,kestra_postgres"
no_proxy: "localhost,127.0.0.1,pgdatabase,pgadmin,kestra,kestra_postgres"
```

### Java 代理参数

```yaml
JAVA_TOOL_OPTIONS: "-Djava.net.useSystemProxies=true -Dhttp.proxyHost=host.docker.internal -Dhttp.proxyPort=10808 -Dhttps.proxyHost=host.docker.internal -Dhttps.proxyPort=10808 -Dhttp.nonProxyHosts=localhost|127.0.0.1|pgdatabase|pgadmin|kestra|kestra_postgres"
```

---

## 记忆点

- `gcloud` / `bq` 在 WSL 成功，不代表 Docker 容器里的 Java 应用一定成功。
- `curl` 在容器里成功，不代表 Java 程序一定使用了同样的代理。
- Java 程序最好显式设置 `JAVA_TOOL_OPTIONS`。
- Docker 容器访问宿主机代理时，应使用 `host.docker.internal`，不要用 `127.0.0.1`。
- BigQuery Job History 没有记录，通常说明 job 根本没有成功创建。
