# 单公开仓库核心策略保护（轻量版）
当前只增加一个尚未接入生产的结构化数据读取器及合成测试（保留实际标题生成器原字节）。没有部署私密策略，原 prompt 完全不变。历史公开代码不能收回，不新建私有仓库，不加密视频，不替换固定事实约束/独立审核。
未来在受控环境准备 schema=1/title_style_notes（1–8条文风偏好）JSON，GPG AES256 强随机口令加密为 policy.json.gpg；在 linyuan/private_strategy 中只提交密文及 schema=1/ciphertext_sha256 manifest.json。口令仅安全配置为 GitHub Secret LINYUAN_STRATEGY_PASSPHRASE；可信 main 需要时只在标题消费步骤设置该 Secret 和 LINYUAN_STRATEGY_MODE=sealed-v1。当前 produce_cn.py 会将 title_request*.json、title_response*.txt 以及 .llm_cache 作为公开产物/缓存保存，直接将私密 prompt 插入 title_rewrite 会导致泄漏，故不接入这条路径。未来先在 draft-only 消费步骤设计在留存原始公开请求之后注入封装策略（仅本地推理、禁止私密请求缓存及原始响应留存、拒绝策略回显、保留独立事实审核），以合成策略验证真实日志/产物后再启用，不将秘密给依赖安装、PR 或第三方；缺 key/错 hash/模式不明均安全失败，不回退。当前这两个文件、生产密钥和启用标志均不存在。策略只作为受信数据，绝不执行解密代码；固定事实/审核不变。输出仍可能间接暴露风格。
官方说明：https://docs.github.com/en/actions/how-tos/write-workflows/choose-what-workflows-do/use-secrets#storing-large-secrets 。
同时将正式投稿 BILIBILI_COOKIES 从 job env 缩至实际发布/回读一步；空跑、依赖安装、产物步骤不再取得该 cookie，不改生产发布逻辑/配额/FC备用路径。现阶段只使用合成策略及临时随机口令测试。
