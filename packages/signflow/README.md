<!-- auto-mas:i18n { "display_name_i18n": { "zh_CN": "SignFlow 游戏社区", "en": "SignFlow Community" }, "description_i18n": { "zh_CN": "游戏社区核心插件：统一提供账号、平台协议与社区数据门面，供签到、日常便笺、抽卡记录与 Token 插件复用。", "en": "Core plugin for game communities: accounts, platform protocols and the community data facade reused by sign-in, daily notes, gacha records and token plugins." }, "tags_i18n": { "zh_CN": ["游戏社区", "核心", "账号"], "en": ["community", "core", "accounts"] } } -->

# SignFlow 游戏社区（核心插件）

SignFlow 是 AUTO-MAS 的游戏社区核心插件。它把账号、平台协议与社区数据访问收拢到一处，
供下面三个附属插件复用：

| 附属插件 | 发行包 | 作用 |
| --- | --- | --- |
| 日常便笺 | `auto-mas-signflow-notes` | 游戏内日常便笺（体力、委托、派遣等） |
| 抽卡记录 | `auto-mas-signflow-gacha` | 抽卡记录（首批仅明日方舟） |
| Token 获取 | `auto-mas-signflow-token` | 扫码 / 短信 / 账密获取社区 Token |

本插件对外提供服务名如下，附属插件按需声明，未启用本插件时它们无法启用：

| 服务名 | 内容 |
| --- | --- |
| `signflow.community` | 账号与凭据门面（平台字段清单以本体内置注册表为准） |
| `signflow.skland.roles` | 异步返回明日方舟角色的账号组标识、游戏 UID 和昵称 |
| `signflow.skland.progression` | 按账号组标识和游戏 UID 异步查询已绑定角色的干员练度及采集时间，凭据由核心插件管理 |
| `signflow.sign` | 签到执行入口 `run_sign_in(force)`，供工具页触发器与宿主接线调用 |
| `signflow.notes` | 由日常便笺附属插件提供（自带采集、缓存与串行锁），核心插件代发 `POST /api/plugin/signflow/notes/query` |
| `signflow.cookie` | 可选 Cookie 获取插件提供；装上后「填入凭证」弹窗对应凭据旁显示「获取 Cookie」按钮 |

## 工具页工作台

核心插件以工具插件身份在工具箱提供一个带签到状态 TAG 的标签页：单页工作台只保留
签到设置（启用游戏社区、签到时间、兜底时间）、社区账号（立即签到、新建账号、填入凭证）
与活动标签页（签到结果、便笺、抽卡记录、凭据维护）。扫码、账密、短信等 Token 获取
渠道与可选的「获取 Cookie」都在「填入凭证」弹窗里；完整说明见仓库根目录 README。

## 安装

插件由 AUTO-MAS 插件市场安装，不需要手工拷贝文件。源码联调时把本仓库里的
包目录链接到 `AUTO-MAS/plugins/` 下即可：

```powershell
python scripts/link_dev.py --auto-mas D:\GitHub\AUTO-MAS
```

## 许可证

AGPL-3.0-or-later。第三方来源与许可见 [NOTICE.md](https://github.com/AUTO-MAS-Project/SignFlow/blob/main/NOTICE.md)。
