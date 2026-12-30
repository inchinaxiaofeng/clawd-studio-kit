# Clawd Studio Kit 维护范围

- 本仓库维护安装与卸载、会话采集和 Hook、Web HUD 与本机 API、通知、待办数据和日报。服务测试使用 `python3 -B -m unittest discover -s tests`。
- [Glass Island](https://github.com/inchinaxiaofeng/GlassIsland) 维护 Clawd Float 的原生界面、共享岛、会话定位、应用身份、签名、权限引导、发布和回滚。这里不保留第二份 Swift 实现，服务安装、测试及升级不编译、签名、替换或重启原生应用。
- 跨项目修改以 [HUD 接口](FloatingPanel/README.md) 为边界。先核对请求与响应，兼容已部署版本，分别在各自仓库验证。申请系统权限的决定由用户本人作出。

## 正式发布

- 使用 `X.Y.Z` 和 `vX.Y.Z` 标签。不兼容变更升 X，兼容的功能新增或更新升 Y，仅修复 Bug 升 Z。低位归零，混合改动按最高影响升级。
- 仅 X、Y 的 GitHub 正式版自动发更新邮件。收件 Agent 可按本机授权更新到邮件指定的正式版。Z 版、合并、单推标签、草稿和预发布不发更新邮件。
