# NOTICE

SignFlow 是 AUTO-MAS 项目的游戏社区插件集合，以 AGPL-3.0-or-later 发布。

## 上游与来源

SignFlow 的目标是把既有的 AUTO-MAS 游戏社区能力从主仓拆分为插件。代码来源：

| 来源 | 说明 | 许可 |
| --- | --- | --- |
| [AUTO-MAS](https://github.com/AUTO-MAS-Project/AUTO-MAS) | 游戏社区账号、平台协议与签到编排的原始实现 | AGPL-3.0-or-later |
| [Better-MAS-Tools](https://github.com/Lance0174/Better-MAS-Tools) | 日常便笺、抽卡记录、Token 获取的功能实现与界面参考 | AGPL-3.0 |

从以上两个仓库移植的每个文件都会在文件头标注来源。

Better-MAS-Tools 自身记录的上游（移植其抽卡、扫码与账号相关实现时一并遵守）：

| 来源 | 用途 | 许可 |
| --- | --- | --- |
| [Womsxd/MihoyoBBSTools](https://github.com/Womsxd/MihoyoBBSTools) | 米游社社区协议 | MIT |
| [Womsxd/mihoyo_login](https://github.com/Womsxd/mihoyo_login) | 米游社扫码登录 | 见上游仓库 |
| [mxyooR/Kuro_login](https://github.com/mxyooR/Kuro_login) | 库街区短信登录与极验（滑块、图标识别）的实现 | MIT |
| [erzaozi/waves-plugin](https://github.com/erzaozi/waves-plugin) | 鸣潮抽卡记录协议 | AGPL-3.0 |
| [gxy12345/arknights-plugin](https://github.com/gxy12345/arknights-plugin) | 明日方舟角色授权与寻访记录协议 | MIT |
| [bhaoo/endfield-gacha](https://github.com/bhaoo/endfield-gacha) | 终末地抽卡记录协议 | 见上游仓库 |
| [Ljzd-PRO/nonebot-plugin-mystool](https://github.com/Ljzd-PRO/nonebot-plugin-mystool) | 米游社便笺协议 | MIT |
| [Scighost/Starward](https://github.com/Scighost/Starward) | 米游社凭据处理思路 | MIT |
| [TomyJan/Yunzai-Kuro-Plugin](https://github.com/TomyJan/Yunzai-Kuro-Plugin) | 库街区 API 整理 | 见上游仓库 |

## 日常便笺背景素材

核心插件 `packages/signflow/src/signflow/ui/assets/community-notes/` 随包保存五张游戏日常便笺标题背景（`*-background.webp`，来源与即日归属见同目录 `ATTRIBUTION.md`）。这些背景是用户提供的原便笺素材（游戏 Wiki 公开图片，经 AUTO-MAS 文档站 https://doc.auto-mas.top/community-notes/ 分发），复制自 Better-MAS-Tools（AGPL-3.0）的 `frontend/src/assets/community-notes/`；2026-11-14 的需求记录要求随应用离线保存五张背景用于便笺与活动卡片，并明确游戏图标不再充当背景。版权归原权利人，具体 Wiki 页面与图片许可记录待补齐；本仓库未将背景重新标注为 MIT，也未分发游戏图标文件。

## 数据来源

| 来源 | 用途 | 许可 |
| --- | --- | --- |
| [AKEData](https://github.com/Kengxxiao/ArknightsGameData) | 明日方舟卡池与物品数据 | 见上游仓库 |
| [ArknightsGameResource](https://github.com/yuanyan3060/ArknightsGameResource) | 明日方舟资源，运行期读取不复制 | AGPL-3.0 |
| [PRTS Wiki](https://prts.wiki) | 明日方舟资料 | CC BY-NC-SA 4.0 |
| ef-webview.hypergryph.com | 抽卡记录 Webview | 官方接口 |

## 第三方服务

| 服务 | 用途 | 说明 |
| --- | --- | --- |
| [极验 GeeTest](https://www.geetest.com/) | 库街区短信登录的人机验证 | 由用户浏览器完成，密钥随游戏社区官方页面下发 |
| [云码 jfbym](https://www.jfbym.com/) | 图标类验证码的可选自动识别 | 仅在用户自行填写密钥后启用，图片转发给该服务识别 |

## 免责声明

游戏社区凭据仅保存在用户本机，本插件不上传、不转发、不代管用户凭据。
账号密码、验证码与 Token 的使用风险由用户自行承担；请遵守各游戏与社区平台的用户协议。
