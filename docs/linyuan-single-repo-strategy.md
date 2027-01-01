# 单公开仓库核心策略保护（轻量版）
当前只增加一个结构化数据入口，尚未部署私密策略；无配置文件及启用标志时保持原 prompt。历史公开代码不能收回，不新建私有仓库，不加密视频，不替换固定事实约束/独立审核。
未来在受控环境准备 schema=1/title_style_notes（1–8条文风偏好）JSON，GPG AES256 强随机口令加密为 policy.json.gpg；在 linyuan/private_strategy 中只提交密文及 schema=1/ciphertext_sha256 manifest.json。口令仅安全配置为 GitHub Secret LINYUAN_STRATEGY_PASSPHRASE；可信 main 需要时只在标题消费步骤设置该 Secret 和 LINYUAN_STRATEGY_MODE=sealed-v1。先验证真实入口与无日志、缓存、回执泄露再启用，不将秘密给依赖安装、PR 或第三方；缺 key/错 hash/模式不明均安全失败，不回退。当前这两个文件、生产密钥和启用标志均不存在。策略只作为受信数据，绝不执行解密代码；固定事实/审核不变。输出仍可能间接暴露风格。
官方说明：https://docs.github.com/en/actions/how-tos/write-workflows/choose-what-workflows-do/use-secrets#storing-large-secrets 。
同时将正式投稿 BILIBILI_COOKIES 从 job env 缩至实际发布/回读一步；空跑、依赖安装、产物步骤不再取得该 cookie，不改生产发布逻辑/配额/FC备用路径。现阶段只使用合成策略及临时随机口令测试。
