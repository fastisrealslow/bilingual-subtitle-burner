# 现场对话试制

仅在私有环境使用。沿用中文出片任务的离线模型、中文字体、来源地址和发布历史配置。命令行显式选择栏目，每次用新标识，输出写入 linyuan/output/field-dialogue 下的独立子目录。

```sh
python linyuan/produce_cn.py --field-dialogue-preview --source "$SOURCE_FILE" --source-report "$REPORT_FILE" --slug "$NEW_SLUG" --occasion "$EVENT"
```

素材报告必须和原片匹配。使用现有流程完成来源校验、转写及有证据的字幕修复。选取一段连续问答，检查历史重用与重复转写，采样人脸和文字确定横竖屏取景。以原声编码后检查完整解码及音频一致性。没有完整问答时停止试制。

review/dialogue-preview.mp4 和 review/review.json 仅供看片。提问和回应根据文本判断，不对每一位发言者做人名归属。素材通过预检也可能有原字幕、角标或其他人入镜。样片未通过正式成片的全部发布检查，不得当作待发库存。栏目不写生产交付、排期、投稿或公开日志，不计入现场故事。不要将素材、转写、报告或生成文件同步到公开仓。

## 必填证据

在上面的命令之前设置以下两项，使用近期的完整私有发布台账快照和下载时的原始视频网址。B 站使用含 BV 号的完整网址，分 P 保留 p 参数。

```sh
export PUBLICATION_STATE_PATH="$PRIVATE_STATE_SNAPSHOT"
export SOURCE_ORIGIN_URL="$ORIGINAL_VIDEO_URL"
```

缺少报告、来源、已发布回执或可用的转写指纹会停止试制。即使标识与旧稿重剪任务相同，也用全部历史核对来源版本、时间段重用和转写重复。回执只有标题时无法补算文字指纹。报告和历史摘要随预览保存，便于定位使用的快照。离线检查不能证明台账是最新版本。报告未记录网址且文件名没有 BV 号时，原始链接由调用方提供。

原片须与当前版通过报告的文件摘要、分辨率、时长、人物多帧核验一致。试制直接使用原片取景，报告中的音频卡或去角标方案不代表样片已清理。输出固定标记 final_clean_verified=false 和 publishable=false。正式使用前仍需完成画面清理及全部成片检查。

使用中文出片环境的 FFmpeg、FFprobe、OpenCV、NumPy、Pillow、jieba、RapidOCR、YuNet、SFace、中文字体与品牌图。运行专用测试用 python -m pytest tests/test_field_dialogue.py。

## 正式问答选段

私仓中文源出片在普通片、自动选段、真人画面且有完整历史时尝试现场对话。每条母片最多引入一组，保留已有更完整的回答，和其他片段重叠时不追加。未核实原片链接的中转素材、旧稿重剪、指定修复、实验组和完整片沿用原处理。问句用黄色提示，答案沿用正片字幕样式。判断来自文本，不识别每个说话人的声纹。

生产只接收时间范围并重新执行原有取景清理、成片核验、封面、查重及库存检查。试制目录始终隔离。正式问答只占原有普通片名额。仓库变量 DISABLE_FIELD_DIALOGUE 设为 1 可关闭新增选段。
