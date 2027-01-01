# 林园公开仓库增量加密交付：离线设计（不启用生产）

范围：继续使用公开仓库和标准 Linux Runner；旧库存和当前出片不变。三项原型测试仅使用合成无声画面、临时 key 和假配置。没有生产密钥，也不改变线上工作流。已公开的旧历史无法靠未来加密收回。

## 新交付约定

1. 生产端仍先通过 compact_delivery.py 对实际 MP4、封面、ASS、身份、观点完整性等原有门禁逐项验证，保留原始文件和指纹。通过后才封装。使用标准 age X25519 recipient 加密，每一 part 独立密文并使用不暴露标题/来源的成员名；目录索引也加密。生产端只有 public recipient，不需要解密 identity。
2. 将来通过原授权的 main/生产 workflow 保存不可变交付收据：仓库、workflow 路径、run ID、commit SHA、slug、artifact ID、版本、GitHub artifact digest（可用且核实后）、加密 index 密文/明文校验和、逐 part 的校验和绑定。发布和库存必须比对已经登记的受信任 dispatch + GitHub 同仓、main、已批准工作流/事件/commit 和 artifact identity。仅有公钥加密不代表作者可信；严禁依据任意用户提供的 manifest、同名 artifact 或未授权 PR 认为可发布。
3. 旧交付显式 legacy-zip-v1；新交付明确 age-zip-v1，失败不可退回同名明文、低质量库存或其他 artifact。仅在独立准备验证并切换后新增稿走新格式。原库存自然消耗，发布前独立旧格式校验保持不变。发布和验收需要读取原始 MP4 的地方仍必须实际解密并验证，不能仅凭摘要放行。
4. 使用权限最小的 secret/identity：仅可信的库存验证和发布消费步骤能获得解密 key；不提供给第三方动作、依赖安装、构建、测试、PR 或 artifact 缓存。私钥不出临时权限 0600 文件，解密失败清理，勿上传或输出明文。跨 FC 备用取件亦需安全分发或先保留不切换，不在未核实的情况下关闭备用通道。轮换时新旧 key ID 并存到旧密文消耗完，既有 key 不显示。

## 实际消费路径与改造边界

| 现有组件 | 当前角色 | 新交付增量兼容要求 |
|---|---|---|
| `linyuan/compact_delivery.py` + `.github/workflows/linyuan-produce-cn.yml` | 完成原字节复制、全量质量门禁，上传 `deliver-*`，可选 Release 镜像 | 在完整校验后生成密文，原有质量证据不弱化；新加密稿禁止明文 Release 镜像。旧稿保持原布局，不重产。 |
| `linyuan/source_supply.py` (`find_deliveries`, `ordered_transfers`, `validate_part`) | 依据已登记批次与实际附件，下载并解包，检查真实 MP4/ASS/封面、身份等 | 从受信任 receipt 识别格式、只解密核定的成员，保留实际质量校验、计数/expiry、去重和规则版本。解密不可用作可重试阻塞而非质量不合格。 |
| `linyuan/fc/index.py` (`download_inventory_range_part`, `download_inventory_part`, `download_reviewed_zip`) 和 `linyuan/artifact_range.py` | 通过可信 artifact 取必要 ZIP 成员；range 不可用可在原预算内取整 ZIP | 加密 index + 分 part 密文，保留按需取单 part、原超时与重试/断点机制。必须实际测试 GitHub signed ZIP range；整包加密原型不证明该优化。密文可缓存，明文仅当次临时目录。 |
| `linyuan/fc/publish_on_runner.py`、`.github/workflows/linyuan-publish-runner.yml` | 日更限额、补位、安全投稿、实际公开回读 | 在原下载门禁前接双格式读取，B站Cookie只注入必要的投稿/回读步骤，保持锁、频率、每日上限、公开验收。 |
| `linyuan/private_bundle.py`、`linyuan/private_delivery.py`、`fc/index.py` legacy Release / fast part / historical manual paths | 私有 Release 或旧稿兼容入口 | 不改历史旧任务；新格式不得绕过门禁进入旧明文镜像。FC备用路径需单独测试兼容、包版本和网络/费用。 |
| `mother-media-*`、`raw-asr-*`、`editorial-*`、`render-evidence-*`、`debug-*` 及本地/跨 run 缓存 | 原始视频、转写、未发布内容和中间证据 | 这些同样会泄露，不能只封 `deliver-*`。分开识别复用消费者，不泄露 raw prompt/URL/未发布稿；新生产不上传未授权明文副本。保留必要脱敏的状态与证据。 |
| 公开 `site/stats.json`、`site/creator_metrics.json`、`source_inventory`、`fc_state` 与生产日志 | 监控、调度、对标看板 | 不在此轮更改；划分公开统计、机密内部元数据及调度必需字段，保留已发公开信息，不在公共 ledger 暴露未发标题、细颗粒运营和源地址。 |

## 核心策略隔离

先分离可版本化、公钥加密的结构化策略与提示配置（严格 schema、版本、可信配置签名/批准记录、哈希校验；不能把公众可上传的密文当授权）。未来若需要私有代码模块，使用经授权独立访问控制、受信任版本审查，不能从公开 artifact 解密任意脚本然后执行，也不靠加密规避平台政策。已公开代码不声称重新私密化。

## 上线门槛

- 合成：真实 Actions 上传/下载，错 key、密文篡改、错误 receipt、不支持版本、替换 part 均失败闭合；旧和新文件字节一致；独立 part reader 测试。下一步真实传输测试应验证按范围只取目标成员，不用模拟替代网络结果。
- 两周备稿进行中仅维持隔离分支，不切 main。后续待库存与另一个 Agent 稳定：原生产/发布/库存的实际只读验证通过，双格式测试、所需 secret 配置与 key轮换、FC 与缓存回归均通过，再批准新内容切换。一次受控合成或已授权测试不投稿，保持原门禁。观察下一次真实正常发布，不能重发补档或回退明文。
- 保持公开仓库的计算策略；仅适当的程序产物作为仓库工作流文件，遵守 GitHub 的存储和使用条款。测试不承诺新存储、FC、解密资源一定免费。

### Signed ZIP 实际范围下载验证（2027-01-01 19:39 BJT）

[运行 53133187967](https://github.com/fastisrealslow/bilingual-subtitle-burner/actions/runs/53133187967) 的 synthetic/range-proof 两个 job 均成功。两个 8 MiB 随机二进制合成 ZIP 分别加密，加密索引和成员通过真实 GitHub artifact 上传，REST 短期签名 URL 使用现有 `RangeFile` 实际按 HTTP 206 获取 index 及 part-001；哈希一致且未读取另一 part。相同密文进行压缩级别 0/6 对比：

| 外层 ZIP 压缩 | 压缩存储字节 | 实际读取字节 | 实际范围下载+验签耗时 | 开始上传至成功的时间 |
|---|---:|---:|---:|---:|
| 0 | 16,782,982 | 8,391,933 | 0.759s | 0.598s |
| 6 | 16,788,117 | 8,394,503 | 0.816s | 0.921s |

单次同 Runner 小样本测试说明无需重新压缩密文且可只取约 50% 外层 ZIP。未来新密文 artifact 推荐 compression-level: 0（[官方说明](https://github.com/actions/upload-artifact#altering-compressions-level-speed-v-size)）；不据此估算真实视频/FC 时延及费用。真实质量门禁、跨 FC 备用取件、受信任 receipt 和密钥分发仍须另行验证。原始生产保留期不变。外部可见的 artifact 名称、大小、上传时间不得泄露未发标题或 URL。
