<!-- auto-mas:i18n { "display_name_i18n": { "zh_CN": "SignFlow 游戏社区", "en": "SignFlow Community" }, "description_i18n": { "zh_CN": "游戏社区核心插件：统一提供账号、平台协议与社区数据门面，供签到、日常便笺、抽卡记录与 Token 插件复用。", "en": "Core plugin for game communities: accounts, platform protocols and the community data facade reused by sign-in, daily notes, gacha records and token plugins." }, "tags_i18n": { "zh_CN": ["游戏社区", "核心", "账号"], "en": ["community", "core", "accounts"] } } -->

<h1 align="center">AUTO-MAS · SignFlow 游戏社区</h1>

<p align="center">管理游戏社区账号，安排自动签到并查看签到结果。</p>

<p align="center">
  <a href="https://github.com/AUTO-MAS-Project/auto-mas-plugin-suite-signflow/stargazers"><img alt="Stars" src="https://img.shields.io/github/stars/AUTO-MAS-Project/auto-mas-plugin-suite-signflow?style=flat-square"></a>
  <a href="https://github.com/AUTO-MAS-Project/auto-mas-plugin-suite-signflow/forks"><img alt="Forks" src="https://img.shields.io/github/forks/AUTO-MAS-Project/auto-mas-plugin-suite-signflow?style=flat-square"></a>
  <a href="https://github.com/AUTO-MAS-Project/auto-mas-plugin-suite-signflow/commits/main"><img alt="最近提交" src="https://img.shields.io/github/last-commit/AUTO-MAS-Project/auto-mas-plugin-suite-signflow?style=flat-square"></a>
  <a href="https://github.com/AUTO-MAS-Project/auto-mas-plugin-suite-signflow/graphs/contributors"><img alt="贡献人数" src="https://img.shields.io/github/contributors/AUTO-MAS-Project/auto-mas-plugin-suite-signflow?style=flat-square"></a>
  <a href="https://github.com/AUTO-MAS-Project/auto-mas-plugin-suite-signflow/actions/workflows/ci.yml"><img alt="CI" src="https://img.shields.io/github/actions/workflow/status/AUTO-MAS-Project/auto-mas-plugin-suite-signflow/ci.yml?style=flat-square"></a>
  <a href="https://pypi.org/project/auto-mas-signflow/"><img alt="PyPI" src="https://img.shields.io/pypi/v/auto-mas-signflow?style=flat-square"></a>
  <a href="https://github.com/AUTO-MAS-Project/auto-mas-plugin-suite-signflow/blob/main/LICENSE"><img alt="许可证" src="https://img.shields.io/github/license/AUTO-MAS-Project/auto-mas-plugin-suite-signflow?style=flat-square"></a>
</p>

<!-- maintainers:start -->
**主要负责人**　[@Lance0174](https://github.com/Lance0174)
<!-- maintainers:end -->

## 功能介绍

在一个工作台中管理多个游戏社区账号，设置签到时间、手动签到并查看当天的结果。按需安装日常便笺、抽卡记录或 Token 获取插件，三个附属插件共用这里的账号。

## 首次使用

1. 从 AUTO-MAS 插件中心安装并启用「SignFlow 游戏社区」，打开「工具」中的 SignFlow。
2. 新建社区账号，选择平台并填入凭证。
3. 先执行一次「立即签到」，核对结果，再设置自动签到时间和兜底时间。

核心插件以工具插件身份在工具箱提供一个带签到状态 TAG 的标签页：单页工作台只保留
签到设置（启用游戏社区、签到时间、兜底时间）、社区账号（立即签到、新建账号、填入凭证）
与活动标签页（签到结果、便笺、抽卡记录、凭据维护）。扫码、账密、短信等 Token 获取
渠道与可选的「获取 Cookie」都在「填入凭证」弹窗里；完整说明见仓库根目录 README。

## 问题反馈

遇到问题或有功能建议，请前往 [AUTO-MAS 主仓 Issues](https://github.com/AUTO-MAS-Project/AUTO-MAS/issues) 反馈。

## 参与贡献

先阅读[插件开发与调试](https://doc.auto-mas.top/developer/plugins/fundamentals/develop.html)。插件源码位于 [src](https://github.com/AUTO-MAS-Project/auto-mas-plugin-suite-signflow/tree/main/packages/signflow/src)，SDK 和第三方依赖见 [pyproject.toml](https://github.com/AUTO-MAS-Project/auto-mas-plugin-suite-signflow/blob/main/packages/signflow/pyproject.toml)。构建和发布步骤见[仓库首页](https://github.com/AUTO-MAS-Project/auto-mas-plugin-suite-signflow)。历次更新见[更新日志](https://github.com/AUTO-MAS-Project/auto-mas-plugin-suite-signflow/blob/main/CHANGELOG.md)。

<details>
<summary>开发、测试与发布说明</summary>

本插件对外提供服务名如下，附属插件按需声明，未启用本插件时它们无法启用：

| 服务名 | 内容 |
| --- | --- |
| `signflow.community` | 账号与凭据门面（平台字段清单以本体内置注册表为准） |
| `signflow.skland.roles` | 异步返回明日方舟角色的账号组标识、游戏 UID 和昵称 |
| `signflow.skland.progression` | 按账号组标识和游戏 UID 异步查询已绑定角色的干员练度及采集时间，凭据由核心插件管理 |
| `signflow.sign` | 签到执行入口 `run_sign_in(force)`，供工具页触发器与宿主接线调用 |
| `signflow.notes` | 由日常便笺附属插件提供（自带采集、缓存与串行锁），核心插件代发 `POST /api/plugin/signflow/notes/query` |
| `signflow.cookie` | 可选 Cookie 获取插件提供；装上后「填入凭证」弹窗对应凭据旁显示「获取 Cookie」按钮 |

插件由 AUTO-MAS 插件市场安装，不需要手工拷贝文件。源码联调时把本仓库里的
包目录链接到 `AUTO-MAS/plugins/` 下即可：

```powershell
python scripts/link_dev.py --auto-mas D:\GitHub\AUTO-MAS
```

</details>

## 关于

### 特别鸣谢

- 感谢 [AUTO-MAS](https://github.com/AUTO-MAS-Project/AUTO-MAS) 社区维护原有的游戏社区账号和签到实现。

第三方来源与授权说明见 [NOTICE.md](https://github.com/AUTO-MAS-Project/auto-mas-plugin-suite-signflow/blob/main/NOTICE.md)。

### 贡献者

感谢以下贡献者对本项目做出的贡献

<a href="https://github.com/AUTO-MAS-Project/auto-mas-plugin-suite-signflow/graphs/contributors">

  <img src="https://contrib.rocks/image?repo=AUTO-MAS-Project/auto-mas-plugin-suite-signflow" />

</a>

### Star History

[![仓库 Star 趋势](https://api.star-history.com/chart?repos=AUTO-MAS-Project/auto-mas-plugin-suite-signflow&type=date)](https://www.star-history.com/?repos=AUTO-MAS-Project/auto-mas-plugin-suite-signflow&type=date)

### 官方社区

欢迎加入 AUTO-MAS 项目组官方社群！

- QQ 交流群：[957750551](https://qm.qq.com/q/bd9fISNoME)
- QQ 开发者交流群：[1094208135](https://qm.qq.com/q/MJYbfjwScM)
- Telegram：[@AUTO_MAS_top](https://t.me/AUTO_MAS_top)
