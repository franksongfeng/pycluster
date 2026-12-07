# PyCluster 指南

**PyCluster** 是一个轻量级的 Python Web 管理平台，旨在帮助开发者快速构建小型但功能完整的异步 Web 服务。它将 **Tornado** 的高性能异步能力与 **PyWebIO** 的快速 UI 组件相结合，显著简化了现代 Web 应用的开发流程，尤其适合熟悉 Python 并希望避免前后端分离复杂性的开发者。

------

## 一、核心功能

PyCluster 提供了以下关键特性：

- **🐍 全 Python 技术栈**：前端和后端均使用纯 Python 开发，无需切换语言或框架。
- **📦 类即服务（Class as a Service, CaaS）**：每个服务都被封装为一个独立的类，便于复用和管理。
- **🌐 简单的生命周期管理**：通过依赖关系管理服务的创建、启动和停止等生命周期操作。
- **⚡ 异步编程**：基于 Tornado 久经考验的协程能力，提供高性能的异步处理。
- **🗄️ 数据库支持**：存储模块通过 Tortoise ORM 支持 SQLite 和 PostgreSQL。部署脚本可将集群的 SQLite 数据库和插件备份到宿主机。
- **🔒 安全增强**：原生支持 SSL/TLS 证书，保障通信安全。

------

## 二、用途与适用场景

PyCluster 适合以下场景：

- **快速原型开发**：需要快速搭建一个带有 UI 的异步 Web 服务，验证想法。
- **小型管理平台**：构建轻量级的后台管理工具或内部服务。
- **微服务/服务编排**：利用“类即服务”和生命周期管理能力，组织多个独立服务。
- **异步任务处理**：需要利用 Tornado 协程处理高并发或异步任务的场景。

------

## 三、结构

PyCluster 的项目结构清晰，采用模块化设计：

- **核心模块**（`pycluster.py`、`service.py`、`store.py`、`constants.py`）位于主包根目录。
- **插件系统**（`plugins/`）支持 从`Manager`自定义派生插件类。`administrator`等插件可独立包含测试和静态资源。
- **示例代码**（`demo/`）覆盖多种使用场景，便于快速上手。
- **部署脚本**（`deploy/*.sh`）负责容器集群的构建、镜像推送与拉取、部署、备份和删除。操作方式见 [容器部署指南](DOCKER.md)。

插件的 `static/` 子目录会通过 `GET /static/<path>` 直接暴露（例如 `plugins/foo/static/logo.png` → `/static/logo.png`）；经 Caddy 部署时对外地址是 `/<cluster>/<id>/static/<path>`，页面里请使用相对路径（如 `static/logo.png`）。该目录公开可读，不要放密钥等敏感文件。

主程序包内部按功能划分了多个子目录和模块。

| 名称             | 类型 | 说明                       |
| :--------------- | :--- | :------------------------- |
| `demo/`          | 目录 | 示例代码目录               |
| `docs/`          | 目录 | 附加信息目录               |
| `plugins/`       | 目录 | 插件目录，包含核心插件实现  |
| `static/`        | 目录 | 静态文件目录               |
| `__init__.py`    | 文件 | 包初始化文件               |
| `__main__.py`    | 文件 | `python -m pycluster` 的服务进程入口 |
| `__version__.py` | 文件 | 版本信息文件               |
| `constants.py`   | 文件 | 公共常量定义文件           |
| `store.py`         | 文件 | SQL应用接口和对象关系映射文件 |
| `service.py`     | 文件 | 生成 systemd 单元并管理服务和 socket 的内部模块 |
| `pycluster.py`    | 文件 | Web 请求处理、应用编程接口和插件基类 |

服务状态通过 `Store` 存取。`getValues()` 默认读取未分组的键值，子服务列表使用 `getValues(agg="Children")`。新增记录使用 `addValue()`，更新已有记录使用 `updateValue()`。分组、字段和返回值见 [Store 技术文档](pycluster/docs/TD.md#store)。

父服务可通过 `/proxy/<子服务 ID>/<路径>` 转发普通 HTTP、SSE 和 WebSocket。直接访问和经 Caddy 访问的示例见 [子服务代理](pycluster/docs/TD.md#子服务代理)。

------

## 四、项目信息

- **许可证**：Apache-2.0
- **作者**：Song Feng
- **联系方式**：43217183@qq.com
- **仓库地址**：https://github.com/franksongfeng/pycluster

------

