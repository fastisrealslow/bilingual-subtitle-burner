# 财经活动自动发现

北京时间 02:17、08:17、14:17、20:17 计划运行，GitHub Actions 可能延迟。无需本地 AI 或打开电脑。登录态仅在采集和投稿回查步骤用于只读访问 B 站。查看 [监控页](https://fastisrealslow.github.io/bilingual-subtitle-burner/log.html#activities) 或工作流摘要。

1. 先在投稿页用财经分区和行业通用词查找，合并推荐及搜索，再查账号任务、公开征稿前八页。发现阶段不读历史发布数据、活动名单和标题。话题必须有活动 ID，通过官方详情、绑定和分区检查。账号专属任务只输出匹配计数。接口失败与空集合分开记录。
2. 只读发现结果写完后，用线上发布器检查当前库存，剔除已发、需修封面、审核未过和过期记录。题材交集仅供参考。近三天的临时投稿也会根据账号、活动 ID 和话题名查官方动态，不能据此认定奖励到账。
3. 通过原有的活动清单交给正常排期。工作流不上传或编辑视频，不改变配额。自动配对最长保留 12 小时，且不得超过规则截止时间。发现故障不等于获得授权。
4. 监控页和工作流摘要展示提醒。不会通过账号向外发消息。公开快照不含账号任务明细。话题周期来自平台编辑限制提示，不可用作投稿截止时间。

## 普通官方话题自动参与

发现页通过分区、活动绑定、官方参与卡和截止时间复核后，生成有效期不超过 12 小时的 auto_topics。发布器按当时选中的成片重新匹配，扫描之后才入库的成片也可以命中。只挂一个相关话题，同时提交活动 ID 和话题标签。报名、定向任务、年度复盘、特定形式和其他受限活动不按此方式自动参加。仅挂话题不能保证奖励。

自制事实来自受控记录，不从标题或剪辑工作量推断。成片 SHA-256 对应 original_reviews，或者母片 SHA-256 对应 original_sources，后者还需 covers_non_synthetic_edits 为 true，明确自制证据覆盖该母片的非合成剪辑。两者均要求 self_made 为 true、synthetic_media 为 false 和非空 evidence。常规话题不必逐条维护活动编号与链接。已有 approved_rules 或 approved_topic_ids 限制仍然有效。回查失败、超时或绑定不符时，在提交前退回普通发稿。提交结果未知时保留原查重保护，不重传。

## 特殊活动的独立核验记录

在 linyuan/activity_topics.json 保留现有 campaigns。只有官方规则和自制凭证均已核实的成片才可配对。以下字段供上游核验记录使用，未提供时只发现和展示。严禁从标题或公开访谈截图推断自制。

- verified_rules 按十进制话题 ID 存放。每项必须包含官方 topic_name、数值 mission_id、entry 为 official_topic_only、requirements_verified 为 true、官方 www.bilibili.com 的 rule_url、Unix 秒 opens_at 和 closes_at、整数 min_duration_sec。
- original_reviews 按最终成片 SHA-256 存放。每项必须有 self_made 为 true、synthetic_media 为 false、非空 evidence 证据索引、approved_rules 官方链接数组及 approved_topic_ids 数字数组。不要写入个人身份资料或私密链接。
- 只有标为 stock-scan-v1 的配对会由扫描程序增删。发稿时仍需再次核对文件、时间和官方话题。旧的独立审批条目由原发布器按原约束处理。

在仓库根目录运行 python -m pytest -q tests/test_linyuan_activity_discovery.py tests/test_linyuan_ci_upload.py。只读实测可执行 python linyuan/activity_discovery.py，输出到 /tmp/discovery.json。此阶段不会修改活动配置。

## 获奖话题复用与投稿回查

活动匹配和提交只使用代码规则。曾获奖励的话题按活动编号、话题编号、名称、官方卡片链接及最低时长复核。商业财经哔门会沿用 60 秒下限，只优先挂话题。年度内容、播放门槛、奖励领取仍以平台实际核定为准。旧稿的自制声明、素材权限和奖励状态不会复制到新稿。

自动参与必须有本稿或对应母片的非合成自制记录。合成音视频、音频卡片和带创作声明的稿件退出活动路径。财经分区保持 207，官方话题放在标签首位，保留正文和章节。发现任务回读近期公开稿件的活动、标签、声明和可见性字段，submission_checks 与话题收录状态分开记录。检查异常不重投。
