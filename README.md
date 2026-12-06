# astrbot_plugin_qingyuwiki

清屿服务器文档检索插件。数据来自 [QingYu-docs](https://github.com/MCQingYu-Team/QingYu-docs)，群内提问返回**答案片段 + 原文链接**。

不调用模型生成答案，只给检索到的一手内容，避免编造。

## 用法

```
/wiki 怎么进服
/wiki 地铁乘车
/wiki 处罚 语言类
/wiki 白名单 移除
```

返回示例：

```
## 检索「白名单 移除」

1. 清屿服务器玩家守则 › 5.2.2 移除与冻结
> 出现下列情形时，白名单可被移除或冻结：账号存在被盗风险……
查看原文

来源：https://wiki.aqcraft.cn/
```

管理员重建索引：

```
/wiki update
```

## 实现

- 把 Markdown 按标题切成块（`builder.py`）
- 中文按 **bigram**、英文按词构建倒排
- BM25 风格打分，标题与小节权重更高
- 摘要以命中位置为中心截取，不是简单取开头

不依赖分词器、不依赖向量库，334 个文档块的检索在毫秒级完成。

## 安装

```bash
cd AstrBot/data/plugins
git clone https://github.com/lingqinga522-a11y/astrbot_plugin_qingyuwiki
```

重载插件即可，`docs.json` 已随插件附带，无需联网即可用。

## 更新索引

两种方式：

1. 管理员在群里发 `/wiki update`（从 GitHub 拉取最新 Markdown）
2. 本地重建：

```bash
python3 build_json.py /path/to/QingYu-docs docs.json
```

## 配置

| 项 | 说明 |
| --- | --- |
| `top_k` | 返回条数，默认 3 |
| `snippet_len` | 摘要长度 |
| `wiki_base` | 文档站地址，用于拼链接 |
| `admin_ids` | 允许 `/wiki update` 的用户 |

## License

MIT