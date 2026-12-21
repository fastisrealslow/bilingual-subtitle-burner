# 现场对话试制

仅在私有环境使用。沿用中文出片任务的离线模型、中文字体、来源地址和发布历史配置。命令行显式选择栏目，每次用新标识，输出写入 linyuan/output/field-dialogue 下的独立子目录。

```sh
python linyuan/produce_cn.py --field-dialogue-preview --source "$SOURCE_FILE" --source-report "$REPORT_FILE" --slug "$NEW_SLUG" --occasion "$EVENT"
```

素材报告必须和原片匹配。使用现有流程完成来源校验、转写及有证据的字幕修复。选取一段连续问答，检查历史重用与重复转写，采样人脸和文字确定横竖屏取景。以原声编码后检查完整解码及音频一致性。没有完整问答时停止试制。

review/dialogue-preview.mp4 和 review/review.json 仅供看片。提问和回应根据文本判断，不对每一位发言者做人名归属。素材通过预检也可能有原字幕、角标或其他人入镜。样片未通过正式成片的全部发布检查，不得当作待发库存。栏目不写生产交付、排期、投稿或公开日志，不计入现场故事。不要将素材、转写、报告或生成文件同步到公开仓。
